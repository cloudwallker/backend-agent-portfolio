"""Exercise a live SQLite backup, independent restore and producer resume over HTTP."""
import argparse
import hashlib
import json
import platform
import sqlite3
from urllib.parse import urlencode
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from acceptance import check, request, server

REPO = Path(__file__).resolve().parents[2]
SHARED_TOOL = REPO / "verification/sqlite_backup.py"
if not SHARED_TOOL.is_file():
    SHARED_TOOL = Path(__file__).resolve().with_name("sqlite_backup.py")
sys.path.insert(0, str(SHARED_TOOL.parent))
from sqlite_backup import create_backup, restore_backup

SOURCE = "recovery-stream"
CHUNKS = f"/api/streams/{SOURCE}/chunks"
DAY = "2026-11-05"
PARCEL = "R-001"
SECOND = "R-002"


def event(event_id, parcel, kind, hm, station, promise=""):
    return {"event_id": event_id, "parcel_id": parcel, "kind": kind, "station": station,
            "occurred_at": f"{DAY}T{hm}:00+08:00",
            "promised_at": f"{DAY}T{promise}:00+08:00" if promise else ""}


PREFIX = [
    event("r1-ship", PARCEL, "SHIPPED", "08:00", "合成始发站", "09:00"),
    event("r1-arrive", PARCEL, "ARRIVED", "08:40", "合成派送站"),
    event("r2-ship", SECOND, "SHIPPED", "10:05", "合成始发站", "13:00"),
]
RECEIPT = [event("r1-sign", PARCEL, "DELIVERED", "08:55", "合成派送站")]


def api(base, path, payload=None, status=200):
    actual, result = request(base, path, payload)
    check(actual == status, f"{path} returned {actual}, expected {status}")
    return result


def observe(base, case_id, evidence_id, queue_id):
    streams = api(base, "/api/streams")
    return {
        "streams": streams["sources"],
        "chunks": streams["recent_chunks"],
        "case": api(base, f"/api/handoffs/{case_id}"),
        "evidence": api(base, f"/api/investigations/{evidence_id}"),
        "queue": api(base, f"/api/followups/{queue_id}"),
        "parcel": api(base, f"/api/parcels/{PARCEL}"),
        "other_parcel": api(base, f"/api/parcels/{SECOND}"),
        "dashboard": api(base, "/api/dashboard"),
        "partition": api(base, f"/api/partitions/{DAY}"),
    }


def counts(state):
    streams, = state["streams"]
    check(streams["source"] == SOURCE, "unexpected stream source")
    scans = state["parcel"]["events"] + state["other_parcel"]["events"]
    return {"next_offset": streams["next_offset"], "stream_chunks": len(state["chunks"]),
            "import_batches": len(state["dashboard"]["batches"]),
            "unique_scans": len({row["event_id"] for row in scans}),
            "raw_scans": len(scans), "partition_revisions": len(state["partition"]["revisions"])}


def check_stage(state, signed):
    n = int(signed)
    check(counts(state) == {"next_offset": 3 + n, "stream_chunks": 1 + n, "import_batches": 1 + n,
                           "unique_scans": 3 + n, "raw_scans": 3 + n, "partition_revisions": 1 + n},
          "unexpected checkpoint, batch, scan or revision count")
    check(state["streams"][0]["chunk_count"] == 1 + n, "checkpoint chunk counter")
    day = state["partition"]["metrics"]
    check([day[k] for k in ("shipped", "delivered", "on_time", "late", "in_transit", "on_time_rate")]
          == [2, n, n, 0, 2 - n, 100.0 if signed else None], "daily metrics do not match fixture")
    ids = [row["event_id"] for row in state["parcel"]["events"]]
    check(ids == ["r1-ship", "r1-arrive"] + (["r1-sign"] if signed else []), "parcel event history")
    check([row["event_id"] for row in state["other_parcel"]["events"]] == ["r2-ship"], "second parcel")
    check(state["case"]["current_state"] == ("on_time" if signed else "in_transit"), "case fact")


def commit_receipt(base, offset):
    result = api(base, CHUNKS, {"offset": offset, "events": RECEIPT}, 201)
    check(result["next_offset"] == 4 and result["accepted"] == 1 and not result["replayed"]
          and result["affected_days"] == [DAY], "receipt commit")
    batch = api(base, f"/api/imports/{result['batch_id']}")
    check((batch["late_events"], batch["duplicates"], batch["rejected"]) == (1, 0, 0), "receipt accounting")
    return result


def replay(base, offset, events, receipt):
    result = api(base, CHUNKS, {"offset": offset, "events": events})
    check(result == {**receipt, "replayed": True}, "stream replay must return original receipt")


def drill(folder):
    source, archive, restored = (folder / name for name in ("origin.sqlite", "warehouse-backup", "restored.sqlite"))
    with server(source) as live:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as pinned:
            check(pinned.execute("PRAGMA journal_mode").fetchone()[0] == "wal", "expected WAL")
            pinned.execute("BEGIN")
            check(pinned.execute("SELECT COUNT(*) FROM scan_event").fetchone()[0] == 0, "empty fixture")
            first = api(live, CHUNKS, {"offset": 0, "events": PREFIX}, 201)
            plan_body = {"station":"合成始发站","day":DAY,"filename":"shift.csv",
                         "csv":f"parcel_id\n{PARCEL}\nR-MISSING\n","expected_version":0}
            submitted_plan = api(live,"/api/manifests",plan_body,201)
            plan_url = f"/api/manifests/{submitted_plan['id']}"
            plan = api(live,plan_url)
            dispatch = api(live,plan_url + "/checks",{},201)
            check(dispatch["counts"] == {"planned":2,"local":1,"other_station":0,"missing":1,"unexpected":1}
                  and plan["version"] == 1, "dispatch plan snapshot baseline")
            proof = {r["parcel_id"]:r for r in dispatch["rows"]}
            check([(p["parcel_id"],p["row_number"]) for p in plan["lines"]] == [(PARCEL,2),("R-MISSING",3)]
                  and proof["R-MISSING"]["scan"] is None and proof["R-MISSING"]["plan_row"] == 3
                  and proof[PARCEL]["scan"]["event_id"] == "r1-ship" and proof[PARCEL]["scan"]["row_number"] == 2
                  and proof[SECOND]["scan"]["event_id"] == "r2-ship" and proof[SECOND]["scan"]["row_number"] == 4
                  and all(proof[p]["scan"]["batch_id"] == first["batch_id"] for p in (PARCEL,SECOND)), "dispatch lineage")
            api(live, f"/api/manifest-checks/{dispatch['id']}/cases", {}, 201)
            backlog_url = "/api/dispatch-case-backlog?" + urlencode(
                {"station": plan["station"], "team":"网点运营", "as_of":"2026-11-08", "min_days":2})
            before_backlog = api(live, backlog_url)
            check({r["parcel_id"] for r in before_backlog["cases"]} == {SECOND,"R-MISSING"}
                  and all(r["age_days"] == 3 for r in before_backlog["cases"]), "backlog cut-off or source cases")
            work_id = next(r["id"] for r in before_backlog["cases"] if r["parcel_id"] == SECOND)
            work_path = f"/api/dispatch-cases/{work_id}"
            before_work = api(live, work_path)
            queue = api(live, "/api/followups", {"reference_at": f"{DAY}T10:15:00+08:00"}, 201)
            check(queue["counts"] == {"overdue": 1, "due_soon": 0}, "overdue fixture")
            case = api(live, f"/api/followups/{queue['id']}/handoffs",
                       {"parcel_id": PARCEL, "team": "网点运营"}, 201)
            ids = (case["id"], case["investigation_id"], queue["id"])
            checkpoint = observe(live, *ids)
            check_stage(checkpoint, False)
            check((case["status"], case["version"], case["team"]) == ("open", 1, "网点运营"), "original case")
            report = checkpoint["evidence"]
            evidence = report["findings"][0]["evidence"]
            check((report["kind"], report["bucket"], report["parcel_id"]) == ("followup", "overdue", PARCEL),
                  "case origin")
            check([(e["event_id"], e["batch_id"], e["row_number"]) for e in evidence] ==
                  [("r1-ship", first["batch_id"], 2), ("r1-arrive", first["batch_id"], 3)], "citation coordinates")
            for e, raw in zip(evidence, checkpoint["parcel"]["events"]):
                check(all(raw[k] == v for k, v in e.items()), "citation disagrees with original scan")
            # Hold an older reader across the backup so these commits still reside in the WAL.
            archive_digest = create_backup(source, archive)
            check(pinned.execute("SELECT COUNT(*) FROM scan_event").fetchone()[0] == 0, "pinned reader changed")
        commit_receipt(live, 3)
        case_path = f"/api/handoffs/{case['id']}/actions"
        api(live, case_path, {"version": 1, "action": "close", "note": "源库已核实签收"})
        source_final = observe(live, *ids)
        check_stage(source_final, True)
        source_actions = [e["action"] for e in source_final["case"]["history"]]
        check(source_actions == ["create", "close"] and source_final["case"]["status"] == "closed"
              and source_final["evidence"] == report, "source close")
        check(not restored.exists(), "restore destination already exists")
        restored_digest = restore_backup(archive, restored, expected_sha256=archive_digest)
        check(hashlib.sha256(restored.read_bytes()).hexdigest() == restored_digest == archive_digest,
              "restored bytes differ from archive before service startup")
        with server(restored) as copy:
            dispatch_url = f"/api/manifest-checks/{dispatch['id']}"
            check(api(copy,plan_url) == plan and api(copy,dispatch_url) == dispatch,
                  "dispatch manifest version, original source lines, or evidence changed during restore")
            check(api(copy,"/api/manifests",plan_body) == submitted_plan
                  and api(copy,plan_url + "/checks",{}) == dispatch, "dispatch replay changed identity")
            dispatch_history = api(copy,plan_url + "/checks")["checks"]
            check(len(dispatch_history) == 1 and dispatch_history[0]["id"] == dispatch["id"]
                  and len(api(copy,"/api/manifests")["manifests"]) == 1, "duplicate restored dispatch records")
            check(api(copy, backlog_url) == before_backlog and api(copy, work_path) == before_work,
                  "restored shift backlog or intake evidence changed")
            restored_before = observe(copy, *ids)
            check(restored_before == checkpoint, "restored checkpoint, evidence or history differs")
            resume = counts(restored_before)["next_offset"]
            replay(copy, 0, PREFIX, first)
            check(observe(copy, *ids) == restored_before, "prefix replay changed restored business state")
            resumed = commit_receipt(copy, resume)
            caught_up = observe(copy, *ids)
            check_stage(caught_up, True)
            replay(copy, resume, RECEIPT, resumed)
            check(observe(copy, *ids) == caught_up, "replayed receipt changed business state")
            api(copy, case_path, {"version": 1, "action": "transfer", "team": "客户服务", "note": "恢复库核对回单"})
            independent = observe(copy, *ids)
            actions = [e["action"] for e in independent["case"]["history"]]
            check(actions == ["create", "transfer"] and independent["case"]["team"] == "客户服务"
                  and independent["case"]["status"] == "open", "restored case history")
            check(independent["evidence"] == report and source_final["parcel"] == independent["parcel"]
                  and source_final["partition"]["metrics"] == independent["partition"]["metrics"],
                  "original evidence or caught-up facts differ")
            check(observe(live, *ids) == source_final, "independent restore or resume changed source state")
            corrected = api(copy, "/api/manifests", {**plan_body, "expected_version":1,
                            "csv":plan_body["csv"]+SECOND+"\n", "filename":"恢复班组清单更正.csv"}, 201)
            fresh = api(copy, work_path+"/checks", {}, 201)
            check(fresh["manifest_id"] == corrected["id"], "resumed case used an old manifest")
            signed = api(copy, work_path+"/resolution", {"check_id":fresh["id"],
                         "reviewer":"恢复班组","note":"最新更正版补入计划外件，已逐行核对原始首发。"}, 201)
            remaining = api(copy, backlog_url)
            check(signed["resolution"]["outcome"] == "matched_local" and signed["origin"] == before_work["origin"]
                  and signed["original_row"] == before_work["original_row"]
                  and [r["parcel_id"] for r in remaining["cases"]] == ["R-MISSING"], "recovered queue closure")
            check(api(live, backlog_url) == before_backlog and api(live, work_path) == before_work,
                  "restored closure changed original backlog")
    module = Path(__file__).resolve()
    scripts = [module, module.with_name("acceptance.py"), module.parents[1]/"manifests.py",
               module.parents[1]/"dispatch_cases.py", SHARED_TOOL]
    return {"scope": "synthetic; online WAL snapshot; isolated restore; HTTP business-state assertions",
            "environment": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
            "snapshot": counts(checkpoint), "restored_before_resume": counts(restored_before),
            "restored_after_resume": counts(independent), "live_final": counts(source_final),
            "late_receipt_rows": resumed["accepted"], "unchanged_replays": 2,
            "matched_evidence_rows": len(evidence), "source_case_actions": source_actions,
            "restored_dispatch": {"plan_version":plan["version"],"plan_source_rows":len(plan["lines"]),
                                  "scan_evidence_rows":sum(r["scan"] is not None for r in dispatch["rows"]),
                                  "counts":dispatch["counts"],"snapshots_after_replay":len(dispatch_history)},
            "restored_case_actions": actions, "source_state_unchanged_during_restore": True,
            "restored_shift_backlog": {"before":before_backlog["total"], "after_manifest_correction":remaining["total"],
                                       "source_still_open":before_backlog["total"], "evidence_exact":True},
            "restored_bytes_match_backup_before_startup": True,
            "sha256": {f.relative_to(REPO).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest() for f in scripts}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Write the verified business counters to JSON")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="parcel-recovery-") as tmp:
        result = drill(Path(tmp).resolve())
    output = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_bytes(output.encode("utf-8"))
    print(output, end="")
