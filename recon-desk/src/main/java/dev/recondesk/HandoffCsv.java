package dev.recondesk;

import dev.recondesk.Models.Batch;
import dev.recondesk.Models.Entry;
import java.nio.charset.StandardCharsets;
import java.util.Comparator;
import java.util.List;
import java.util.Map;

final class HandoffCsv {
    private static final List<String> ORDER = List.of("OPEN", "ESCALATE", "APPROVE");
    private static final Map<String,String> DECISIONS = Map.of(
        "OPEN","待复核", "ESCALATE","已转交", "APPROVE","已确认");
    private static final Map<String,String> KINDS = Map.of(
        "MISSING","缺少流水", "ORPHAN","无对应订单", "MULTIPLE","多笔入账", "AMOUNT","金额不符");

    static byte[] encode(Batch batch, List<Entry> entries) {
        StringBuilder csv = new StringBuilder("\uFEFF批次编号,批次名称,订单编号,差异类型,应收分,实收分,净差额分,流水笔数,处理进度,复核身份,复核人,审批时间（UTC）,处理意见\r\n");
        entries.stream().filter(entry -> entry.issueId() != null)
            .sorted(Comparator.comparingInt(entry -> ORDER.indexOf(entry.decision())))
            .forEach(entry -> {
                String mode = entry.reviewIdentity();
                String identity = mode == null ? "" : switch (mode) {
                    case "TOKEN" -> "个人令牌";
                    case "DEMO" -> "共享席位";
                    default -> "历史身份未知";
                };
                csv.append(String.join(",",
                    cell(batch.id()),cell(batch.name()),cell(entry.orderRef()),cell(KINDS.get(entry.kind())),
                    Long.toString(entry.expectedCents()),Long.toString(entry.receivedCents()),
                    Long.toString(entry.receivedCents() - entry.expectedCents()),Integer.toString(entry.receipts()),
                    cell(DECISIONS.get(entry.decision())),cell(identity),cell(entry.reviewedBy()),
                    cell(entry.decidedAt() == null ? null : entry.decidedAt().toInstant().toString()),cell(entry.note())
                )).append("\r\n");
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

