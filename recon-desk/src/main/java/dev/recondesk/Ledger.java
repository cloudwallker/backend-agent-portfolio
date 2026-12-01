package dev.recondesk;

import com.fasterxml.jackson.databind.ObjectMapper;
import dev.recondesk.Models.*;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

import java.security.MessageDigest;
import java.time.OffsetDateTime;
import java.util.*;
import java.util.regex.Pattern;

@Service
public class Ledger {
    private final JdbcTemplate db;
    private final TransactionTemplate tx;
    private final ObjectMapper json;
    private static final Pattern REF = Pattern.compile("[A-Za-z0-9._:/-]{1,64}");
    private static final String BATCH_SELECT = """
        SELECT b.id,b.batch_name,b.created_at,
          (SELECT COUNT(*) FROM order_lines WHERE batch_id=b.id) order_count,
          (SELECT COUNT(*) FROM payment_lines WHERE batch_id=b.id) payment_count, c.merchant,c.channel,c.business_day
          FROM batches b LEFT JOIN batch_context c ON c.batch_id=b.id
        """;

    Ledger(JdbcTemplate db, TransactionTemplate tx, ObjectMapper json) {
        this.db = db;
        this.tx = tx;
        this.json = json;
    }

    static ResponseStatusException bad(String message) { return new ResponseStatusException(HttpStatus.BAD_REQUEST, message); }
    static ResponseStatusException missing() { return new ResponseStatusException(HttpStatus.NOT_FOUND, "记录不存在"); }
    static ResponseStatusException conflict(String message) { return new ResponseStatusException(HttpStatus.CONFLICT, message); }
    static String uuid() { return UUID.randomUUID().toString(); }

    private String digest(Import data) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(json.writeValueAsBytes(data))); }
        catch (Exception e) { throw new IllegalStateException("无法计算批次摘要", e); }
    }

    private void checkLine(String ref, Long cents) {
        if (ref == null || !REF.matcher(ref).matches()) throw bad("编号须为 1 至 64 个英文、数字或 ._:/- 字符");
        if (cents == null || cents <= 0 || cents > 999_999_999_999L) throw bad("金额须为正整数分，且不超过 999999999999 分");
    }

    public Id create(String key, Import data) {
        if (key == null || !key.matches("[A-Za-z0-9._:-]{1,100}")) throw bad("缺少有效的 Idempotency-Key");
        if (data == null || data.name() == null || data.name().isBlank() || data.name().length() > 100)
            throw bad("批次名称须为 1 至 100 个字符");
        if (data.orders() == null || data.payments() == null ||
            data.orders().size() + data.payments().size() == 0 || data.orders().size() + data.payments().size() > 2000)
            throw bad("订单与流水总数须在 1 至 2000 条之间");
        CrossDay.validateContext(data);
        Set<String> orders = new HashSet<>();
        Set<String> payments = new HashSet<>();
        for (Order row : data.orders()) {
            if (row == null) throw bad("订单行为空");
            checkLine(row.orderRef(), row.amountCents());
            if (!orders.add(row.orderRef())) throw bad("订单号重复");
        }
        for (Payment row : data.payments()) {
            if (row == null) throw bad("流水行为空");
            checkLine(row.orderRef(), row.amountCents());
            if (row.bankRef() == null || !REF.matcher(row.bankRef()).matches()) throw bad("银行流水号无效");
            if (!payments.add(row.bankRef())) throw bad("银行流水号重复");
        }
        String hash = digest(data);
        String id = uuid();
        try {
            tx.executeWithoutResult(s -> {
                if (data.merchant()!=null) CrossDay.lockOrCreateScope(db,data.merchant(),data.channel());
                db.update("INSERT INTO batches(id,batch_name,request_key,payload_hash) VALUES(?,?,?,?)", id, data.name().trim(), key, hash);
                if (data.merchant()!=null) db.update("INSERT INTO batch_context(batch_id,merchant,channel,business_day) VALUES(?,?,?,?)",
                    id,data.merchant(),data.channel(),java.sql.Date.valueOf(data.businessDate()));
                db.batchUpdate("INSERT INTO order_lines(batch_id,order_ref,cents) VALUES(?,?,?)", data.orders(), 250,
                    (ps,r) -> { ps.setString(1,id); ps.setString(2,r.orderRef()); ps.setLong(3,r.amountCents()); });
                db.batchUpdate("INSERT INTO payment_lines(batch_id,bank_ref,order_ref,cents) VALUES(?,?,?,?)", data.payments(), 250,
                    (ps,r) -> { ps.setString(1,id); ps.setString(2,r.bankRef()); ps.setString(3,r.orderRef()); ps.setLong(4,r.amountCents()); });
                log(id, "import_batch", "已保存 " + orders.size() + " 笔订单与 " + payments.size() + " 条银行流水");
            });
        } catch (DuplicateKeyException race) {
            return db.query("SELECT id,payload_hash FROM batches WHERE request_key=?", rs -> {
                if (!rs.next()) throw race;
                if (!hash.equals(rs.getString(2))) throw conflict("此幂等键已用于其他内容");
                return new Id(rs.getString(1));
            }, key);
        }
        return new Id(id);
    }

    private List<Batch> readBatches(String suffix, Object... args) {
        return db.query(BATCH_SELECT + suffix, (rs,i) -> new Batch(rs.getString(1),rs.getString(2),
          rs.getTimestamp(3).toInstant().atOffset(java.time.ZoneOffset.UTC),rs.getInt(4),rs.getInt(5),
          rs.getString(6),rs.getString(7),rs.getString(8)),args);
    }
    public List<Batch> all() { return readBatches(" ORDER BY b.created_at DESC,b.id"); }

    Run run(String batchId) {
        return db.query("SELECT id,stage,failures FROM runs WHERE batch_id=?",
          (rs,i) -> new Run(rs.getString(1),rs.getString(2),rs.getInt(3)),batchId).stream().findFirst().orElse(null);
    }

    private Batch findBatch(String id) {
        return readBatches(" WHERE b.id=?",id).stream().findFirst().orElseThrow(Ledger::missing);
    }

    private List<Entry> readEntries(String id) {
        return db.query("""
            SELECT e.order_ref,expected,received,receipts,kind,i.id,decision,note,r.reviewer_name,
              CASE WHEN i.decision <> 'OPEN' AND r.issue_id IS NULL THEN 'UNKNOWN' ELSE r.identity_mode END, i.decided_at
            FROM entries e
            LEFT JOIN issues i ON e.batch_id=i.batch_id AND e.order_ref=i.order_ref
            LEFT JOIN issue_reviewers r ON r.issue_id=i.id
            WHERE e.batch_id=? ORDER BY CASE WHEN kind='MATCH' THEN 1 ELSE 0 END,e.order_ref
            """,(rs,i)->new Entry(rs.getString(1),rs.getLong(2),rs.getLong(3),rs.getInt(4),rs.getString(5),
               rs.getString(6),rs.getString(7),rs.getString(8),ReviewAccess.displayName(rs.getString(10),rs.getString(9)),
               rs.getString(10),rs.getTimestamp(11)==null ? null : rs.getTimestamp(11).toInstant().atOffset(java.time.ZoneOffset.UTC)),id);
    }

    @Transactional(isolation=Isolation.REPEATABLE_READ,readOnly=true)
    public byte[] handoff(String id) { return handoff(id,false); }

    @Transactional(isolation=Isolation.REPEATABLE_READ,readOnly=true)
    public byte[] handoff(String id,boolean investigationColumns) {
        Batch batch = findBatch(id);
        Run job = run(id);
        if (job == null || !"DONE".equals(job.stage())) throw conflict("核账完成后可导出交接单");
        return HandoffCsv.encode(batch,readEntries(id),CrossDay.confirmedForBatch(db,id),
            Investigations.forBatch(db,id),Settlements.uses(db,id),investigationColumns);
    }

    @Transactional(isolation=Isolation.REPEATABLE_READ,readOnly=true)
    public Detail detail(String id) {
        Batch batch = findBatch(id);
        var entries = readEntries(id);
        // Present the current shared-seat label only for a verified, exact legacy decision event.
        Map<String,String> legacyEvents = new HashMap<>();
        for (Entry entry : entries) {
            if ("DEMO".equals(entry.reviewIdentity()) && ReviewAccess.DEMO.reviewer().equals(entry.reviewedBy())) {
                String prefix = entry.orderRef()+" · "+entry.decision()+" · ";
                legacyEvents.put(prefix+ReviewAccess.LEGACY_DESK_NAME+" · "+entry.note(),prefix+entry.reviewedBy()+" · "+entry.note());
            }
        }
        var trace = db.query("SELECT id,tool,detail,at_time FROM audit WHERE batch_id=? ORDER BY id",
            (rs,i)->{
                String tool=rs.getString(2), message=rs.getString(3);
                if ("human_decision".equals(tool)) message=legacyEvents.getOrDefault(message,message);
                return new Event(rs.getLong(1),tool,message,rs.getTimestamp(4).toInstant().atOffset(java.time.ZoneOffset.UTC));
            },id);
        var investigations=Investigations.forBatch(db,id);
        int open=(int)entries.stream().filter(e->"OPEN".equals(e.decision())).count();
        int investigating=(int)investigations.stream().filter(item->!"CLOSED".equals(item.state())).count();
        int linked=batch.merchant()==null ? 0 : CrossDay.confirmedForBatch(db,id).size();
        var uses=Settlements.uses(db,id);
        return new Detail(batch,run(id),entries,trace,investigations,open+investigating-linked-uses.size(),uses);
    }

    @Transactional
    public Run enqueue(String id) {
        if (db.queryForList("SELECT id FROM batches WHERE id=? FOR UPDATE",String.class,id).isEmpty()) throw missing();
        Run existing = run(id);
        if (existing != null) return existing;
        db.update("INSERT INTO runs(id,batch_id,stage) VALUES(?,?,'QUEUED')",uuid(),id);
        log(id,"enqueue","核账任务已进入持久化队列");
        return run(id);
    }

    @Transactional(isolation=Isolation.READ_COMMITTED)
    public void decide(String issueId, Decision decision, Reviewer reviewer) {
        if (decision == null || !("APPROVE".equals(decision.action()) || "ESCALATE".equals(decision.action()))
          || decision.note()==null || decision.note().isBlank() || decision.note().length()>500)
            throw bad("请选择处理方式并填写 1 至 500 字的原因");
        // All dispositions of scoped evidence use the same lock order as bulk and cross-day confirmations.
        var scope=db.query("SELECT c.merchant,c.channel FROM batch_context c JOIN issues i ON i.batch_id=c.batch_id WHERE i.id=?",
            (rs,i)->List.of(rs.getString(1),rs.getString(2)),issueId);
        if (!scope.isEmpty()) Settlements.lockScope(db,scope.get(0).get(0),scope.get(0).get(1));
        var rows = db.queryForList("SELECT batch_id,order_ref,decision,note FROM issues WHERE id=? FOR UPDATE",issueId);
        if (rows.isEmpty()) throw missing();
        var row = rows.get(0);
        if (!scope.isEmpty() && Settlements.uses(db,(String)row.get("BATCH_ID")).stream().anyMatch(u->u.issueId().equals(issueId)))
            throw conflict("该差异已按渠道结算单核销");
        if (!scope.isEmpty() && ReceiptWatches.holdsIssue(db,scope.get(0).get(0),scope.get(0).get(1),
                (String)row.get("BATCH_ID"),(String)row.get("ORDER_REF")))
            throw conflict("该差异的订单或回单已在渠道结算单中关联，须按原单复核");
        if (db.queryForObject("SELECT COUNT(*) FROM cross_day_links WHERE order_issue_id=? OR payment_issue_id=?",
                Integer.class,issueId,issueId)>0) throw conflict("该差异已跨日核销");
        String status = decision.action();
        String note = decision.note().trim();
        if (!"OPEN".equals(row.get("DECISION"))) {
            List<Reviewer> recorded = db.query("SELECT identity_mode,reviewer_name FROM issue_reviewers WHERE issue_id=?",
                (rs,i) -> new Reviewer(rs.getString(1),ReviewAccess.displayName(rs.getString(1),rs.getString(2)),true),issueId);
            if (recorded.contains(reviewer) && status.equals(row.get("DECISION")) && note.equals(row.get("NOTE"))) return;
            throw conflict("该差异已处理，请刷新查看最新结果");
        }
        db.update("UPDATE issues SET decision=?,note=?,decided_at=CURRENT_TIMESTAMP WHERE id=?",status,note,issueId);
        db.update("INSERT INTO issue_reviewers(issue_id,identity_mode,reviewer_name) VALUES(?,?,?)",
                  issueId,reviewer.mode(),reviewer.reviewer());
        log((String)row.get("BATCH_ID"),"human_decision",row.get("ORDER_REF")+" · "+status+" · "+reviewer.reviewer()+" · "+note);
    }
    void log(String id, String tool, String detail) {
        db.update("INSERT INTO audit(batch_id,tool,detail) VALUES(?,?,?)",id,tool,detail);
    }
}

