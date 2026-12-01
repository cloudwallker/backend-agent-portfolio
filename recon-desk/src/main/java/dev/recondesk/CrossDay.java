package dev.recondesk;

import dev.recondesk.Models.*;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.List;
import java.util.regex.Pattern;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.ConnectionCallback;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

@Service
public class CrossDay {
    private static final Pattern CODE = Pattern.compile("[\\p{L}\\p{N}._-]{1,40}");
    private final JdbcTemplate db;
    private final Ledger ledger;
    CrossDay(JdbcTemplate db, Ledger ledger) { this.db=db; this.ledger=ledger; }

    static void validateContext(Import data) {
        if (data.merchant()==null && data.channel()==null && data.businessDate()==null) return;
        if (data.merchant()==null || !CODE.matcher(data.merchant()).matches() ||
            data.channel()==null || !CODE.matcher(data.channel()).matches())
            throw Ledger.bad("跨日核销需同时填写商户、渠道与结算业务日。编号支持 1 至 40 个文字、数字及 ._-");
        String day=data.businessDate();
        if (day==null || !day.matches("[1-9][0-9]{3}-[0-9]{2}-[0-9]{2}")) throw Ledger.bad("业务日须为 YYYY-MM-DD");
        try { LocalDate.parse(day); } catch (java.time.DateTimeException e) { throw Ledger.bad("结算业务日无效"); }
    }

    // Acquire one merchant/channel lock before making raw evidence visible to a confirmation.
    static void lockOrCreateScope(JdbcTemplate db,String merchant,String channel) {
        db.execute((ConnectionCallback<Void>) connection -> {
            boolean mysql="MySQL".equals(connection.getMetaData().getDatabaseProductName());
            String sql=mysql ? "INSERT INTO settlement_scopes(merchant,channel) VALUES(?,?) ON DUPLICATE KEY UPDATE channel=settlement_scopes.channel"
                : "MERGE INTO settlement_scopes(merchant,channel) KEY(merchant,channel) VALUES(?,?)";
            try (var ps=connection.prepareStatement(sql)) {
                ps.setString(1,merchant); ps.setString(2,channel); ps.executeUpdate();
            }
            return null;
        });
    }

    private static final String CANDIDATES = """
        SELECT oi.id,pi.id,oi.batch_id,pi.batch_id,oi.order_ref,p.bank_ref,oe.expected,
               oc.merchant,oc.channel,oc.business_day,pc.business_day
        FROM batch_context oc
        JOIN issues oi ON oi.batch_id=oc.batch_id
        JOIN entries oe ON oe.batch_id=oi.batch_id AND oe.order_ref=oi.order_ref
        JOIN runs oj ON oj.batch_id=oc.batch_id AND oj.stage='DONE'
        JOIN batch_context pc ON pc.merchant=oc.merchant AND pc.channel=oc.channel AND pc.business_day>oc.business_day
        JOIN issues pi ON pi.batch_id=pc.batch_id AND pi.order_ref=oi.order_ref
        JOIN entries pe ON pe.batch_id=pi.batch_id AND pe.order_ref=pi.order_ref
        JOIN runs pj ON pj.batch_id=pc.batch_id AND pj.stage='DONE'
        JOIN payment_lines p ON p.batch_id=pi.batch_id AND p.order_ref=pi.order_ref
        WHERE oi.decision='OPEN' AND pi.decision='OPEN' AND oe.kind='MISSING' AND pe.kind='ORPHAN'
          AND pe.receipts=1 AND p.cents=oe.expected
          AND NOT EXISTS (SELECT 1 FROM batch_context c JOIN order_lines o ON o.batch_id=c.batch_id
              WHERE c.merchant=oc.merchant AND c.channel=oc.channel AND o.order_ref=oi.order_ref AND o.batch_id<>oi.batch_id)
          AND NOT EXISTS (SELECT 1 FROM batch_context c JOIN payment_lines q ON q.batch_id=c.batch_id
              WHERE c.merchant=oc.merchant AND c.channel=oc.channel AND q.batch_id<>pi.batch_id
                AND (q.order_ref=oi.order_ref OR q.bank_ref=p.bank_ref))
          AND NOT EXISTS (SELECT 1 FROM cross_day_links link WHERE link.merchant=oc.merchant AND link.channel=oc.channel
                AND (link.order_ref=oi.order_ref OR link.bank_ref=p.bank_ref))
          AND NOT EXISTS (SELECT 1 FROM channel_order_uses u WHERE u.merchant=oc.merchant AND u.channel=oc.channel AND u.order_ref=oi.order_ref)
          AND NOT EXISTS (SELECT 1 FROM channel_confirmations a WHERE a.merchant=oc.merchant AND a.channel=oc.channel AND a.bank_ref=p.bank_ref)
        """ + " AND NOT EXISTS (" + ReceiptWatches.PENDING + """
          AND held.merchant=oc.merchant AND held.channel=oc.channel AND
            (held.bank_ref=p.bank_ref OR EXISTS (SELECT 1 FROM channel_statement_lines line
                 WHERE line.statement_id=held.id AND line.order_ref=oi.order_ref)))
        """;
    private static final String CONFIRMED = """
        SELECT oi.id,pi.id,oi.batch_id,pi.batch_id,link.order_ref,link.bank_ref,oe.expected,
               link.merchant,link.channel,oc.business_day,pc.business_day,
               link.id,link.reviewer,link.confirmed_at,link.note
        FROM cross_day_links link JOIN issues oi ON oi.id=link.order_issue_id JOIN issues pi ON pi.id=link.payment_issue_id
        JOIN batch_context oc ON oc.batch_id=oi.batch_id JOIN batch_context pc ON pc.batch_id=pi.batch_id
        JOIN entries oe ON oe.batch_id=oi.batch_id AND oe.order_ref=oi.order_ref
        """;

    private static RowMapper<CrossDayMatch> mapper(boolean confirmed) {
        return (rs,i) -> new CrossDayMatch(rs.getString(1),rs.getString(2),rs.getString(3),rs.getString(4),
            rs.getString(5),rs.getString(6),rs.getLong(7),rs.getString(8),rs.getString(9),rs.getString(10),rs.getString(11),
            confirmed ? rs.getString(12) : null,confirmed ? rs.getString(13) : null,
            confirmed ? rs.getTimestamp(14).toInstant().atOffset(ZoneOffset.UTC) : null,confirmed ? rs.getString(15) : null);
    }

    static List<CrossDayMatch> confirmedForBatch(JdbcTemplate db,String batch) {
        return db.query(CONFIRMED+" WHERE oi.batch_id=? OR pi.batch_id=? ORDER BY link.confirmed_at,link.id",mapper(true),batch,batch);
    }

    @Transactional(isolation=Isolation.REPEATABLE_READ,readOnly=true)
    public CrossDayView view(String batch) {
        if (db.queryForList("SELECT id FROM batches WHERE id=?",String.class,batch).isEmpty()) throw Ledger.missing();
        var candidates=db.query(CANDIDATES+" AND (oi.batch_id=? OR pi.batch_id=?) ORDER BY oi.order_ref,oi.id",
            mapper(false),batch,batch);
        return new CrossDayView(candidates,confirmedForBatch(db,batch));
    }

    @Transactional(isolation=Isolation.READ_COMMITTED)
    public CrossDayMatch confirm(Confirmation input,Reviewer reviewer) {
        if (!"TOKEN".equals(reviewer.mode()) || !reviewer.canApprove()) throw new ResponseStatusException(
            HttpStatus.FORBIDDEN,"跨日核销需要个人审批令牌");
        if (input==null || input.orderIssueId()==null || input.paymentIssueId()==null || input.note()==null ||
            input.note().isBlank() || input.note().length()>500) throw Ledger.bad("请提供双方差异单号和 1 至 500 字核销依据");
        String order=input.orderIssueId(), payment=input.paymentIssueId(), note=input.note().strip();
        if (order.equals(payment)) throw Ledger.conflict("请选择不同业务日的订单与到账凭证");
        var scope=db.query("""
            SELECT c.merchant,c.channel FROM batch_context c JOIN issues i ON c.batch_id=i.batch_id WHERE i.id=?
            """,(rs,i)->List.of(rs.getString(1),rs.getString(2)),order);
        if (scope.isEmpty()) throw Ledger.conflict("订单缺少可核销的结算范围");
        db.queryForObject("SELECT merchant FROM settlement_scopes WHERE merchant=? AND channel=? FOR UPDATE",String.class,
            scope.get(0).get(0),scope.get(0).get(1));
        // The same issue locks serialize single-day approval and cross-day confirmation.
        for (String id : List.of(order,payment).stream().sorted().toList()) {
            if (db.queryForList("SELECT id FROM issues WHERE id=? FOR UPDATE",String.class,id).isEmpty()) throw Ledger.missing();
        }
        var existing=db.query(CONFIRMED+" WHERE link.order_issue_id=? OR link.payment_issue_id=?",mapper(true),order,payment);
        if (!existing.isEmpty()) {
            CrossDayMatch item=existing.get(0);
            if (item.orderIssueId().equals(order) && item.paymentIssueId().equals(payment) &&
                item.confirmedBy().equals(reviewer.reviewer()) && item.note().equals(note)) return item;
            throw Ledger.conflict("该订单或凭证已核销，不能改写原确认");
        }
        var candidates=db.query(CANDIDATES+" AND oi.id=? AND pi.id=?",mapper(false),order,payment);
        if (candidates.size()!=1) throw Ledger.conflict("当前记录不再是唯一候选，请刷新检查日期、范围、处置与原始流水");
        CrossDayMatch item=candidates.get(0);
        String id=Ledger.uuid();
        db.update("""
            INSERT INTO cross_day_links(id,order_issue_id,payment_issue_id,merchant,channel,order_ref,bank_ref,reviewer,note)
            VALUES(?,?,?,?,?,?,?,?,?)
            """,id,order,payment,item.merchant(),item.channel(),item.orderRef(),item.bankRef(),reviewer.reviewer(),note);
        String summary=item.orderRef()+" · "+item.bankRef()+" · "+reviewer.reviewer()+" · 核销编号 "+id;
        ledger.log(item.orderBatchId(),"cross_day_confirm",summary);
        ledger.log(item.paymentBatchId(),"cross_day_confirm",summary);
        return db.queryForObject(CONFIRMED+" WHERE link.id=?",mapper(true),id);
    }
}

