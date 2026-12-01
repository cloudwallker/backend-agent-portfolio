package dev.recondesk;

import dev.recondesk.Models.Reviewer;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.*;
import java.util.regex.Pattern;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

@Service
public class Settlements {
    public record Line(String orderRef,Long grossCents,Long feeCents,String feeRef) {}
    public record Upload(String batchId,String statementRef,String bankBatchId,String bankRef,List<Line> lines) {}
    public record Summary(String id,String statementRef,String batchId,String bankBatchId) {}
    public record Evidence(String orderRef,long grossCents,long feeCents,String feeRef,Long orderCents) {}
    public record Approval(String note) {}
    public record Use(String issueId,String statementRef,String bankRef,String reviewer,OffsetDateTime at,String note) {}
    public record View(String id,String statementRef,String batchId,String bankBatchId,String merchant,String channel,
        String bankRef,String bankOrderRef,String status,long grossCents,long feeCents,long netCents,Long bankCents,
        Long deltaCents,List<String> problems,List<Evidence> lines,String confirmedBy,OffsetDateTime confirmedAt,String note) {}
    private record Header(String id,String statement,String batch,String bankBatch,String originalBankBatch,String bank,String merchant,String channel,
                          String reviewer,OffsetDateTime at,String note) {}
    private record Bank(String order,long cents) {}
    private static final Pattern REF=Pattern.compile("[A-Za-z0-9._:/-]{1,64}");
    private static final long LIMIT=999_999_999_999L;
    private final JdbcTemplate db;
    private final Ledger ledger;
    Settlements(JdbcTemplate db,Ledger ledger) { this.db=db;this.ledger=ledger; }

    private static final String HEAD="""
        SELECT s.*,COALESCE(r.bank_batch_id,s.bank_batch_id) AS effective_bank_batch,a.reviewer,a.confirmed_at,a.note
        FROM channel_statements s LEFT JOIN channel_receipt_links r ON r.statement_id=s.id
        LEFT JOIN channel_confirmations a ON a.statement_id=s.id
        """;
    private static OffsetDateTime at(ResultSet rs,String column) throws SQLException {
        var t=rs.getTimestamp(column);
        return t==null ? null : t.toInstant().atOffset(ZoneOffset.UTC);
    }
    private Header header(String id) {
        return db.query(HEAD+" WHERE s.id=?",(rs,i)->new Header(rs.getString("id"),rs.getString("statement_ref"),
            rs.getString("batch_id"),rs.getString("effective_bank_batch"),rs.getString("bank_batch_id"),rs.getString("bank_ref"),rs.getString("merchant"),
            rs.getString("channel"),rs.getString("reviewer"),at(rs,"confirmed_at"),rs.getString("note")),id)
            .stream().findFirst().orElseThrow(Ledger::missing);
    }
    public List<Summary> list(String id) {
        return db.query("""
            SELECT s.id,s.statement_ref,s.batch_id,COALESCE(r.bank_batch_id,s.bank_batch_id)
            FROM channel_statements s LEFT JOIN channel_receipt_links r ON r.statement_id=s.id
            WHERE s.batch_id=? OR s.bank_batch_id=? OR r.bank_batch_id=?
            ORDER BY s.statement_ref,s.id
            """,(rs,i)->new Summary(rs.getString(1),rs.getString(2),rs.getString(3),rs.getString(4)),id,id,id);
    }
    private static boolean ref(String s) { return s!=null && REF.matcher(s).matches(); }
    private static List<Line> normalize(Upload form) {
        if (form==null || !ref(form.statementRef()) || !ref(form.bankRef()) || form.batchId()==null || form.bankBatchId()==null)
            throw Ledger.bad("请提供订单批次、银行批次、渠道结算单号和银行回单号");
        if (form.lines()==null || form.lines().isEmpty() || form.lines().size()>2000) throw Ledger.bad("结算单需含 1 至 2000 行");
        var rows=new TreeMap<String,Line>();
        for (Line l:form.lines()) {
            if (l==null || !ref(l.orderRef()) || l.grossCents()==null || l.grossCents()<=0 || l.grossCents()>LIMIT ||
                l.feeCents()==null || l.feeCents()<0 || l.feeCents()>l.grossCents()) throw Ledger.bad("订单号或整数分金额无效，手续费不能超过毛额");
            String fee=l.feeRef()==null || l.feeRef().isBlank() ? null : l.feeRef();
            if (fee!=null && !ref(fee)) throw Ledger.bad("手续费凭证编号无效");
            if (rows.put(l.orderRef(),new Line(l.orderRef(),l.grossCents(),l.feeCents(),fee))!=null)
                throw Ledger.bad("同一结算单内订单号重复");
        }
        return List.copyOf(rows.values());
    }
    private List<String> scope(String id) {
        return db.query("SELECT merchant,channel FROM batch_context WHERE batch_id=?",(rs,i)->List.of(rs.getString(1),rs.getString(2)),id)
            .stream().findFirst().orElseThrow(()->Ledger.conflict("批次缺少商户与渠道信息，无法按范围核对"));
    }
    static void lockScope(JdbcTemplate db,String merchant,String channel) {
        db.queryForObject("SELECT merchant FROM settlement_scopes WHERE merchant=? AND channel=? FOR UPDATE",String.class,merchant,channel);
    }
    @Transactional(isolation=Isolation.READ_COMMITTED)
    public View upload(Upload form) {
        var lines=normalize(form);
        var scope=scope(form.batchId());
        if (!scope.equals(scope(form.bankBatchId()))) throw Ledger.conflict("订单和银行批次必须同商户、同渠道");
        lockScope(db,scope.get(0),scope.get(1));
        var existing=db.queryForList("SELECT id FROM channel_statements WHERE merchant=? AND channel=? AND statement_ref=?",
            String.class,scope.get(0),scope.get(1),form.statementRef());
        if (!existing.isEmpty()) {
            var h=header(existing.get(0));
            var saved=db.query("SELECT order_ref,gross_cents,fee_cents,fee_ref FROM channel_statement_lines WHERE statement_id=? ORDER BY order_ref",
                (rs,i)->new Line(rs.getString(1),rs.getLong(2),rs.getLong(3),rs.getString(4)),h.id());
            if (!h.batch().equals(form.batchId()) || !h.originalBankBatch().equals(form.bankBatchId()) ||
                !h.bank().equals(form.bankRef()) || !lines.equals(saved)) throw Ledger.conflict("结算单号已导入其他内容，原单保留");
            return evaluate(h);
        }
        String id=Ledger.uuid();
        db.update("INSERT INTO channel_statements(id,merchant,channel,statement_ref,batch_id,bank_batch_id,bank_ref) VALUES(?,?,?,?,?,?,?)",
            id,scope.get(0),scope.get(1),form.statementRef(),form.batchId(),form.bankBatchId(),form.bankRef());
        db.batchUpdate("INSERT INTO channel_statement_lines(statement_id,order_ref,gross_cents,fee_cents,fee_ref) VALUES(?,?,?,?,?)",
            lines,250,(ps,l)->{ps.setString(1,id);ps.setString(2,l.orderRef());ps.setLong(3,l.grossCents());ps.setLong(4,l.feeCents());ps.setString(5,l.feeRef());});
        return evaluate(header(id));
    }
    @Transactional(isolation=Isolation.REPEATABLE_READ,readOnly=true)
    public View get(String id) { return evaluate(header(id)); }

    View checkReplacement(String id,String candidate) {
        var h=header(id);
        if (!scope(candidate).equals(List.of(h.merchant(),h.channel())))
            throw Ledger.conflict("补到回单必须与原单同商户、同渠道");
        if (candidate.equals(h.originalBankBatch())) throw Ledger.conflict("请选择回单实际到达的其他批次");
        return evaluate(new Header(h.id(),h.statement(),h.batch(),candidate,h.originalBankBatch(),h.bank(),
            h.merchant(),h.channel(),h.reviewer(),h.at(),h.note()));
    }

    private boolean exists(String sql,Object... args) {
        return Boolean.TRUE.equals(db.queryForObject("SELECT EXISTS ("+sql+")",Boolean.class,args));
    }
    private View evaluate(Header h) {
        var lines=db.query("""
            SELECT l.order_ref,l.gross_cents,l.fee_cents,l.fee_ref,o.cents FROM channel_statement_lines l
            LEFT JOIN order_lines o ON o.batch_id=? AND o.order_ref=l.order_ref WHERE l.statement_id=? ORDER BY l.order_ref
            """,(rs,i)->new Evidence(rs.getString(1),rs.getLong(2),rs.getLong(3),rs.getString(4),rs.getObject(5,Long.class)),h.batch(),h.id());
        var bank=db.query("SELECT order_ref,cents FROM payment_lines WHERE batch_id=? AND bank_ref=?",
            (rs,i)->new Bank(rs.getString(1),rs.getLong(2)),h.bankBatch(),h.bank()).stream().findFirst().orElse(null);
        long gross=0,fee=0;
        var problems=new LinkedHashSet<String>();
        for (Evidence line:lines) {
            gross+=line.grossCents();fee+=line.feeCents();
            if (line.orderCents()==null) problems.add("ORDER_MISSING");
            else if (line.orderCents()!=line.grossCents()) problems.add("ORDER_GROSS_MISMATCH");
            if (line.feeCents()>0 && line.feeRef()==null) problems.add("FEE_EVIDENCE_MISSING");
        }
        Long delta=bank==null ? null : bank.cents()-(gross-fee);
        if (bank==null) problems.add("BANK_MISSING");
        else if (delta!=0L) problems.add("NET_MISMATCH");
        if (h.reviewer()==null) checkEligibility(h,bank,problems);
        String status=h.reviewer()!=null ? "CONFIRMED" : problems.isEmpty() ? "READY" : "BLOCKED";
        return new View(h.id(),h.statement(),h.batch(),h.bankBatch(),h.merchant(),h.channel(),h.bank(),
            bank==null ? null : bank.order(),status,gross,fee,gross-fee,bank==null ? null : bank.cents(),delta,
            List.copyOf(problems),lines,h.reviewer(),h.at(),h.note());
    }

    private void checkEligibility(Header h,Bank bank,Set<String> problems) {
        if (exists("""
            SELECT 1 FROM batch_context o JOIN batch_context b ON b.batch_id=? WHERE o.batch_id=? AND b.business_day<o.business_day
            """,h.bankBatch(),h.batch())) problems.add("BANK_DATE_BEFORE_ORDER");
        int required=h.bankBatch().equals(h.batch()) ? 1 : 2;
        if (db.queryForObject("SELECT COUNT(*) FROM runs WHERE batch_id IN (?,?) AND stage='DONE'",Integer.class,h.batch(),h.bankBatch())!=required)
            problems.add("BATCH_NOT_READY");
        if (exists("""
            SELECT 1 FROM batch_context c JOIN order_lines o ON o.batch_id=c.batch_id
            JOIN channel_statement_lines l ON l.order_ref=o.order_ref AND l.statement_id=?
            WHERE c.merchant=? AND c.channel=? AND o.batch_id<>?
            """,h.id(),h.merchant(),h.channel(),h.batch())) problems.add("ORDER_AMBIGUOUS");
        if (exists("""
            SELECT 1 FROM batch_context c JOIN payment_lines p ON p.batch_id=c.batch_id
            WHERE c.merchant=? AND c.channel=? AND p.bank_ref=? AND p.batch_id<>?
            """,h.merchant(),h.channel(),h.bank(),h.bankBatch())) problems.add("BANK_AMBIGUOUS");
        if (exists("""
            SELECT 1 FROM channel_statement_lines l JOIN batch_context c ON c.merchant=? AND c.channel=?
            JOIN payment_lines p ON p.batch_id=c.batch_id AND p.order_ref=l.order_ref
            WHERE l.statement_id=? AND NOT (p.batch_id=? AND p.bank_ref=?)
            """,h.merchant(),h.channel(),h.id(),h.bankBatch(),h.bank())) problems.add("OTHER_ORDER_RECEIPT");
        if (bank!=null && (exists("SELECT 1 FROM payment_lines WHERE batch_id=? AND order_ref=? AND bank_ref<>?",
                h.bankBatch(),bank.order(),h.bank()) || exists("""
                SELECT 1 FROM order_lines o JOIN batch_context c ON c.batch_id=o.batch_id WHERE c.merchant=? AND c.channel=? AND o.order_ref=?
                AND NOT EXISTS (SELECT 1 FROM channel_statement_lines l WHERE l.statement_id=? AND l.order_ref=o.order_ref AND o.batch_id=?)
                """,h.merchant(),h.channel(),bank.order(),h.id(),h.batch()))) problems.add("BANK_ALLOCATION_CONFLICT");
        if (exists("""
            SELECT 1 FROM channel_statement_lines l JOIN issues i ON i.order_ref=l.order_ref AND i.batch_id=?
            WHERE l.statement_id=? AND i.decision<>'OPEN'
            """,h.batch(),h.id()) || bank!=null && exists("SELECT 1 FROM issues WHERE batch_id=? AND order_ref=? AND decision<>'OPEN'",
            h.bankBatch(),bank.order())) problems.add("ISSUE_ALREADY_REVIEWED");
        if (exists("""
            SELECT 1 FROM channel_statement_lines l JOIN channel_order_uses u ON u.order_ref=l.order_ref
            WHERE l.statement_id=? AND u.merchant=? AND u.channel=?
            """,h.id(),h.merchant(),h.channel()) ||
            exists("SELECT 1 FROM channel_confirmations WHERE merchant=? AND channel=? AND bank_ref=?",h.merchant(),h.channel(),h.bank()))
            problems.add("SETTLEMENT_ALREADY_USED");
        if (exists(ReceiptWatches.PENDING + """
            AND held.merchant=? AND held.channel=? AND held.id<>? AND (
                held.bank_ref=? OR EXISTS (
                    SELECT 1 FROM channel_statement_lines ours JOIN channel_statement_lines theirs
                      ON theirs.order_ref=ours.order_ref AND theirs.statement_id=held.id
                    WHERE ours.statement_id=?))
            """,h.merchant(),h.channel(),h.id(),h.bank(),h.id())) problems.add("OTHER_STATEMENT_RESERVED");
        if (exists("""
            SELECT 1 FROM cross_day_links x WHERE x.merchant=? AND x.channel=? AND (x.bank_ref=? OR EXISTS
               (SELECT 1 FROM channel_statement_lines l WHERE l.statement_id=? AND l.order_ref=x.order_ref))
            """,h.merchant(),h.channel(),h.bank(),h.id())) problems.add("CROSS_DAY_ALREADY_USED");
    }
    @Transactional(isolation=Isolation.READ_COMMITTED)
    public View confirm(String id,Approval input,Reviewer reviewer) {
        if (!"TOKEN".equals(reviewer.mode()) || !reviewer.canApprove())
            throw new ResponseStatusException(HttpStatus.FORBIDDEN,"三方核销需要个人审批令牌");
        if (input==null || input.note()==null || input.note().isBlank() || input.note().length()>500)
            throw Ledger.bad("请填写 1 至 500 字核对依据");
        String note=input.note().strip();
        var scope=header(id);
        lockScope(db,scope.merchant(),scope.channel());
        var view=evaluate(header(id));
        if ("CONFIRMED".equals(view.status())) {
            if (reviewer.reviewer().equals(view.confirmedBy()) && note.equals(view.note())) return view;
            throw Ledger.conflict("结算单已确认，不能改写核销人或依据");
        }
        if (!"READY".equals(view.status())) throw Ledger.conflict("核销存在冲突："+String.join(", ",view.problems()));
        db.update("INSERT INTO channel_confirmations(statement_id,merchant,channel,bank_ref,reviewer,note) VALUES(?,?,?,?,?,?)",
            id,view.merchant(),view.channel(),view.bankRef(),reviewer.reviewer(),note);
        db.update("""
            INSERT INTO channel_order_uses(merchant,channel,order_ref,statement_id)
            SELECT ?,?,order_ref,statement_id FROM channel_statement_lines WHERE statement_id=?
            """,view.merchant(),view.channel(),id);
        String summary=view.statementRef()+" · "+view.bankRef()+" · "+reviewer.reviewer()+" · "+view.lines().size()+" 笔订单";
        ledger.log(view.batchId(),"channel_confirm",summary);
        if (!view.bankBatchId().equals(view.batchId())) ledger.log(view.bankBatchId(),"channel_confirm",summary);
        return evaluate(header(id));
    }

    static List<Use> uses(JdbcTemplate db,String batch) {
        return db.query("""
            SELECT DISTINCT i.id,s.statement_ref,s.bank_ref,a.reviewer,a.confirmed_at,a.note FROM channel_statements s
            LEFT JOIN channel_receipt_links r ON r.statement_id=s.id
            JOIN issues i ON s.batch_id=i.batch_id OR COALESCE(r.bank_batch_id,s.bank_batch_id)=i.batch_id
            JOIN channel_confirmations a ON a.statement_id=s.id
            WHERE i.batch_id=? AND (
              (s.batch_id=i.batch_id AND EXISTS (SELECT 1 FROM channel_order_uses u WHERE u.statement_id=s.id AND u.order_ref=i.order_ref))
              OR (COALESCE(r.bank_batch_id,s.bank_batch_id)=i.batch_id AND EXISTS (SELECT 1 FROM payment_lines p WHERE p.batch_id=i.batch_id AND p.bank_ref=s.bank_ref AND p.order_ref=i.order_ref))
            ) ORDER BY i.id
            """,(rs,i)->new Use(rs.getString(1),rs.getString(2),rs.getString(3),rs.getString(4),at(rs,"confirmed_at"),rs.getString(6)),batch);
    }
}
