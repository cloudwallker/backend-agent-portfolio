"""Exercise immutable station-day dispatch checks against a labelled, independent HTTP fixture."""
import argparse
import hashlib
import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from urllib.error import HTTPError

from acceptance import check, request, server

DAY = "2026-11-07"
STATION = "南城集货站"
OTHER = "松山湖集货站"
PLAN = {"station": STATION, "day": DAY, "filename": "整站交班.csv", "expected_version": 0,
        "csv": "parcel_id\nA\nB\nC\nD\nE\nF\n"}
BASE_COUNTS = {"planned": 6, "local": 4, "other_station": 1, "missing": 1, "unexpected": 1}
STREAM = "/api/streams/dispatch-test/chunks"
ROOT = Path(__file__).resolve().parents[1]


def call(base, path, payload=None):
    try:
        return request(base, path, payload)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


def race(base, path, payloads):
    barrier = Barrier(len(payloads))
    def post(body):
        barrier.wait(timeout=15)
        return call(base, path, body)
    with ThreadPoolExecutor(max_workers=len(payloads)) as pool:
        return list(pool.map(post, payloads))


def scan(parcel, stamp, site=STATION, suffix="1", kind="SHIPPED"):
    return {"event_id": parcel + "-" + suffix, "parcel_id": parcel, "kind": kind, "station": site,
            "occurred_at": stamp, "promised_at": "2026-11-10T12:00:00+08:00" if kind == "SHIPPED" else ""}


def inspect_proof(base, snapshot, manifest):
    evidence = 0
    plan_rows = {r["parcel_id"]:r["row_number"] for r in manifest["lines"]}
    for item in snapshot["rows"]:
        parcel = item["parcel_id"]
        check(item["plan_row"] == plan_rows.get(parcel), "untraceable plan row " + parcel)
        event = item["scan"]
        if event:
            _, shipment = request(base, "/api/parcels/" + parcel)
            _, batch = request(base, "/api/imports/" + str(event["batch_id"]))
            raw = next(r for r in shipment["events"] if r["event_id"] == event["event_id"])
            check(all(raw[k] == v for k, v in event.items() if k != "filename")
                  and event["filename"] == batch["filename"], "scan evidence for " + parcel)
            evidence += 1
    return evidence


def run(folder):
    db = folder / "warehouse.sqlite"
    with server(db) as base:
        plans = race(base, "/api/manifests", [PLAN] * 6)
        plan_ids = {p["id"] for _, p in plans}
        plan_statuses = sorted(code for code, _ in plans)
        check(len(plan_ids) == 1 and plan_statuses == [200]*5 + [201], "concurrent first plan")
        key = plan_ids.pop()
        plan_url = f"/api/manifests/{key}"
        checks = plan_url + "/checks"
        manifest = request(base, plan_url)[1]
        check([r["parcel_id"] for r in manifest["lines"]] == list("ABCDEF")
              and [r["row_number"] for r in manifest["lines"]] == list(range(2, 8)), "source row numbers")
        check(request(base, "/api/dashboard")[1]["days"] == [], "plan created false parcels")
        # Midnight in UTC+8 is the local day boundary. Earlier local-day and other-station unplanned scans stay out.
        first = [scan(p, "2026-11-06T16:00:00Z") for p in "ABCDX"]
        first += [scan("E", DAY+"T09:00:00+08:00", OTHER), scan("F", DAY+"T09:05:00+08:00", suffix="arrive", kind="ARRIVED"),
                  scan("Y", "2026-11-06T15:59:59Z"), scan("Z", "2026-11-08T07:00:00+08:00", OTHER)]
        code, chunk = request(base, STREAM, {"offset":0,"events":first})
        check(code == 201 and chunk["accepted"] == 9 and chunk["next_offset"] == 9, "initial stream")
        dup_body = {"offset":9,"events":[first[0], scan("A",DAY+"T12:00:00+08:00", suffix="2")]}
        code, second = request(base, STREAM, dup_body)
        check(code == 201 and (second["accepted"],second["duplicates"],second["next_offset"]) == (1,1,11),
              "repeated shipment scans")
        check(request(base, STREAM, dup_body)[0] == 200, "offset replay")
        before = request(base, "/api/dashboard")[1]
        checks_race = race(base, checks, [{}]*6)
        check_statuses = sorted(code for code, _ in checks_race)
        check(check_statuses == [200]*5 + [201] and len({r["id"] for _,r in checks_race}) == 1, "concurrent checks")
        old = checks_race[0][1]
        check(old["counts"] == BASE_COUNTS, "manual 4/6 baseline")
        truth = {**dict.fromkeys("ABCD","local"), "E":"other_station","F":"missing","X":"unexpected"}
        check({row["parcel_id"]:row["status"] for row in old["rows"]} == truth, "row classes or scope")
        records = {row["parcel_id"]:row for row in old["rows"]}
        check(records["A"]["scan"]["event_id"] == "A-1" and records["F"]["scan"] is None and
              records["X"]["plan_row"] is None and records["E"]["scan"]["station"] == OTHER, "canonical proof")
        original_proofs = inspect_proof(base, old, manifest)
        check(request(base, "/api/dashboard")[1] == before, "checking plan changed warehouse facts")
        more = {"offset":11,"events":[scan("F",DAY+"T08:00:00+08:00")]}
        code, late = request(base,STREAM,more)
        check(code == 201 and late["next_offset"] == 12 and late["affected_days"] == [DAY], "late shipment")
        check(request(base,f"/api/imports/{late['batch_id']}")[1]["late_events"] == 1, "not a late arrival")
        code, new = request(base, checks, {})
        check(code == 201 and new["counts"] == {**BASE_COUNTS,"local":5,"missing":0}, "manual 5/6 update")
        updated_proofs = inspect_proof(base, new, manifest)
        check(new["id"] != old["id"] and request(base, f"/api/manifest-checks/{old['id']}")[1] == old,
              "historical evidence changed")
        check(request(base, checks, {}) == (200,new), "snapshot replay")
        checkpoint = request(base,"/api/dashboard")[1]
        # One of two independent editors may publish V2. The other receives version conflict.
        proposals = [{**PLAN,"expected_version":1,"csv":PLAN["csv"]+extra+"\n"} for extra in ("G","H")]
        revised = race(base, "/api/manifests", proposals)
        check(sorted(code for code,_ in revised) == [201,409], "lost concurrent manifest correction")
        winner = next(r for code,r in revised if code == 201)
        check(winner["version"] == 2 and call(base,checks,{})[0] == 409, "stale version accepted")
        check(request(base, "/api/manifests",PLAN)[1]["id"] == key, "original submission retry")
        check(call(base,"/api/manifests",{**PLAN,"csv":"parcel_id\nP\nP\n","expected_version":2})[0] == 400,
              "duplicate source lines accepted")
        check(len(request(base, "/api/manifests")[1]["manifests"]) == 2
              and request(base, "/api/dashboard")[1] == checkpoint, "unexpected mutations after correction")
    with server(db) as base:
        history = request(base,checks)[1]["checks"]
        check([r["id"] for r in history] == [new["id"],old["id"]], "snapshot history after restart")
        for item in (old,new):
            check(request(base,f"/api/manifest-checks/{item['id']}")[1] == item,"persisted snapshot")
    files = [Path(__file__).resolve(), ROOT/"manifests.py", ROOT/"dispatch_cases.py", ROOT/"warehouse.py", ROOT/"app.py", ROOT/"schema.sql"]
    return {"scope":"synthetic station/day fixture; real loopback HTTP and SQLite",
            "before_late":old["counts"],"after_late":new["counts"],
            "concurrent_plan_http":plan_statuses,"concurrent_check_http":check_statuses,
            "competing_correction_http":sorted(code for code,_ in revised),
            "plan_lines_verified":len(manifest["lines"]),"scan_proofs_verified_by_snapshot":[original_proofs,updated_proofs],
            "source_stream_offsets":[chunk["next_offset"],second["next_offset"],late["next_offset"]],
            "source_versions_after_correction":winner["version"],"historical_snapshots_replayed_after_restart":len(history),
            "same_id_duplicate_rows":second["duplicates"],"additional_distinct_id_shipment_scans":second["accepted"],
            "sha256":{f.relative_to(ROOT).as_posix():hashlib.sha256(f.read_bytes()).hexdigest() for f in files}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="dispatch-check-") as tmp:
        result = run(Path(tmp))
    output = json.dumps(result,ensure_ascii=False,indent=2)+"\n"
    if args.output:
        args.output.write_text(output, encoding="utf-8")
    print(output,end="")
