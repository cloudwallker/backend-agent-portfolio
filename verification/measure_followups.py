"""Measure three shift workflows through HTTP against disposable databases."""
import argparse
import csv
import hashlib
import io
import json
import secrets
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from acceptance import completed_batch
from mysql_acceptance import private_mysql
from runtime import ROOT, free_port, java_binary, request, running


def in_parallel(call, inputs):
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(call, inputs))


def ledger(directory, environment):
    jar = ROOT / "recon-desk/target/recon-desk-1.0.0.jar"
    members = {f"调查岗{i + 1}": secrets.token_urlsafe(32) for i in range(8)}
    env = {**environment, "RECON_REVIEWERS_JSON": json.dumps(members)}
    port = free_port()
    command = [java_binary(), "-jar", str(jar), f"--server.port={port}", "--recon.sample=false"]
    if not environment:
        command.append(f"--spring.datasource.url=jdbc:h2:file:{(directory / 'ledger').as_posix()};WRITE_DELAY=0")

    def start():
        return running(command, jar.parent.parent, port, "/api/batches", env)

    def auth(name):
        return {"Authorization": "Bearer " + members[name]}

    with start() as base:
        batch = {"name": "渠道退款差额", "orders": [{"orderRef": "SHIFT-01", "amountCents": 58000}],
                 "payments": [{"orderRef": "SHIFT-01", "bankRef": "ADVICE-01", "amountCents": 57000}]}
        batch_id = request(base, "/api/batches", batch, {"Idempotency-Key": "shift-review"})["id"]
        batch_path = "/api/batches/" + batch_id
        request(base, batch_path + "/runs", {})
        entry = completed_batch(base, batch_path)["entries"][0]
        route = "/api/issues/" + entry["issueId"]
        initial = {"action": "ESCALATE", "note": "渠道少付十元，请核对调整凭证。"}
        request(base, route + "/decision", initial, auth(next(iter(members))), expected=(204,))
        investigation = route + "/investigation"
        claims = in_parallel(lambda who: request(base, investigation + "/claim", {}, auth(who), expected=(200, 409)), members)
        winners = [row["assignee"] for row in claims if row.get("state") == "CLAIMED"]
        assert len(winners) == 1
        owner = winners[0]
        form = {"evidenceRef": "ADJ-SHIFT-01", "note": "调整单与渠道手续费相符。"}
        for member in members:
            if member != owner:
                request(base, investigation + "/close", form, auth(member), expected=(403,))
        closures = in_parallel(lambda _: request(base, investigation + "/close", form, auth(owner)), range(8))
        assert all(row == closures[0] and row["state"] == "CLOSED" for row in closures)
        request(base, investigation + "/close", {**form, "note": "改写凭证意见"}, auth(owner), expected=(409,))
    with start() as base:
        case = request(base, investigation)
        final = request(base, batch_path)
        assert case == closures[0] and case["assignee"] == owner and case["evidenceRef"] == form["evidenceRef"]
        assert final["entries"][0]["decision"] == "ESCALATE" and final["entries"][0]["note"] == initial["note"]
        events = {key: sum(e["tool"] == key for e in final["trace"])
                  for key in ("human_decision", "investigation_claim", "investigation_close")}
        assert list(events.values()) == [1, 1, 1]
    return {"database": "MySQL 8.4" if environment else "H2", "competing_claims": len(claims),
            "successful_claimants": len(winners), "non_owner_closures_rejected": len(members) - 1,
            "identical_owner_closures": len(closures), "audit_events_after_restart": events,
            "jar_sha256": hashlib.sha256(jar.read_bytes()).hexdigest()}


def policies(directory):
    port = free_port()
    env = {"POLICY_ATLAS_DB": str(directory / "policy.sqlite")}
    def start():
        return running([sys.executable, "app.py", "--port", str(port)], ROOT / "policy-atlas", port, "/api/documents", env)

    with start() as base:
        context = {"question": "昆明酒店住宿每晚限额是多少？", "travel_date": "2028-04-15", "applicant_role": "项目负责人"}
        original = request(base, "/api/runs", {**context, "mode": "offline"})
        assert original["status"] == "insufficient"
        path = "/api/runs/" + original["id"] + "/review"
        request(base, path, {})
        direction = {"decision": "request_documents", "reviewer": "差旅复核岗", "note": "请补该市有效的住宿标准。"}
        request(base, path + "/resolve", direction)
        wrong = request(base, "/api/documents", {"title": "昆明住宿旧版", "body": "昆明酒店住宿每晚限额为410元。", "valid_to": "2028-04-14"})
        form = {"expected_revision": 0, "reviewer": "差旅经办岗", "note": "收到归档旧版。", "document_ids": [wrong["id"]]}
        first = request(base, path + "/supplements", form, expected=(201,))
        assert first["review"]["state"] == "awaiting_documents" and first["supplement"]["status"] == "insufficient"
        valid = request(base, "/api/documents", {"title": "昆明住宿新版", "body": "昆明酒店住宿每晚限额为510元。", "valid_from": "2028-04-15"})
        next_form = {**form, "expected_revision": 1, "note": "补入出差当日生效的制度。", "document_ids": [valid["id"]]}
        repeats = in_parallel(lambda _: request(base, path + "/supplements", next_form), range(8))
        ids = {record["supplement"]["run_id"] for record in repeats}
        assert len(ids) == 1
        request(base, path + "/supplements", {**next_form, "note": "第二份意见"}, expected=(409,))
    with start() as base:
        assert request(base, "/api/runs/" + original["id"]) == original
        review = request(base, path)["review"]
        assert review["state"] == "resolved" and review["note"] == direction["note"]
        assert len(review["supplements"]) == review["revision"] == 2
        child = request(base, "/api/runs/" + next(iter(ids)))
        assert all(child[k] == v for k, v in context.items()) and child["review_parent_id"] == original["id"]
        assert [c["document_id"] for c in child["citations"]] == [valid["id"]] and "510" in child["answer"]
    return {"submission_rounds": review["revision"], "first_round_status": first["supplement"]["status"],
            "concurrent_valid_submissions": len(repeats), "distinct_runs_for_valid_submissions": len(ids),
            "final_case_state": review["state"], "original_snapshot_equal_after_restart": True}


def parcels(directory):
    port = free_port()
    env = {"PARCEL_DB": str(directory / "parcels.sqlite"), "PARCEL_SEED": "0"}
    def start():
        return running([sys.executable, "app.py", "--port", str(port)], ROOT / "parcel-warehouse", port, "/readyz", env)

    def upload(base, name, rows):
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(["event_id", "parcel_id", "kind", "occurred_at", "promised_at", "station"])
        writer.writerows(rows)
        request(base, "/api/imports", {"filename": name, "csv": stream.getvalue()})

    schedule = ["09:00"] * 8 + ["10:00", "10:30", "10:31"]
    clock = {"reference_at": "2028-04-15T10:00:00+08:00", "window_minutes": 30}
    with start() as base:
        upload(base, "发运.csv", [(f"SCAN-{i}", f"PKG-{i:02}", "SHIPPED", "2028-04-14T16:20:00+08:00",
                                    f"2028-04-15T{hour}:00+08:00", "发运站") for i, hour in enumerate(schedule, 1)])
        snapshot = request(base, "/api/followups", clock)
        route = "/api/followups/" + snapshot["id"]
        found, offset = [], 0
        while offset is not None:
            page = request(base, route + f"?offset={offset}&limit=3")
            assert page["rows"] and len(found) < len(schedule)
            found.extend(r["parcel_id"] for r in page["rows"])
            offset = page["next_offset"]
        assert found == [f"PKG-{i:02}" for i in range(1, 11)]
        assert snapshot["counts"] == {"overdue": 8, "due_soon": 2}
        form = {"parcel_id": "PKG-08", "team": "网点运营"}
        case = request(base, route + "/handoffs", form, expected=(201,))
        evidence_path = "/api/investigations/" + case["investigation_id"]
        evidence = request(base, evidence_path)
        upload(base, "补录签收.csv", [("LATE-8", "PKG-08", "DELIVERED", "2028-04-15T08:55:00+08:00", "", "派送站")])
    with start() as base:
        new = request(base, "/api/followups", clock)
        assert new["counts"] == {"overdue": 7, "due_soon": 2}
        assert request(base, route)["counts"] == snapshot["counts"]
        assert request(base, evidence_path) == evidence
        updated = request(base, f"/api/handoffs/{case['id']}")
        assert updated["current_state"] == "on_time" and updated["status"] == "open"
    return {"shipped_parcels": len(schedule), "initial_counts": snapshot["counts"], "rows_read": len(found),
            "page_size": 3, "queued_rank_of_case": found.index(form["parcel_id"]) + 1, "after_backfill": new["counts"],
            "handoff_state_after_restart": updated["current_state"], "handoff_evidence_equal_after_restart": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-bin", type=Path, help="Use a disposable MySQL 8.4 instance for the finance workflow (default H2).")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="shift-followups-") as tmp:
        directory = Path(tmp)
        if args.mysql_bin:
            with private_mysql(args.mysql_bin) as (work, env, _):
                finance = ledger(work, env)
        else:
            finance = ledger(directory, {})
        report = {"fixture": "synthetic", "finance": finance, "travel": policies(directory),
                  "parcels": parcels(directory), "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    sources = [p for p in (ROOT / "policy-atlas").glob("*.py") if p.name not in ("evaluate.py", "measure_quality.py")]
    sources.extend((ROOT / "parcel-warehouse").glob("*.py"))
    sources.append(ROOT / "parcel-warehouse/schema.sql")
    report["python_service_sha256"] = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                                       for p in sorted(sources)}
    result = json.dumps(report, ensure_ascii=False, indent=2)
    print(result)
    if args.output:
        args.output.write_text(result + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
