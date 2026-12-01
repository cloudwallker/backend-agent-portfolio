"""Exercise cross-shift retrieval through actual HTTP writes, closures and restarts."""
import argparse
import hashlib
import json
import tempfile
from pathlib import Path
from urllib.parse import urlencode

from acceptance import request, server, upload
from manifest_acceptance import call, race


STATION = "青桥发运站"
OTHER = "南港发运站"
TEAM = "网点运营"
FIRST, SECOND, CUTOFF, FUTURE = ("2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05")


def queue_path(**overrides):
    params = dict(station=STATION, team=TEAM, as_of=CUTOFF, min_days=0)
    params.update(overrides)
    return "/api/dispatch-case-backlog?" + urlencode(params)


def build_plan(base, station, day, parcels, version=0):
    _, plan = request(base, "/api/manifests", {"station": station, "day": day,
                      "expected_version": version, "filename": "班组交接清单.csv", "csv": "parcel_id\n"+"\n".join(parcels)+"\n"})
    _, snap = request(base, f"/api/manifests/{plan['id']}/checks", {})
    request(base, f"/api/manifest-checks/{snap['id']}/cases", {})
    return snap


def fixture(base, oldest_count=27):
    early = [f"QB-{i:03}" for i in range(oldest_count)]
    upload(base, [("QB-ALT","QB-R","SHIPPED",FIRST+"T09:00:00+08:00",FUTURE+"T10:00:00+08:00","西岸集货站")],
           "异站首发.csv")
    # Import the earlier shift after the next day's plan to distinguish business-day ordering from creation order.
    build_plan(base, STATION, SECOND, ["QB-M1","QB-M2"])
    original = build_plan(base, STATION, FIRST, [*early, "QB-R"])
    build_plan(base, STATION, CUTOFF, ["QB-N1","QB-N2"])
    build_plan(base, OTHER, FIRST, ["NG-1"])
    build_plan(base, STATION, FUTURE, ["QB-F"])
    return early, original


def run(path):
    with server(path) as base:
        early, original = fixture(base)
        expected = early + ["QB-M1","QB-M2","QB-N1","QB-N2"]
        scopes = request(base, "/api/dispatch-case-scopes")[1]
        assert STATION in scopes["stations"] and OTHER in scopes["stations"] and TEAM in scopes["teams"]
        first = request(base, queue_path())[1]
        assert first["total"] == 31 and [r["parcel_id"] for r in first["cases"]] == expected[:25]
        cursor = first["next_cursor"]
        second = request(base, queue_path(cursor=cursor))[1]
        assert second["next_cursor"] is None
        assert [r["parcel_id"] for r in second["cases"]] == expected[25:]
        all_rows = first["cases"] + second["cases"]
        assert [r["age_days"] for r in all_rows] == [2]*27 + [1,1,0,0]
        assert request(base, queue_path(min_days=2))[1]["total"] == 27
        assert request(base, queue_path(as_of=SECOND))[1]["total"] == 29
        assert request(base, queue_path(team="运输调度"))[1]["cases"][0]["parcel_id"] == "QB-R"
        assert [r["parcel_id"] for r in request(base, queue_path(station=OTHER))[1]["cases"]] == ["NG-1"]
        for bad in ({"cursor": cursor, "min_days": 2}, {"cursor": cursor, "station": OTHER},
                    {"cursor": "bad"}, {"as_of":"2026-02-30"}, {"min_days":"-1"}, {"team":"未知班组"}):
            assert call(base, queue_path(**bad))[0] == 400

        # Close the last row from page one while the next operator is still looking at that page.
        anchor = first["cases"][-1]
        parcel = anchor["parcel_id"]
        assert original == request(base, f"/api/manifest-checks/{anchor['origin_check']}")[1]
        assert anchor["origin_manifest"] == original["manifest_id"]
        upload(base, [("QB-LATE",parcel,"SHIPPED",FIRST+"T07:30:00+08:00",FUTURE+"T10:00:00+08:00",STATION)],
               "旧班次补传.csv")
        review_path = f"/api/dispatch-cases/{anchor['id']}/checks"
        results = race(base, review_path, [{}]*4)
        assert sorted(code for code, _ in results) == [200,200,200,201]
        assert len({s["id"] for _, s in results}) == 1
        current = results[0][1]
        assert current["day"] == FIRST and current["station"] == STATION and current["manifest_id"] == original["manifest_id"]
        form = {"check_id": current["id"], "reviewer":"下一班值班岗", "note":"已按原站点日核实迟到的发运凭证。"}
        assert request(base, f"/api/dispatch-cases/{anchor['id']}/resolution", form)[0] == 201
        assert request(base, queue_path())[1]["total"] == 30
        after_close = request(base, queue_path(cursor=cursor))[1]
        assert after_close["cases"] == second["cases"] and after_close["total"] == 30
        updated = build_plan(base, STATION, FIRST, [x for x in early if x != parcel] + ["QB-R","QB-NEW"], version=1)
        assert updated["version"] == 2
        stable = request(base, queue_path(cursor=cursor))[1]
        assert stable == after_close
        refreshed = request(base, queue_path())[1]
        page2 = request(base, queue_path(cursor=refreshed["next_cursor"]))[1]
        newer = refreshed["cases"] + page2["cases"]
        recurrence, = [r for r in newer if r["parcel_id"] == parcel]
        assert refreshed["total"] == 32 and len({r["id"] for r in newer}) == 32
        assert recurrence["id"] != anchor["id"] and recurrence["issue"] == "unexpected"
        # A newer manifest may be imported without first saving a new manual check.
        pending = request(base, "/api/manifests", {"station": STATION,"day":FIRST,"expected_version":2,
                      "filename":"最新上游更正.csv","csv":"parcel_id\n"+parcel+"\n"})[1]
        latest = request(base, f"/api/dispatch-cases/{recurrence['id']}/checks", {})[1]
        assert latest["manifest_id"] == pending["id"] and latest["version"] == 3
        assert next(r for r in latest["rows"] if r["parcel_id"] == parcel)["status"] == "local"

    with server(path) as base:
        assert request(base, queue_path())[1] == refreshed
        assert request(base, "/api/manifest-checks/"+str(original["id"]))[1] == original
        assert request(base, f"/api/dispatch-cases/{anchor['id']}/resolution", form)[0] == 200
    return {"scope":"Synthetic open dispatch exceptions; real HTTP and SQLite. Age is original operating day to selected cutoff.",
            "open_cases_at_cutoff":len(all_rows),"page_sizes":[len(first["cases"]),len(second["cases"])],
            "at_least_two_days":27,"other_team_at_same_station":1,"open_after_receipt":30,
            "remaining_second_page_after_anchor_closed":len(after_close["cases"]),"refreshed_after_recurrence_and_new_case":32,
            "competing_fresh_check_http":sorted(code for code, _ in results),
            "latest_plan_version_used":latest["version"],"original_snapshot_exact_after_restart":True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        report = run(Path(directory) / "shifts.db")
    root = Path(__file__).resolve().parents[1]
    sources = [Path(__file__).resolve(), root/"dispatch_cases.py", root/"manifests.py", root/"schema.sql"]
    report["source_sha256"] = {p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}
    output = json.dumps(report,ensure_ascii=False,indent=2) + "\n"
    if args.output:
        args.output.write_text(output, encoding="utf8")
    print(output)

