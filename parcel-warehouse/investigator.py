"""Read-only analytical tools; persist a snapshot only after the tool loop finishes."""

import json
import uuid
from warehouse import metric_view, now


RULES = {
    "LATE_STATION_SCAN": "逾期签收，承诺时限后仍有到站扫描",
    "LATE_DELIVERY": "逾期签收，缺少超时到站扫描",
    "IN_TRANSIT": "已发运，尚无有效签收",
}
SAMPLE_SIZE = 5

# Mutually exclusive observed conditions. A station scan alone does not establish fault.
CLASSIFY = """
WITH classified AS (
    SELECT f.*, (SELECT e.event_id FROM scan_event e
                 WHERE e.parcel_id=f.parcel_id AND e.kind='ARRIVED'
                   AND e.occurred_at>f.promised_at AND e.occurred_at<=f.delivered_at
                 ORDER BY e.occurred_at DESC,e.event_id LIMIT 1) AS station_id
    FROM parcel_fact f WHERE f.day=? AND (f.delivered_at IS NULL OR f.delivered_at>f.promised_at)
), labeled AS (
    SELECT *, CASE WHEN delivered_at IS NULL THEN 'IN_TRANSIT'
                   WHEN station_id IS NOT NULL THEN 'LATE_STATION_SCAN' ELSE 'LATE_DELIVERY' END AS code
    FROM classified
)
SELECT *,COUNT(*) OVER (PARTITION BY code) AS total,
       ROW_NUMBER() OVER(PARTITION BY code ORDER BY parcel_id) AS seq
FROM labeled
"""


def investigate(db, day):
    # A consistent revision and its trace must refer to the same event set.
    db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT * FROM daily_metric WHERE day=?", (day,)).fetchone()
    if not row:
        return None
    metrics = metric_view(row)
    steps = [
        {
            "tool": "read_partition",
            "observation": f"读取 {day} 发运分区第 {metrics['revision']} 版，共 {metrics['shipped']} 件。",
        }
    ]
    findings = {}
    if metrics["late"] or metrics["in_transit"]:
        samples = db.execute(
            "SELECT * FROM (" + CLASSIFY + ") WHERE seq<=? ORDER BY code,seq", (day, SAMPLE_SIZE)
        ).fetchall()
        steps.append(
            {
                "tool": "classify_exceptions",
                "observation": f"按签收及承诺时间聚合，逾期 {metrics['late']} 件，尚未签收 {metrics['in_transit']} 件。",
            }
        )
        for sample in samples:
            code = sample["code"]
            group = findings.setdefault(
                code,
                {
                    "code": code,
                    "title": RULES[code],
                    "count": sample["total"],
                    "parcel_ids": [],
                    "evidence": [],
                },
            )
            group["parcel_ids"].append(sample["parcel_id"])
            # Include the promised timestamp on the shipment, plus the matching observation(s).
            facts = db.execute(
                """SELECT event_id,parcel_id,kind,occurred_at,promised_at,station,batch_id,row_number
                                  FROM scan_event WHERE event_id IN (?,?,?) ORDER BY occurred_at,event_id""",
                (sample["ship_id"], sample["station_id"], sample["delivery_id"]),
            )
            group["evidence"].extend(dict(r) for r in facts)
        count = sum(len(group["evidence"]) for group in findings.values())
        steps.append(
            {
                "tool": "read_scan_evidence",
                "observation": f"每类最多取 {SAMPLE_SIZE} 件原始事件样本，本次引用 {count} 条扫描记录。",
            }
        )
    else:
        steps.append(
            {
                "tool": "check_completion",
                "observation": "分区内没有逾期签收或待签收包裹，跳过异常样本检索。",
            }
        )
    summary = f"{day} 发运 {metrics['shipped']} 件，签收 {metrics['delivered']} 件，其中逾期 {metrics['late']} 件；尚未签收 {metrics['in_transit']} 件。"
    steps.append({"tool": "summarize", "observation": "固化指标版本、分类计数及引用的原始扫描。"})
    report = {
        "id": uuid.uuid4().hex,
        "day": day,
        "metrics": metrics,
        "findings": list(findings.values()),
        "trace": steps,
        "summary": summary,
        "created_at": now(),
    }
    db.execute(
        "INSERT INTO investigation VALUES (?,?,?,?)",
        (report["id"], day, report["created_at"], json.dumps(report, ensure_ascii=False)),
    )
    return report
