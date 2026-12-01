package dev.recondesk;

import dev.recondesk.Models.Reviewer;
import java.time.LocalDate;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

@Service
public class ReceiptWatches {
    public record Open(LocalDate dueDay, String reason) {}
    public record Watch(String statementId, String owner, LocalDate dueDay, String reason, String openedAt) {}
    public record Row(String statementId, String statementRef, String batchId, String bankRef, String owner,
                      LocalDate dueDay, boolean receiptAttached) {}
    public record LinkInput(String bankBatchId, String note) {}
    public record Link(String originalBankBatchId, String bankBatchId, String reviewer, String note, String linkedAt) {}
    public record Detail(Watch watch, @com.fasterxml.jackson.annotation.JsonInclude(
        com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL) Link link) {}
    private final JdbcTemplate db;
    private final Settlements settlements;
    private final Ledger ledger;

    ReceiptWatches(JdbcTemplate db, Settlements settlements, Ledger ledger) {
        this.db = db;
        this.settlements = settlements;
        this.ledger = ledger;
    }

    // A signed link reserves its evidence until the existing confirmation takes over.
    // All writers below share the merchant/channel lock, including ordinary issue approvals.
    static final String PENDING = """
        SELECT 1 FROM channel_receipt_links link
        JOIN channel_statements held ON held.id=link.statement_id
        LEFT JOIN channel_confirmations confirmation ON confirmation.statement_id=held.id
        WHERE confirmation.statement_id IS NULL
        """;

    static boolean holdsIssue(JdbcTemplate db, String merchant, String channel, String batch, String orderRef) {
        String query = "SELECT EXISTS (" + PENDING + """
            AND held.merchant=? AND held.channel=? AND (
                EXISTS (SELECT 1 FROM channel_statement_lines line WHERE line.statement_id=held.id AND line.order_ref=?)
                OR EXISTS (SELECT 1 FROM payment_lines payment WHERE payment.batch_id=? AND payment.order_ref=?
                            AND payment.bank_ref=held.bank_ref)))
            """;
        return Boolean.TRUE.equals(db.queryForObject(query,Boolean.class,merchant,channel,orderRef,batch,orderRef));
    }

    static void requirePersonal(Reviewer reviewer) {
        if (!"TOKEN".equals(reviewer.mode()) || !reviewer.canApprove())
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "请使用个人审批身份登记跟进");
    }
    static String note(String value) {
        if (value == null || value.isBlank() || value.length() > 500)
            throw Ledger.bad("请填写 1 至 500 字经办依据");
        return value.strip();
    }
    private Watch find(String id) {
        return db.query("SELECT * FROM channel_receipt_watches WHERE statement_id=?", (rs, i) ->
            new Watch(id, rs.getString("owner_name"), rs.getDate("due_day").toLocalDate(), rs.getString("reason"),
                rs.getTimestamp("opened_at").toInstant().toString()), id).stream().findFirst().orElse(null);
    }
    public Detail detail(String id) {
        var link = db.query("""
            SELECT s.bank_batch_id AS original_batch,l.bank_batch_id,l.reviewer,l.note,l.linked_at
              FROM channel_receipt_links l JOIN channel_statements s ON s.id=l.statement_id WHERE l.statement_id=?
            """, (rs,i) -> new Link(rs.getString(1),rs.getString(2),rs.getString(3),rs.getString(4),
                rs.getTimestamp(5).toInstant().toString()),id).stream().findFirst().orElse(null);
        return new Detail(find(id),link);
    }
    @Transactional(isolation=Isolation.READ_COMMITTED)
    public Detail attach(String id, LinkInput input, Reviewer reviewer) {
        requirePersonal(reviewer);
        if (input == null || input.bankBatchId() == null || input.bankBatchId().isBlank())
            throw Ledger.bad("请选择回单实际到达的银行批次");
        String explanation = note(input.note());
        var initial = settlements.get(id);
        Settlements.lockScope(db, initial.merchant(), initial.channel());
        var records = detail(id);
        if (records.watch() == null) throw Ledger.conflict("请先登记缺回单跟进事项");
        var prior = records.link();
        if (prior != null) {
            if (prior.bankBatchId().equals(input.bankBatchId()) && prior.reviewer().equals(reviewer.reviewer())
                    && prior.note().equals(explanation)) return records;
            throw Ledger.conflict("原单已有回单补录记录");
        }
        var candidate = settlements.checkReplacement(id,input.bankBatchId());
        if (!candidate.status().equals("READY"))
            throw Ledger.conflict("补到回单未通过三方核对：" + String.join(", ",candidate.problems()));
        db.update("INSERT INTO channel_receipt_links(statement_id,bank_batch_id,reviewer,note) VALUES(?,?,?,?)",
            id,input.bankBatchId(),reviewer.reviewer(),explanation);
        String summary = initial.statementRef()+" · "+initial.bankRef()+" · "+reviewer.reviewer();
        ledger.log(initial.batchId(),"receipt_link",summary);
        if (!candidate.bankBatchId().equals(initial.batchId())) ledger.log(candidate.bankBatchId(),"receipt_link",summary);
        return detail(id);
    }

    public List<Row> due(String batchId, LocalDate through) {
        return db.query("""
            SELECT s.id,s.statement_ref,s.batch_id,s.bank_ref,
                   COALESCE((SELECT h.to_owner FROM channel_watch_handoffs h WHERE h.statement_id=s.id
                              ORDER BY h.revision DESC LIMIT 1), w.owner_name),w.due_day,l.statement_id
              FROM batch_context c JOIN channel_statements s ON s.merchant=c.merchant AND s.channel=c.channel
              JOIN channel_receipt_watches w ON w.statement_id=s.id
              LEFT JOIN channel_receipt_links l ON l.statement_id=s.id
              LEFT JOIN channel_confirmations a ON a.statement_id=s.id
             WHERE c.batch_id=? AND w.due_day<=? AND a.statement_id IS NULL
             ORDER BY w.due_day,s.statement_ref,s.id
            """, (rs,i) -> new Row(rs.getString(1),rs.getString(2),rs.getString(3),rs.getString(4),
                rs.getString(5),rs.getDate(6).toLocalDate(),rs.getString(7)!=null),batchId,through);
    }
    @Transactional(isolation=Isolation.READ_COMMITTED)
    public Detail open(String id, Open input, Reviewer reviewer) {
        requirePersonal(reviewer);
        if (input == null || input.dueDay() == null || input.dueDay().getYear() > 9999)
            throw Ledger.bad("请提供有效的约定跟进日期");
        String reason = note(input.reason());
        var statement = settlements.get(id);
        Settlements.lockScope(db, statement.merchant(), statement.channel());
        var prior = find(id);
        if (prior != null) {
            if (prior.owner().equals(reviewer.reviewer()) && prior.dueDay().equals(input.dueDay()) && prior.reason().equals(reason))
                return detail(id);
            throw Ledger.conflict("该结算单已有实名跟进记录");
        }
        var current = settlements.get(id);
        if (!current.problems().contains("BANK_MISSING") || !current.status().equals("BLOCKED"))
            throw Ledger.conflict("只可登记尚缺银行回单的结算单");
        LocalDate businessDay = db.queryForObject("SELECT business_day FROM batch_context WHERE batch_id=?", LocalDate.class, current.batchId());
        if (input.dueDay().isBefore(businessDay)) throw Ledger.bad("约定日期不能早于订单业务日");
        db.update("INSERT INTO channel_receipt_watches(statement_id,owner_name,due_day,reason) VALUES(?,?,?,?)",
            id, reviewer.reviewer(), input.dueDay(), reason);
        ledger.log(current.batchId(), "receipt_watch", current.statementRef()+" · "+reviewer.reviewer()+" · "+input.dueDay());
        return detail(id);
    }
}
