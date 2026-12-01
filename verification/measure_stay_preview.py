"""Check a signed lodging bill against changing policy through real HTTP services."""
import argparse
import hashlib
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

from measure_stay_bills import PROJECT, start
from runtime import HTTP, ROOT, free_port, request, running


BASELINE = "9871db639675272793a12e735a7e00d50d0f2749"
REFERENCE = "LY-260702"
ROLE = "项目负责人"
DAYS = ["2026-06-30", "2026-07-01", "2026-07-02"]
PAID = [48001, 46550, 43000]
DATES = "/api/stays/" + REFERENCE
BILL = {"reference": REFERENCE, "role": ROLE, "nights": [
    {"date": day, "city": "洛阳", "cents": cents} for day, cents in zip(DAYS, PAID)]}
RULE = "洛阳出差住宿每人每晚报销上限为460元，仅适用于项目负责人。"


def document(base, title, text, first=None, last=None):
    return request(base, "/api/documents", {"title": title, "body": text, "valid_from": first, "valid_to": last},
                   expected=(201,))["id"]


def receipt(revision):
    return f"{DATES}/versions/{revision}/handover"


def sign(base, revision):
    return request(base, receipt(revision), {"reviewer": "差旅费用复核岗"}, expected=(201,))


def preview(base, revision=1):
    return request(base, receipt(revision) + "/preview")


def seed(base):
    document(base, "洛阳驻点住宿办法", RULE)
    assert request(base, "/api/stays", BILL, expected=(201,))["pending_nights"] == 0
    return sign(base, 1)


def correct(base):
    changed_bill = {**BILL, "nights": [{**BILL["nights"][0], "cents": 41624}, *BILL["nights"][1:]]}
    request(base, DATES + "/rechecks", {**changed_bill, "expected_revision": 1, "reviewer": "驻点复核岗",
            "note": "首晚取得酒店更正水单。"}, expected=(201,))
    return sign(base, 2)


def same_cap(base):
    return document(base, "七月驻点标准确认函", RULE, DAYS[1], DAYS[2])


def conflict(base):
    return document(base, "现场住宿临时通知", RULE.replace("460", "500"), DAYS[2], DAYS[2])


def csv_bytes(base, revision):
    with HTTP.open(base + receipt(revision) + ".csv", timeout=10) as r:
        return r.read()


def database_rows(db):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {
            table: sorted(repr(row) for row in conn.execute('SELECT * FROM "' + table.replace('"', '""') + '"'))
            for table in tables}


def measure(previous, tmp):
    db = tmp / "preview.sqlite"
    port = free_port()
    with running([sys.executable, "app.py", "--port", str(port)], previous, port, "/api/config",
                 {"POLICY_ATLAS_DB": str(db)}) as base:
        signed = seed(base)
        corrected = correct(base)
        assert signed["eligible_cents"] == 135000 and corrected["eligible_cents"] == 130624
        request(base, "/api/stays", {**BILL, "reference": "UNSIGNED"}, expected=(201,))
        archives = [csv_bytes(base, 1), csv_bytes(base, 2)]
        old_runs = [request(base, "/api/runs/" + n["run_id"]) for n in signed["nights"]]

    with start(db) as base:
        request(base, "/api/stays/UNSIGNED/versions/1/handover/preview", expected=(404,))
        request(base, receipt(99) + "/preview", expected=(404,))
        first = preview(base)
        assert first["handover"] == signed and first["changed_nights"] == 0
        with HTTP.open(base + receipt(1) + "/preview", timeout=10) as r:
            assert "no-store" in r.headers["Cache-Control"]
        document(base, "外勤实习生标准", RULE.replace("460", "300").replace(ROLE, "实习生"))
        document(base, "下次驻点通知", RULE.replace("460", "510"), "2026-07-03")
        document(base, "其他驻地通知", RULE.replace("洛阳", "南阳").replace("460", "320"))
        assert preview(base) == first and first["delta_eligible_cents"] == 0

        original_id = signed["nights"][0]["citations"][0]["document_id"]
        letter = same_cap(base)
        confirmed = preview(base)
        assert [n["change"] for n in confirmed["nights"]] == ["unchanged", "evidence_changed", "evidence_changed"]
        assert all({c["document_id"] for c in n["current"]["citations"]} == {original_id, letter}
                   for n in confirmed["nights"][1:])
        assert [n["current"]["eligible_cents"] for n in confirmed["nights"]] == [46000, 46000, 43000]
        assert confirmed["eligible_cents"] == signed["eligible_cents"] and confirmed["delta_eligible_cents"] == 0
        assert confirmed["next_action"] == "review_changes"
        second = preview(base, 2)
        assert second["handover"] == corrected and second["eligible_cents"] == 130624 and second["delta_eligible_cents"] == 0
        assert [n["paid_cents"] for n in first["nights"]] == PAID and second["nights"][0]["paid_cents"] == 41624

        dispute = conflict(base)
        before = database_rows(db)
        barrier = Barrier(6)
        def concurrent_read(_):
            barrier.wait(timeout=12)
            return preview(base)
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(concurrent_read, range(6)))
        outcome = results[0]
        assert all(r == outcome for r in results) and outcome["handover"] == signed
        assert [n["change"] for n in outcome["nights"]] == ["unchanged", "evidence_changed", "needs_review"]
        assert outcome["changed_nights"] == 2 and outcome["pending_nights"] == 1
        assert outcome["eligible_cents"] is None and outcome["delta_eligible_cents"] is None
        uncertain = outcome["nights"][2]["current"]
        assert uncertain["status"] == "conflict" and outcome["next_action"] == "resolve_evidence"
        assert all(uncertain[k] is None for k in ("cap_cents", "eligible_cents", "excess_cents"))
        assert {c["document_id"] for c in uncertain["citations"]} == {original_id, letter, dispute}
        assert len(uncertain["citations"]) == 3
        assert request(base, receipt(1)) == signed and request(base, receipt(2)) == corrected
        assert [csv_bytes(base, i) for i in (1, 2)] == archives
        assert [request(base, "/api/runs/" + n["run_id"]) for n in signed["nights"]] == old_runs
        assert database_rows(db) == before

        document(base, "会务期间住宿附加条件", RULE.replace("。", "，展会期间需额外审批。"), DAYS[0], DAYS[0])
        with_condition = preview(base)
        pending = with_condition["nights"][0]["current"]
        assert pending["status"] == "insufficient" and pending["reason"]
        assert all(pending[k] is None for k in ("cap_cents", "eligible_cents", "excess_cents"))
        assert with_condition["pending_nights"] == 2
    with start(db) as base:
        assert preview(base) == with_condition
        assert [request(base, receipt(i)) for i in (1, 2)] == [signed, corrected]
        assert [csv_bytes(base, i) for i in (1, 2)] == archives

    sources = ("app.py", "agent.py", "retrieval.py", "audience.py", "lodging_basis.py", "store.py",
               "stays.py", "stay_handovers.py", "stay_preview.py", "stay_rechecks.py")
    return {"fixture": "synthetic CNY lodging bill, real HTTP services, upgraded SQLite",
            "baseline_commit": BASELINE, "dates": DAYS, "actual_paid_cents": PAID,
            "original_eligible_cents": signed["eligible_cents"], "corrected_eligible_cents": corrected["eligible_cents"],
            "excluded_role_date_or_city_updates": 3, "date_limited_matching_nights": 2,
            "evidence_only_delta_cents": confirmed["delta_eligible_cents"], "outcomes_after_conflict": [
                {"date": n["date"], "change": n["change"], "current_status": n["current"]["status"],
                 "current_citation_count": len(n["current"]["citations"]), "eligible_cents": n["current"]["eligible_cents"]}
                for n in outcome["nights"]], "all_nights_eligible_cents_after_conflict": outcome["eligible_cents"],
            "unsigned_and_missing_versions_rejected": 2, "identical_concurrent_previews": len(results),
            "all_application_tables_compared": len(before), "tables_with_data_changes_after_reads": 0,
            "implicit_run_or_bill_or_handover_writes": 0, "conditional_and_conflicting_nights_pending": 2,
            "signed_csvs_byte_identical_after_restart": len(archives), "original_nightly_run_snapshots_checked": len(old_runs),
            "source_sha256": {n: hashlib.sha256((PROJECT / n).read_bytes()).hexdigest() for n in sources},
            "evaluator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-repo", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="signed-preview-") as tmp:
        directory = Path(tmp)
        archive = subprocess.check_output(["git", "-C", str(args.baseline_repo), "archive", "--format=zip", BASELINE, "policy-atlas"])
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            bundle.extractall(directory)
        report = measure(directory / "policy-atlas", directory)
    encoded = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(encoded, encoding="utf-8")
    print(encoded)
