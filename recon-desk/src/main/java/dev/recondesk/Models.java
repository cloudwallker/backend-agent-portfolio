package dev.recondesk;

import java.time.OffsetDateTime;
import java.util.List;
import com.fasterxml.jackson.annotation.JsonInclude;

public class Models {
    public record Order(String orderRef, Long amountCents) {}
    public record Payment(String bankRef, String orderRef, Long amountCents) {}
    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record Import(String name, List<Order> orders, List<Payment> payments,
                         String merchant, String channel, String businessDate) {
        public Import(String name, List<Order> orders, List<Payment> payments) {
            this(name,orders,payments,null,null,null);
        }
    }
    public record Batch(String id, String name, OffsetDateTime createdAt, int orderCount, int paymentCount,
                        String merchant, String channel, String businessDate) {}
    public record Confirmation(String orderIssueId, String paymentIssueId, String note) {}
    public record CrossDayMatch(String orderIssueId,String paymentIssueId,String orderBatchId,String paymentBatchId,
        String orderRef,String bankRef,long amountCents,String merchant,String channel,String orderDate,String paymentDate,
        String id,String confirmedBy,OffsetDateTime confirmedAt,String note) {}
    public record CrossDayView(List<CrossDayMatch> candidates,List<CrossDayMatch> confirmed) {}
    public record Run(String id, String stage, int failures) {}
    public record Entry(String orderRef, long expectedCents, long receivedCents, int receipts,
                        String kind, String issueId, String decision, String note, String reviewedBy,
                        String reviewIdentity, OffsetDateTime decidedAt) {}
    public record Event(long id, String tool, String detail, OffsetDateTime at) {}
    public record Investigation(String issueId,String state,String assignee,OffsetDateTime claimedAt,
                                String evidenceRef,String note,OffsetDateTime closedAt) {}
    public record ClaimRequest() {}
    public record Closure(String evidenceRef,String note) {}
    public record Detail(Batch batch, Run run, List<Entry> entries, List<Event> trace,
                         List<Investigation> investigations,int followupCount,List<Settlements.Use> settlementUses) {}
    public record Reviewer(String mode, String reviewer, boolean canApprove) {}
    public record Decision(String action, String note) {}
    public record Id(String id) {}
}

