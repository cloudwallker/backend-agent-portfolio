"""Reconcile real station-day cases against fresh scans and a corrected full upstream plan."""
import argparse
import json
import sqlite3
import tempfile
from pathlib import Path

from dispatch_case_intake import DAY, PLAN, STREAM, call, late_scan, open_shift, race, request, scan, server
from acceptance import upload


def close_path(issue):
    return f"/api/dispatch-cases/{issue['id']}/resolution"


def review(snapshot, name="晚班复核岗"):
    return {"check_id": snapshot["id"], "reviewer": name, "note": "已核对本站日期、清单版本与该件的扫描来源。"}


def verify_reassigned(directory, name, station, new_time):
    db = directory / (name + ".sqlite")
    with server(db) as base:
        plan = request(base, "/api/manifests", {**PLAN, "csv": "parcel_id\n"})[1]
        checks = f"/api/manifests/{plan['id']}/checks"
        empty = request(base, checks, {})[1]
        upload(base, [("X-original","X","SHIPPED",DAY+"T09:00:00+08:00",
                       DAY+"T18:00:00+08:00",PLAN["station"])], "origin-X.csv")
        original = request(base, checks, {})[1]
        key, = request(base, f"/api/manifest-checks/{original['id']}/cases", {})[1]["case_ids"]
        close = f"/api/dispatch-cases/{key}/resolution"
        assert call(base, close, review(empty))[0] == 409
        # Simulate an incomplete derived fact during a warehouse repair. Absence alone must not release the order.
        with sqlite3.connect(db) as connection:
            assert connection.execute("DELETE FROM parcel_fact WHERE parcel_id='X'").rowcount == 1
        assert request(base, checks, {}) == (200, empty)
        assert call(base, close, review(empty))[0] == 409
        assert request(base, f"/api/dispatch-cases/{key}")[1]["state"] == "open"
        _, batch = upload(base, [("Z-arr","Z","ARRIVED",DAY+"T08:00:00+08:00","","中转"),
                                 ("X-earlier","X","SHIPPED",new_time,DAY+"T18:00:00+08:00",station)], "signed-first-scan.csv")
        # The empty check can be reused by digest. Compare current facts inside the closing transaction.
        assert request(base, checks, {}) == (200, empty)
        code, receipt = request(base, close, review(empty))
        assert code == 201 and receipt["resolution"]["outcome"] == "reassigned_first_shipment"
        before = receipt["original_row"]["scan"]
        after = receipt["resolution"]["review_row"]["scan"]
        assert (before["event_id"], before["filename"], before["row_number"]) == ("X-original","origin-X.csv",2)
        assert (after["parcel_id"], after["event_id"], after["station"], after["local_day"], after["batch_id"],
                after["filename"], after["row_number"]) == ("X", "X-earlier", station, new_time[:10], batch["id"],
                                                           "signed-first-scan.csv", 3)
        events = request(base, "/api/parcels/X")[1]
        assert events["fact"]["ship_id"] == after["event_id"]
        assert all(any(e["event_id"] == s["event_id"] and e["row_number"] == s["row_number"]
                       and e["batch_id"] == s["batch_id"] for e in events["events"]) for s in (before,after))
        upload(base, [("X-earliest","X","SHIPPED","2026-11-05T11:00:00+08:00",DAY+"T18:00:00+08:00","分拨")],
               "still-earlier.csv")
    with server(db) as base:
        assert request(base, close, review(empty)) == (200, receipt)
        assert request(base, f"/api/manifest-checks/{original['id']}")[1] == original
    return {"old_event": before["event_id"], "old_row": before["row_number"], "new_event": after["event_id"],
            "new_row": after["row_number"], "new_station": after["station"], "new_day": after["local_day"],
            "incomplete_fact_http": 409, "unchanged_after_further_backfill_and_restart": True}


def exercise(directory):
    db = directory / "shifts.sqlite"
    with server(db) as base:
        checks, original, intake, cases, _ = open_shift(base)
        old_code = call(base, close_path(cases["F"]), review(original))[0]
        assert old_code == 409
        after_scan = late_scan(base, checks)
        wrong_plan = request(base, "/api/manifests", {**PLAN, "station": "北城集货站"})[1]
        wrong_check = request(base, f"/api/manifests/{wrong_plan['id']}/checks", {})[1]
        assert call(base, close_path(cases["F"]), review(wrong_check))[0] == 409
        assert call(base, close_path(cases["E"]), review(after_scan))[0] == 409
        assert call(base, close_path(cases["X"]), review(after_scan))[0] == 409

        proposals = [review(after_scan, "交班复核" + str(i)) for i in range(6)]
        results = race(base, close_path(cases["F"]), proposals)
        codes = sorted(code for code, _ in results)
        assert codes == [201] + [409]*5
        winner = next(i for i, (code, _) in enumerate(results) if code == 201)
        proofs = {"F": results[winner][1]}
        assert proofs["F"]["resolution"]["review_row"]["scan"]["event_id"] == "F-1"
        identical = race(base, close_path(cases["F"]), [proposals[winner]] * 6)
        assert all(code == 200 and item == proofs["F"] for code, item in identical)

        correction = {**PLAN, "filename": "上游交接更正.csv", "expected_version": 1,
                      "csv": "parcel_id\nA\nB\nC\nD\nF\nX\n"}
        plan = request(base, "/api/manifests", correction)[1]
        corrected_url = f"/api/manifests/{plan['id']}/checks"
        corrected = request(base, corrected_url, {})[1]
        request(base, STREAM, {"offset": 7, "events": [scan("Y", DAY + "T12:00:00+08:00")]})
        assert call(base, close_path(cases["X"]), review(corrected))[0] == 409
        final = request(base, corrected_url, {})[1]
        for parcel in ("E", "X"):
            code, item = request(base, close_path(cases[parcel]), review(final))
            assert code == 201
            proofs[parcel] = item
        assert proofs["X"]["resolution"]["review_row"]["scan"]["event_id"] == "X-1"
        assert proofs["X"]["resolution"]["review_row"]["plan_row"] == 7
        assert proofs["E"]["resolution"]["outcome"] == "removed_from_plan"
        assert proofs["E"]["resolution"]["snapshot"]["version"] == 2
        assert proofs["E"]["resolution"]["review_row"] is None
        assert proofs["E"]["original_row"]["scan"]["station"] != PLAN["station"]
        assert request(base, intake)[1]["total"] == 0
        assert request(base, intake+"?state=closed")[1]["total"] == 3

        # Upstream reinstates the original assignments. A genuinely new occurrence must get a new work order.
        restored_plan = request(base, "/api/manifests", {**PLAN, "expected_version": 2})[1]
        recurrence = request(base, f"/api/manifests/{restored_plan['id']}/checks", {})[1]
        issues = request(base, f"/api/manifest-checks/{recurrence['id']}/cases", {})[1]["case_ids"]
        assert set(issues).isdisjoint(item["id"] for item in cases.values())
        assert len(issues) == 3  # E, X and Y
        assert request(base, intake, {})[1]["case_ids"] == [cases[p]["id"] for p in ("E", "F", "X")]

    with server(db) as base:
        for parcel, expected in proofs.items():
            assert request(base, "/api/dispatch-cases/" + str(expected["id"]))[1] == expected
            form = proposals[winner] if parcel == "F" else review(final)
            assert request(base, close_path(cases[parcel]), form) == (200, expected)
        assert request(base, "/api/manifest-checks/" + str(original["id"]))[1] == original
    return {"fixture": "synthetic; HTTP over isolated SQLite", "starting_discrepancies": 3,
            "after_backfill": after_scan["counts"], "closed_on_late_scan": 1,
            "closed_on_corrected_plan_with_existing_scan": 1, "closed_as_removed_from_corrected_plan": 1,
            "rejected": {"origin_snapshot": old_code, "wrong_station": 409, "unresolved": 2,
                         "superseded_by_new_scans": 409},
            "competing_review_http": codes, "identical_winner_replays": len(identical),
            "identical_closed_records_after_restart": len(proofs), "original_unchanged": True,
            "new_orders_after_recurrence": len(issues), "independent_reassigned_unplanned": {
                "prior_day": verify_reassigned(directory, "prior-day", PLAN["station"], "2026-11-06T23:59:59+08:00"),
                "other_station": verify_reassigned(directory, "other-station", "北城集货站", DAY+"T07:40:00+08:00")}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        result = exercise(Path(tmp))
    data = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(data, encoding="utf8")
    print(data)

