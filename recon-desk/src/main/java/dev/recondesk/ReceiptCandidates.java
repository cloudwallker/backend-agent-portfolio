package dev.recondesk;

import java.time.LocalDate;
import java.util.List;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

@Service
public class ReceiptCandidates {
    public record Batch(String batchId, String batchName, LocalDate businessDay, long amountCents) {}
    public record Result(String status, String bankRef, long expectedNetCents, long totalReceipts,
                         boolean truncated, List<Batch> candidates, List<Batch> ambiguousReceipts, List<String> reasons) {}

    private static final String RECEIPTS = """
        FROM batch_context c JOIN payment_lines p ON p.batch_id=c.batch_id
        JOIN batches b ON b.id=c.batch_id
        WHERE c.merchant=? AND c.channel=? AND p.bank_ref=?
        """;

    private final JdbcTemplate db;
    private final ReceiptWatches watches;
    private final Settlements settlements;

    ReceiptCandidates(JdbcTemplate db, ReceiptWatches watches, Settlements settlements) {
        this.db = db;
        this.watches = watches;
        this.settlements = settlements;
    }

    @Transactional(isolation=Isolation.REPEATABLE_READ, readOnly=true)
    public Result search(String statementId, int limit) {
        if (limit < 1 || limit > 50) throw Ledger.bad("明细条数须在 1 至 50 之间");
        var sheet = settlements.get(statementId);
        var detail = watches.detail(statementId);
        String closed = sheet.status().equals("CONFIRMED") ? "CONFIRMED"
            : detail.link() != null ? "ALREADY_LINKED" : detail.watch() == null ? "NO_WATCH" : null;
        if (closed != null) return new Result(closed, sheet.bankRef(), sheet.netCents(), 0, false,
            List.of(), List.of(), List.of());

        // Repeated vouchers anywhere in this scope also block a signed attachment, even when only
        // one row has the expected amount. Count before limiting the evidence shown to the reviewer.
        var scope = new Object[]{sheet.merchant(), sheet.channel(), sheet.bankRef()};
        long total = db.queryForObject("SELECT COUNT(*) " + RECEIPTS, Long.class, scope);
        if (total == 0) return new Result("NO_MATCH", sheet.bankRef(), sheet.netCents(), total, false,
            List.of(), List.of(), List.of("BANK_MISSING"));
        var rows = db.query("SELECT b.id,b.batch_name,c.business_day,p.cents " + RECEIPTS
            + " ORDER BY c.business_day,b.id LIMIT ?", (rs, i) -> new Batch(rs.getString(1),rs.getString(2),
                rs.getDate(3).toLocalDate(),rs.getLong(4)), sheet.merchant(),sheet.channel(),sheet.bankRef(),limit);
        if (total > 1) return new Result("AMBIGUOUS", sheet.bankRef(), sheet.netCents(), total, total > rows.size(),
            List.of(), rows, List.of("BANK_AMBIGUOUS"));

        var receipt = rows.get(0);
        if (receipt.batchId().equals(sheet.bankBatchId())) return new Result("NO_MATCH", sheet.bankRef(),
            sheet.netCents(), total, false, List.of(), List.of(), List.of("ORIGINAL_BATCH"));
        var review = settlements.checkReplacement(statementId, receipt.batchId());
        boolean eligible = review.status().equals("READY");
        return new Result(eligible ? "MATCH" : "NO_MATCH", sheet.bankRef(), sheet.netCents(), total, false,
            eligible ? rows : List.of(), List.of(), review.problems());
    }
}
