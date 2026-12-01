"""Measure correction, new evidence, optimistic concurrency and immutable replays."""
import argparse
import hashlib
import json
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

from measure_stay_bills import BILL, RULES, PROJECT, start
from runtime import request


def measure():
    with tempfile.TemporaryDirectory(prefix="stay-recheck-") as temp:
        db = Path(temp)/"audit.sqlite"
        with start(db) as base:
            for title, body, begin, end in RULES:
                request(base, "/api/documents", {"title":title,"body":body,"valid_from":begin,"valid_to":end})
            original = request(base, "/api/stays", BILL, expected=(201,))
            source = request(base, "/api/documents", {"title":"黄石驻点住宿办法","body":"黄石住宿每晚限额为365元。"})
            path = "/api/stays/TR-017"
            live = path + "/rechecks"
            fix = {**BILL,"expected_revision":1,"nights":[{**BILL["nights"][0],"cents":44500},*BILL["nights"][1:]],
                   "note":"收到更正水单及黄石每晚制度，按原入住日期复核。"}
            group = [{"reviewer":"差旅岗" + str(i), **fix} for i in range(6)]
            barrier = Barrier(len(group))
            def submit(form):
                barrier.wait(timeout=8)
                return request(base, live, form, expected=(201,409))
            with ThreadPoolExecutor(max_workers=6) as pool:
                result = list(pool.map(submit, group))
            accepted = [i for i,r in enumerate(result) if "revision" in r]
            assert len(accepted)==1 and sum("error" in r for r in result)==5
            winner = accepted[0]
            updated = result[winner]
            assert updated["revision"] == 2 and updated["recheck"]["reviewer"] == group[winner]["reviewer"]
            assert updated["pending_nights"] == 0 and updated["known_excess_cents"] == 1600
            differences = updated["recheck"]["changes"]
            assert [d["date"] for d in differences] == ["2026-06-30","2026-07-02"]
            assert differences[0]["before"]["excess_cents"]==1 and differences[0]["after"]["excess_cents"]==0
            assert differences[1]["before"]["cap_cents"] is None
            assert differences[1]["after"]["citations"][0]["document_id"] == source["id"]
            assert differences[1]["after"]["excess_cents"] == 1600
            assert request(base, path+"/versions/1") == original
            assert request(base, path) == updated
            # Removing an erroneous stay and adding a missing night preserves both sides.
            third = {**group[winner], "expected_revision":2, "note":"更正第二晚水单的入住日期。",
                     "nights":[fix["nights"][0], {**fix["nights"][1],"date":"2026-07-03"},fix["nights"][2]]}
            amended = request(base, live, third, expected=(201,))
            days = amended["recheck"]["changes"]
            assert len(days)==2 and days[0]["after"] is None and days[1]["before"] is None
            assert request(base, live, group[winner], expected=(200,)) == updated
            assert request(base, path) == amended
        with start(db) as base:
            assert request(base, path+"/versions/1") == original
            assert request(base, path+"/versions/2") == updated
            assert request(base, live, third, expected=(200,)) == amended
            request(base, live, {**third, "note":"不同依据"}, expected=(409,))
        with start(Path(temp)/"city-spelling.sqlite") as base:
            for prefix, city in (("SHORT","北京"), ("FULL","北京市")):
                entry = request(base, "/api/stays", {"reference":prefix,
                    "nights":[{"city":city, "date":"2026-12-01", "cents":65001}]}, expected=(201,))
                assert entry["nights"][0]["city"] == city and entry["known_excess_cents"] == 1
                assert entry["pending_nights"] == 0 and entry["nights"][0]["cap_cents"] == 65000
        with closing(sqlite3.connect(db)) as conn:
            count = conn.execute("SELECT COUNT(*) FROM stay_checks").fetchone()[0]
            runs = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
            assert (count,runs)==(3,9)
    return {"fixture":"synthetic personal lodging bill in CNY cents", "parallel_reviewers":len(group),
            "conflicting_reviews_rejected":len(group)-len(accepted),
            "original_known_excess_cents":original["known_excess_cents"], "updated_known_excess_cents":updated["known_excess_cents"],
            "pending_nights_before_and_after":[original["pending_nights"],updated["pending_nights"]],
            "changed_nights_in_first_revision":len(differences),"unchanged_nights_in_first_revision":1,
            "date_correction_removed_and_added_nights":len(days),"persisted_versions":count,"persisted_agent_runs":runs,
            "city_spellings_with_same_verified_cap":2,
            "earlier_reply_replayed_after_later_revision":True,"snapshots_preserved_across_restart":count,
            "service_sha256":{n:hashlib.sha256((PROJECT/n).read_bytes()).hexdigest() for n in
                ("stay_rechecks.py","stays.py","app.py","store.py","agent.py","retrieval.py","audience.py","lodging_basis.py")},
            "evaluator_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    encoded = json.dumps(measure(), ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(encoded, encoding="utf8")
    print(encoded)

