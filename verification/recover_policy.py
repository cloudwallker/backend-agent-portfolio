"""Exercise an online SQLite backup and an independent Policy Atlas recovery over HTTP."""

import argparse
from contextlib import closing
import hashlib
import json
from operator import itemgetter
from pathlib import Path
import sqlite3
import sys
import tempfile

from runtime import HTTP, ROOT, free_port, request, running
from sqlite_backup import create_backup, restore_backup


CONTEXT = {"question": "昆明酒店住宿每晚限额是多少？", "travel_date": "2028-04-15",
           "applicant_role": "项目负责人", "mode": "offline"}


def service(database):
    port = free_port()
    env = {"POLICY_ATLAS_DB": str(database), "POLICY_TRUSTED_HOSTS": "127.0.0.1"}
    return running([sys.executable, "-B", "app.py", "--port", str(port)],
                   ROOT / "policy-atlas", port, "/api/documents", env)


def import_policy(base, title, limit):
    body = f"昆明酒店住宿每晚限额为{limit}元，仅适用于项目负责人。"
    form = {"title": title, "body": body, "valid_from": CONTEXT["travel_date"]}
    added = request(base, "/api/documents", form, expected=(201,))
    document = request(base, f"/api/documents/{added['id']}")
    clause, = document["clauses"]
    assert clause["text"] == body and clause["ordinal"] == 1
    return {**clause, "document_id": document["id"], "title": title,
            "valid_from": form["valid_from"], "valid_to": None}


def check_run(run, expected_citations):
    assert all(run[k] == v for k, v in CONTEXT.items()) and run["status"] == "conflict"
    assert run["trace"] and run["trace"][-1]["tool"] == "finish"
    by_id = itemgetter("id")
    assert sorted(run["citations"], key=by_id) == sorted(expected_citations, key=by_id)


def submit_round(base, review_path, revision, attachment, note):
    form = {"expected_revision": revision, "document_ids": [attachment["document_id"]],
            "reviewer": "制度核对岗", "note": note}
    result = request(base, review_path + "/supplements", form, expected=(201,))
    entry = result["supplement"]
    assert entry["revision"] == revision + 1 and entry["note"] == note
    assert entry["document_ids"] == form["document_ids"] and not entry["closes_case"]
    assert result["review"]["state"] == "awaiting_documents"
    return form, entry


def read_state(base, review_path):
    history = request(base, "/api/runs")
    return {
        "history": history,
        "runs": {r["id"]: request(base, "/api/runs/" + r["id"]) for r in history},
        "documents": request(base, "/api/documents"),
        "review": request(base, review_path)["review"],
        "queue": request(base, "/api/reviews?state=awaiting_documents"),
    }


def exercise(directory):
    source = directory / "source.sqlite"
    archive = directory / "checkpoint.sqlite"
    destination = directory / "recovered.sqlite"
    with service(source) as live:
        # Pin an early read transaction. Commits made below must be visible via the WAL.
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as reader:
            assert reader.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            reader.execute("BEGIN")
            assert reader.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
            notices = [import_policy(live, "住宿执行标准", 510), import_policy(live, "住宿临时通知", 560)]
            original = request(live, "/api/runs", CONTEXT, expected=(201,))
            check_run(original, notices)
            review_path = "/api/runs/" + original["id"] + "/review"
            request(live, review_path, {}, expected=(201,))
            note = {"decision": "request_documents", "reviewer": "差旅复核岗",
                    "note": "两份限额不同，请补充出差日期适用的正式依据。"}
            request(live, review_path + "/resolve", note, expected=(200,))
            notices.append(import_policy(live, "住宿费用补充函", 540))
            first_form, first = submit_round(live, review_path, 0, notices[-1], "登记补充函，继续核对限额。")
            bill_form = {"reference":"TRIP-RCV", "nights":[{"date":"2026-11-17","city":"北京","cents":65001}]}
            stay = request(live, "/api/stays", bill_form, expected=(201,))
            assert stay["known_excess_cents"] == 1 and stay["pending_nights"] == 0
            edit = {"expected_revision":1,"reviewer":"差旅复核岗","note":"收到同一入住夜的更正水单",
                    "nights":[{"date":"2026-11-17","city":"北京","cents":65000}]}
            revised = request(live, "/api/stays/TRIP-RCV/rechecks", edit, expected=(201,))
            assert revised["revision"] == 2 and revised["known_excess_cents"] == 0
            handover_path = "/api/stays/TRIP-RCV/versions/2/handover"
            sign = {"reviewer": "差旅交接岗"}
            handover = request(live, handover_path, sign, expected=(201,))
            assert handover["paid_cents"] == handover["eligible_cents"] == 65000
            assert handover["excess_cents"] == 0 and handover["nights"][0]["citations"]
            with HTTP.open(live + handover_path + ".csv", timeout=20) as export:
                signed_csv = export.read()
            before = read_state(live, review_path)
            assert before["runs"][original["id"]] == original
            child = before["runs"][first["run_id"]]
            check_run(child, notices)
            assert child["review_parent_id"] == original["id"] and child["citations"] == first["citations"]
            assert before["review"]["supplements"] == [first] and before["review"]["note"] == note["note"]
            assert before["queue"]["total"] == 1 and len(before["runs"]) == 4
            assert reader.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
            assert Path(str(source) + "-wal").stat().st_size > 32
            archive_digest = create_backup(source, archive)

        later = import_policy(live, "快照后原库收到的说明", 580)
        _, source_round = submit_round(live, review_path, 1, later, "原库收件后登记新说明。")
        new_beijing = request(live, "/api/documents", {"title": "备份后新收到的北京住宿函",
                "body": "北京出差住宿每人每晚报销上限为625元。",
                "valid_from": "2026-11-17", "valid_to": "2026-11-17"}, expected=(201,))
        preview_path = handover_path + "/preview"
        changed = request(live, preview_path)
        assert changed["handover"] == handover and changed["pending_nights"] == 1
        assert changed["nights"][0]["current"]["status"] == "conflict" and changed["eligible_cents"] is None
        source_after = read_state(live, review_path)
        assert source_after["review"]["supplements"] == [first, source_round]
        check_run(source_after["runs"][source_round["run_id"]], notices + [later])

        assert not destination.exists()
        restored_digest = restore_backup(archive, destination, archive_digest)
        assert restored_digest == archive_digest
        with service(destination) as restored:
            at_restore = read_state(restored, review_path)
            assert at_restore == before
            assert request(restored, "/api/stays/TRIP-RCV") == revised
            assert request(restored, "/api/stays/TRIP-RCV/versions/1") == stay
            assert request(restored, handover_path) == handover
            as_backed_up = request(restored, preview_path)
            assert as_backed_up["handover"] == handover and as_backed_up["eligible_cents"] == 65000
            assert as_backed_up["changed_nights"] == 0 and as_backed_up["delta_eligible_cents"] == 0
            assert request(restored, preview_path) == as_backed_up
            assert read_state(restored, review_path) == at_restore
            assert request(restored, handover_path, sign, expected=(200,)) == handover
            with HTTP.open(restored + handover_path + ".csv", timeout=20) as export:
                assert export.read() == signed_csv
            assert request(restored, "/api/stays/TRIP-RCV/rechecks", edit, expected=(200,)) == revised
            assert request(restored, "/api/stays", bill_form, expected=(200,)) == stay
            assert read_state(restored, review_path) == at_restore
            request(restored, "/api/runs/" + source_round["run_id"], expected=(404,))
            request(restored, f"/api/documents/{later['document_id']}", expected=(404,))
            request(restored, f"/api/documents/{new_beijing['id']}", expected=(404,))
            replay = request(restored, review_path + "/supplements", first_form, expected=(200,))
            assert replay["supplement"] == first and read_state(restored, review_path) == before

            local = import_policy(restored, "恢复演练收到的补充说明", 590)
            second_form, second = submit_round(restored, review_path, 1, local, "恢复库继续核对新收件。")
            replay = request(restored, review_path + "/supplements", second_form, expected=(200,))
            assert replay["supplement"] == second and second["run_id"] != source_round["run_id"]
            recovered_after = read_state(restored, review_path)
            assert recovered_after["review"]["supplements"] == [first, second]
            assert len(recovered_after["runs"]) == len(before["runs"]) + 1
            assert all(recovered_after["runs"][k] == v for k, v in before["runs"].items())
            new_child = recovered_after["runs"][second["run_id"]]
            assert new_child["review_parent_id"] == original["id"] and new_child["citations"] == second["citations"]
            check_run(new_child, notices + [local])

        # Read the restored file again in a fresh process, then verify the original service.
        with service(destination) as restarted:
            assert read_state(restarted, review_path) == recovered_after
            assert request(restarted, "/api/stays/TRIP-RCV") == revised
            assert request(restarted, handover_path) == handover
            reduced = {**edit, "expected_revision": 2, "note": "酒店退回五元，按新水单更正",
                       "nights": [{**edit["nights"][0], "cents": 64500}]}
            request(restarted, "/api/stays/TRIP-RCV/rechecks", reduced, expected=(201,))
            correction = request(restarted, "/api/stays/TRIP-RCV/versions/3/handover", sign, expected=(201,))
            assert correction["replaces_revision"] == handover["revision"]
            assert correction["eligible_cents"] == 64500 and correction["delta_eligible_cents"] == -500
            assert request(restarted, handover_path) == handover
        assert read_state(live, review_path) == source_after
        request(live, "/api/stays/TRIP-RCV/versions/3", expected=(404,))
        request(live, "/api/runs/" + second["run_id"], expected=(404,))

    return {
        "fixture": "synthetic", "engine": "SQLite " + sqlite3.sqlite_version, "mode": "offline",
        "journal_mode": "wal", "archive_checksum_verified": restored_digest == archive_digest,
        "pinned_reader_runs": 0,
        "snapshot_runs_restored": len(at_restore["runs"]),
        "bill_recovery": {"nightly_citations_restored":len(stay["nights"][0]["citations"]),
                          "excess_before_cents":stay["known_excess_cents"], "excess_after_cents":revised["known_excess_cents"],
                          "bill_versions_restored":2,"replay_unchanged":True,
                          "handover_revision":handover["revision"],"handover_eligible_cents":handover["eligible_cents"],
                          "source_preview_pending_nights":changed["pending_nights"],
                          "restored_preview_eligible_cents":as_backed_up["eligible_cents"],
                          "identical_csv_export":True,"subsequent_adjustment_cents":correction["delta_eligible_cents"]},
        "original_citations_restored": len(at_restore["runs"][original["id"]]["citations"]),
        "supplement_citations_restored": len(at_restore["runs"][first["run_id"]]["citations"]),
        "source_only_documents_absent": 2, "source_only_runs_absent": 1,
        "identical_round_replays": 2, "restored_new_child_runs": len(recovered_after["runs"]) - len(before["runs"]),
        "restored_revision_after_restart": recovered_after["review"]["revision"],
        "restored_state_after_restart": recovered_after["review"]["state"],
        "source_state_unchanged_by_recovered_writes": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Write the synthetic result as UTF-8 JSON.")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="policy-recovery-") as temporary:
        result = exercise(Path(temporary))
    scripts = [Path(__file__), ROOT / "verification/sqlite_backup.py"]
    result["script_sha256"] = {s.name: hashlib.sha256(s.read_bytes()).hexdigest() for s in scripts}
    report = json.dumps(result, ensure_ascii=False, indent=2)
    print(report)
    if args.output:
        args.output.write_text(report + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
