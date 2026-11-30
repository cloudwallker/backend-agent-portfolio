package dev.recondesk;

import java.time.OffsetDateTime;
import java.util.List;

public class Models {
    public record Order(String orderRef, Long amountCents) {}
    public record Payment(String bankRef, String orderRef, Long amountCents) {}
    public record Import(String name, List<Order> orders, List<Payment> payments) {}
    public record Batch(String id, String name, OffsetDateTime createdAt, int orderCount, int paymentCount) {}
    public record Run(String id, String stage, int failures) {}
    public record Entry(String orderRef, long expectedCents, long receivedCents, int receipts,
                        String kind, String issueId, String decision, String note, String reviewedBy,
                        String reviewIdentity, OffsetDateTime decidedAt) {}
    public record Event(long id, String tool, String detail, OffsetDateTime at) {}
    public record Detail(Batch batch, Run run, List<Entry> entries, List<Event> trace) {}
    public record Reviewer(String mode, String reviewer, boolean canApprove) {}
    public record Decision(String action, String note) {}
    public record Id(String id) {}
}

