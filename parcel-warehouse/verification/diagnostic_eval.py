"""Compare the diagnostic API with hand-labelled parcel histories and a simple baseline."""
import json
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

from acceptance import request, server, upload


class Case(NamedTuple):
    name: str
    # The letter denotes a scan type. The number distinguishes events of that type.
    scans: tuple
    label: str
    evidence: tuple


ON_TIME = "ON_TIME"
LATE = "LATE_DELIVERY"
STATION = "LATE_STATION_SCAN"
OPEN = "IN_TRANSIT"
KINDS = {"S": "SHIPPED", "A": "ARRIVED", "D": "DELIVERED"}
CASES = (
    Case("提前签收", (("D1", "11:45:00"),), ON_TIME, ()),
    Case("恰好按时签收", (("D1", "12:00:00"),), ON_TIME, ()),
    Case("逾期一微秒", (("D1", "12:00:00.000001"),), LATE, ("S1", "D1")),
    Case("承诺时刻到站后逾期", (("A1", "12:00:00"), ("D1", "13:00:00")), LATE, ("S1", "D1")),
    Case("逾期后到站再签收", (("A1", "12:30:00"), ("D1", "13:00:00")), STATION, ("S1", "A1", "D1")),
    Case("签收后补扫到站", (("D1", "13:00:00"), ("A1", "13:30:00")), LATE, ("S1", "D1")),
    Case("到站与逾期签收同刻", (("D1", "13:00:00"), ("A1", "13:00:00")), STATION, ("S1", "A1", "D1")),
    Case("到站后仍待签收", (("A1", "12:30:00"),), OPEN, ("S1",)),
    Case("唯一签收早于发运", (("D1", "07:59:59"),), OPEN, ("S1",)),
    Case("两次晚到站取最近观察", (("A2", "12:50:00"), ("D1", "13:00:00"), ("A1", "12:10:00")),
         STATION, ("S1", "A2", "D1")),
    Case("两次签收取首先生效者", (("D2", "13:00:00"), ("D1", "11:59:59")), ON_TIME, ()),
    Case("乱序上传仍还原逾期证据", (("D1", "15:00:00"), ("A1", "14:00:00")), STATION, ("S1", "A1", "D1")),
)


def baseline(scans):
    # A common SLA report only considers shipment and signature times.
    signatures = [when for key, when in scans if key.startswith("D") and when >= "08:00:00"]
    if not signatures:
        return OPEN
    return ON_TIME if min(signatures) <= "12:00:00" else LATE


def evaluate(base, index, case):
    day = (date(2026, 4, 1) + timedelta(days=index)).isoformat()
    parcel_id = f"EVAL-{index:02}"
    rows = []
    # The shipment is intentionally last in the input, independent of event time.
    for key, clock in (*case.scans, ("S1", "08:00:00")):
        kind = KINDS[key[0]]
        deadline = f"{day}T12:00:00+08:00" if kind == "SHIPPED" else ""
        rows.append((parcel_id + "-" + key, parcel_id, kind, f"{day}T{clock}+08:00", deadline, "验收站"))
    status, batch = upload(base, rows, f"{parcel_id}.csv")
    if status != 201 or batch["accepted"] != len(rows):
        raise RuntimeError(f"{case.name} 样本入库失败")
    _, report = request(base, "/api/investigations", {"day": day})
    findings = report["findings"]
    labels = [f["code"] for f in findings] or [ON_TIME]
    if findings:
        classification_ok = labels == [case.label] and findings[0]["count"] == 1 and findings[0]["parcel_ids"] == [parcel_id]
    else:
        classification_ok = case.label == ON_TIME and report["metrics"]["on_time"] == 1
    expected_tools = ["read_partition", "check_completion", "summarize"] if case.label == ON_TIME else [
        "read_partition", "classify_exceptions", "read_scan_evidence", "summarize"]
    actual = [event for f in findings for event in f["evidence"]]
    expected_ids = sorted(parcel_id + "-" + key for key in case.evidence)
    evidence_ok = sorted(event["event_id"] for event in actual) == expected_ids
    for event in actual:
        line = event["row_number"]
        if not (2 <= line <= len(rows) + 1):
            evidence_ok = False
            continue
        row = rows[line - 2]
        evidence_ok &= (
            event["event_id"] == row[0] and event["parcel_id"] == row[1] and event["kind"] == row[2]
            and datetime.fromisoformat(event["occurred_at"].replace("Z", "+00:00")) == datetime.fromisoformat(row[3])
            and event["station"] == row[5] and event["batch_id"] == batch["id"]
        )
        promise = event["promised_at"]
        if row[4]:
            evidence_ok &= bool(promise) and datetime.fromisoformat(promise.replace("Z", "+00:00")) == datetime.fromisoformat(row[4])
        else:
            evidence_ok &= promise is None
    return {
        "case": case.name, "expected": case.label, "actual": labels, "classification_ok": classification_ok,
        "baseline": baseline(case.scans), "evidence_ok": evidence_ok,
        "trace_ok": [step["tool"] for step in report["trace"]] == expected_tools,
    }


def main():
    with tempfile.TemporaryDirectory(prefix="diagnostic-eval-") as tmp:
        with server(Path(tmp) / "evaluation.sqlite") as base:
            results = [evaluate(base, i, case) for i, case in enumerate(CASES)]
    summary = {
        "cases": len(results), "baseline_correct": sum(r["baseline"] == r["expected"] for r in results),
        "agent_correct": sum(r["classification_ok"] for r in results),
        "evidence_exact": sum(r["evidence_ok"] for r in results), "tool_sequences_exact": sum(r["trace_ok"] for r in results),
    }
    print(json.dumps({"summary": summary, "results": results}, indent=2, ensure_ascii=False))
    return all(r["classification_ok"] and r["trace_ok"] and r["evidence_ok"] for r in results)


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
