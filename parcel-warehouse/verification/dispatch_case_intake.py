"""Verify that a shift can route saved discrepancies once, even with simultaneous retries."""
import argparse
import json
import tempfile
from pathlib import Path

from manifest_acceptance import DAY, OTHER, PLAN, STREAM, call, race, request, scan, server


def open_shift(base):
    plan = request(base, "/api/manifests", PLAN)[1]
    checks = f"/api/manifests/{plan['id']}/checks"
    stale = request(base, checks, {})[1]
    scans = [scan(p, DAY + "T08:00:00+08:00") for p in "ABCDX"]
    scans.append(scan("E", DAY + "T08:00:00+08:00", OTHER))
    request(base, STREAM, {"offset": 0, "events": scans})
    first = request(base, checks, {})[1]
    assert call(base, f"/api/manifest-checks/{stale['id']}/cases", {})[0] == 409
    intake = f"/api/manifest-checks/{first['id']}/cases"
    requests = race(base, intake, [{}] * 6)
    statuses = sorted(code for code, _ in requests)
    assert statuses == [200]*5 + [201]
    assert len({tuple(data["case_ids"]) for _, data in requests}) == 1
    queue = request(base, intake)[1]
    assert queue["total"] == 3
    items = {r["parcel_id"]: request(base, "/api/dispatch-cases/" + str(r["id"]))[1] for r in queue["cases"]}
    assert {p: (r["issue"], r["team"]) for p, r in items.items()} == {
        "E": ("other_station", "运输调度"), "F": ("missing", "网点运营"), "X": ("unexpected", "网点运营")}
    for p, item in items.items():
        proof = next(row for row in first["rows"] if row["parcel_id"] == p)
        assert item["original_row"] == proof and item["origin"]["id"] == first["id"]
    return checks, first, intake, items, statuses


def late_scan(base, checks):
    request(base, STREAM, {"offset": 6, "events": [scan("F", DAY + "T09:00:00+08:00")]})
    return request(base, checks, {})[1]


def exercise(directory):
    db = directory / "dispatch.sqlite"
    with server(db) as base:
        checks, first, intake, items, statuses = open_shift(base)
        newer = late_scan(base, checks)
        linked = request(base, f"/api/manifest-checks/{newer['id']}/cases", {})[1]["case_ids"]
        assert linked == [items[p]["id"] for p in ("E", "X")]
        assert request(base, intake)[1]["total"] == 3
    with server(db) as base:
        assert request(base, intake, {})[1]["case_ids"] == [items[p]["id"] for p in ("E", "F", "X")]
        for item in items.values():
            assert request(base, "/api/dispatch-cases/" + str(item["id"]))[1] == item
        assert request(base, "/api/manifest-checks/" + str(first["id"]))[1] == first
    return {"fixture": "synthetic; isolated SQLite and HTTP services", "planned": first["counts"]["planned"],
            "discrepancies": {p: r["issue"] for p, r in items.items()}, "work_orders": len(items),
            "simultaneous_intake_http": statuses, "existing_orders_reused_on_next_snapshot": len(linked),
            "stale_unissued_snapshot_http": 409, "matching_case_details_after_restart": len(items)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        report = exercise(Path(tmp))
    data = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(data, encoding="utf8")
    print(data)

