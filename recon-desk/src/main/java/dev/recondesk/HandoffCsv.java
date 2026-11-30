package dev.recondesk;

import dev.recondesk.Models.Batch;
import dev.recondesk.Models.Entry;
import dev.recondesk.Models.CrossDayMatch;
import dev.recondesk.Models.Investigation;
import java.util.HashMap;
import java.nio.charset.StandardCharsets;
import java.util.Comparator;
import java.util.List;
import java.util.Map;

final class HandoffCsv {
    private static final List<String> ORDER = List.of("OPEN","ESCALATE","CLAIMED","APPROVE","CROSS_DAY","CHANNEL","CLOSED");
    private static final Map<String,String> DECISIONS = Map.of(
        "OPEN","待复核", "ESCALATE","已转交", "CLAIMED","调查中", "APPROVE","已确认", "CROSS_DAY","跨日已核销", "CHANNEL","渠道已核销", "CLOSED","调查已结案");
    private static final Map<String,String> KINDS = Map.of(
        "MISSING","缺少流水", "ORPHAN","无对应订单", "MULTIPLE","多笔入账", "AMOUNT","金额不符");

    private static String progress(Entry entry,CrossDayMatch link,Investigation investigation) {
        if (link!=null) return "CROSS_DAY";
        if (investigation!=null && !"WAITING".equals(investigation.state())) return investigation.state();
        return entry.decision();
    }

    static byte[] encode(Batch batch,List<Entry> entries,List<CrossDayMatch> links,
                         List<Investigation> investigations,List<Settlements.Use> uses,boolean extended) {
        Map<String,Settlements.Use> channel=new HashMap<>();
        uses.forEach(u->channel.put(u.issueId(),u));
        Map<String,Investigation> cases=new HashMap<>();
        for (Investigation item:investigations) cases.put(item.issueId(),item);
        Map<String,CrossDayMatch> byIssue = new HashMap<>();
        for (CrossDayMatch link : links) {
            byIssue.put(link.orderIssueId(),link);
            byIssue.put(link.paymentIssueId(),link);
        }
        StringBuilder csv = new StringBuilder("\uFEFF批次编号,批次名称,订单编号,差异类型,应收分,实收分,净差额分,流水笔数,处理进度,复核身份,复核人,审批时间（UTC）,处理意见");
        if (extended) csv.append(",调查经办人,受理时间（UTC）,结案凭证号,结案时间（UTC）,结案意见");
        csv.append("\r\n");
        entries.stream().filter(entry -> entry.issueId() != null)
            .sorted(Comparator.comparingInt(entry -> ORDER.indexOf(channel.containsKey(entry.issueId()) ? "CHANNEL" : progress(entry,byIssue.get(entry.issueId()),cases.get(entry.issueId())))))
            .forEach(entry -> {
                CrossDayMatch link=byIssue.get(entry.issueId());
                Investigation investigation=cases.get(entry.issueId());
                Settlements.Use settlement=channel.get(entry.issueId());
                String mode = link==null && settlement==null ? entry.reviewIdentity() : "TOKEN";
                String identity = mode == null ? "" : switch (mode) {
                    case "TOKEN" -> "个人令牌";
                    case "DEMO" -> "共享席位";
                    default -> "历史身份未知";
                };
                csv.append(String.join(",",
                    cell(batch.id()),cell(batch.name()),cell(entry.orderRef()),cell(KINDS.get(entry.kind())),
                    Long.toString(entry.expectedCents()),Long.toString(entry.receivedCents()),
                    Long.toString(entry.receivedCents() - entry.expectedCents()),Integer.toString(entry.receipts()),
                    cell(DECISIONS.get(settlement!=null ? "CHANNEL" : progress(entry,link,investigation))),cell(identity),
                    cell(settlement!=null ? settlement.reviewer() : link==null ? entry.reviewedBy() : link.confirmedBy()),
                    cell(settlement!=null ? settlement.at().toInstant().toString() : link!=null ? link.confirmedAt().toInstant().toString() :
                        entry.decidedAt()==null ? null : entry.decidedAt().toInstant().toString()),
                    cell(settlement!=null ? settlement.statementRef()+" · "+settlement.bankRef()+" · "+settlement.note() :
                         link==null ? entry.note() : link.paymentDate()+" · "+link.bankRef()+" · "+link.note())
                ));
                if (extended) {
                    if (investigation==null || investigation.assignee()==null) csv.append(",,,,,");
                    else csv.append(',').append(String.join(",",cell(investigation.assignee()),
                        cell(investigation.claimedAt().toInstant().toString()),cell(investigation.evidenceRef()),
                        cell(investigation.closedAt()==null ? null : investigation.closedAt().toInstant().toString()),
                        cell(investigation.note())));
                }
                csv.append("\r\n");
            });
        return csv.toString().getBytes(StandardCharsets.UTF_8);
    }

    // Quoting alone does not prevent spreadsheet applications from evaluating a cell.
    private static String cell(String value) {
        if (value == null || value.isEmpty()) return "";
        boolean controlPrefix = false;
        int start = 0;
        while (start < value.length()) {
            char c = value.charAt(start);
            if (!Character.isWhitespace(c) && !Character.isSpaceChar(c) && c != '\uFEFF') break;
            if (c == '\t' || c == '\r' || c == '\n') controlPrefix = true;
            start++;
        }
        boolean formula = start < value.length() && "=+-@＝＋－＠".indexOf(value.charAt(start)) >= 0;
        String safe = controlPrefix || formula ? "'" + value : value;
        return "\"" + safe.replace("\"", "\"\"") + "\"";
    }

    private HandoffCsv() {}
}

