"""Compare every previewed row and partition with real concurrent HTTP imports on a synthetic warehouse."""

import argparse
import csv
import hashlib
import io
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from acceptance import FIELDS, ROOT, request, server
from manifest_acceptance import call, race

PREVIEW = "/api/import-previews"
IMPORT = "/api/imports"
DAY = "2026-11-07"
PRIOR = "2026-11-06"
STATION = "南城集货站"


def scan(event, parcel, kind, when, promise="", station=STATION):
    return [event, parcel, kind, when + ":00+08:00", promise + ":00+08:00" if promise else "", station]


def file(name, rows):
    text = io.StringIO(newline="")
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(FIELDS)
    writer.writerows(rows)
    return {"filename": name, "csv": text.getvalue()}


def fixture():
    shipment = scan("S-A", "A", "SHIPPED", DAY + "T09:00", DAY + "T18:00")
    initial = file("原扫描.csv", [shipment,
        scan("D-A", "A", "DELIVERED", DAY + "T14:00"),
        scan("S-B", "B", "SHIPPED", DAY + "T09:30", DAY + "T18:00"),
        scan("FENCE", "Z", "ARRIVED", "2026-11-10T09:00")])
    new_ship = scan("S-C", "C", "SHIPPED", PRIOR + "T18:00", DAY + "T09:00")
    late = file("南城两日补录.csv", [
        scan("S-A0", "A", "SHIPPED", PRIOR + "T20:00", DAY + "T12:00"),
        shipment, shipment[:-1] + ["异站冲突"], ["列数错误", "跨\n行"],
        scan("D-B", "B", "DELIVERED", DAY + "T15:00"), new_ship, new_ship,
        scan("BAD", "B", "UNKNOWN", DAY + "T15:00")])
    return initial, late


def state(path):
    with closing(sqlite3.connect(path)) as db:
        return hashlib.sha256("\n".join(db.iterdump()).encode()).hexdigest()


def outcome(base, batch, view):
    assert batch["affected_days"] == view["affected_days"]
    for name in ("accepted", "rejected", "duplicates", "late_events"):
        assert batch[name] == view[name]
    for item in view["partitions"]:
        current = request(base, "/api/partitions/" + item["day"])[1]
        assert all(current["metrics"][k] == v for k, v in item["after"].items())
        if item["before"]["revision"]:
            assert all(current["revisions"][1][k] == v for k, v in item["before"].items())


def run(path):
    initial, late = fixture()
    with server(path) as base:
        assert call(base, IMPORT, initial)[0] == 201
        baseline = state(path)
        replies = race(base, PREVIEW, [late] * 6)
        view = replies[0][1]
        assert all(code == 200 and result == view for code, result in replies)
        assert (view["accepted"], view["duplicates"], view["rejected"], view["late_events"]) == (3, 2, 3, 3)
        assert view["affected_days"] == [PRIOR, DAY]
        assert [(r["row_number"], r["status"]) for r in view["rows"]] == [
            (2, "accepted"), (3, "duplicate"), (4, "rejected"), (5, "rejected"),
            (7, "accepted"), (8, "accepted"), (9, "duplicate"), (10, "rejected")]
        changes = [(p["before"]["shipped"], p["after"]["shipped"], p["before"]["on_time_rate"],
                    p["after"]["on_time_rate"]) for p in view["partitions"]]
        assert changes == [(0, 2, None, 0.0), (2, 1, 100.0, 100.0)]
        assert state(path) == baseline
        signed = {**late, "preview_id": view["preview_id"]}
        for changed in ({"filename": "换名.csv"}, {"csv": "\ufeff" + late["csv"]},
                        {"csv": late["csv"].replace("\n", "\r\n")}, {"csv": "另一份文件"}):
            assert call(base, IMPORT, {**signed, **changed})[0] == 409
        invalid = {**late, "csv": late["csv"] + '"引号未闭合'}
        assert call(base, PREVIEW, invalid)[0] == call(base, IMPORT, invalid)[0] == 400
        repeated = scan("S-A", "A", "SHIPPED", DAY + "T09:00", DAY + "T18:00")
        limit = call(base, PREVIEW, file("满批重复.csv", [repeated] * 5000))[1]
        assert limit["duplicates"] == 5000 and len(limit["rows"]) == 5000 and limit["rows"][-1]["row_number"] == 5001
        assert call(base, PREVIEW, file("超限.csv", [repeated] * 5001))[0] == 400
        assert state(path) == baseline
        arrival = scan("MORE", "B", "ARRIVED", DAY + "T14:00")
        status, _ = call(base, "/api/streams/preview-test/chunks", {"offset": 0, "events": [dict(zip(FIELDS, arrival))]})
        assert status == 201
        streamed = state(path)
        assert call(base, IMPORT, signed)[0] == 409 and state(path) == streamed
        view = call(base, PREVIEW, late)[1]
        assert view["preview_id"] != signed["preview_id"]
        signed["preview_id"] = view["preview_id"]
        # This write advances the batch sequence while leaving projected outcomes intact.
        unrelated = file("其他站日期.csv", [scan("S-Y", "Y", "SHIPPED", "2026-11-10T12:00", "2026-11-10T15:00")])
        assert call(base, IMPORT, unrelated)[0] == 201
        confirmations = race(base, IMPORT, [signed] * 6)
        statuses = sorted(code for code, _ in confirmations)
        assert statuses == [200] * 5 + [201]
        ids = {item["id"] for _, item in confirmations}
        assert len(ids) == 1
        batch = request(base, IMPORT + "/" + str(ids.pop()))[1]
        outcome(base, batch, view)
        assert [(r["row_number"], r["reason"]) for r in batch["quarantine"]] == [
            (r["row_number"], r["reason"]) for r in view["rows"] if r["status"] == "rejected"]
        replay_input = {**late, "filename": "换名重传.csv", "csv": "\ufeff" + late["csv"].replace("\n", "\r\n")}
        prior = state(path)
        replay = call(base, PREVIEW, replay_input)[1]
        assert replay["existing_batch_id"] == batch["id"] and replay["affected_days"] == [] and replay["rows"] == []
        assert all(replay[k] == 0 for k in ("accepted", "duplicates", "rejected", "late_events"))
        assert state(path) == prior
        assert call(base, IMPORT, {**replay_input, "preview_id": replay["preview_id"]})[0] == 200
        same_day = [file(s + ".csv", [scan(s, "B", "ARRIVED", DAY + "T17:00")]) for s in ("ARR-1", "ARR-2")]
        candidates = [{**body, "preview_id": call(base, PREVIEW, body)[1]["preview_id"]} for body in same_day]
        conflicting = sorted(code for code, _ in race(base, IMPORT, candidates))
        assert conflicting == [201, 409]
        external = file("直接入仓.csv", [scan("DIRECT", "Z", "ARRIVED", DAY + "T19:00")])
        original = call(base, PREVIEW, external)[1]
        assert call(base, IMPORT, external)[0] == 201
        assert call(base, IMPORT, {**external, "preview_id": original["preview_id"]})[0] == 409
        isolated = file("待核对到站.csv", [scan("CLOCK", "NO-SHIP", "ARRIVED", "2026-11-12T16:00")])
        stamp = call(base, PREVIEW, isolated)[1]
        assert stamp["late_events"] == 0 and stamp["affected_days"] == []
        future = file("后续扫描.csv", [scan("WATERMARK", "Z", "ARRIVED", "2026-11-13T09:00")])
        assert call(base, IMPORT, future)[0] == 201
        assert call(base, IMPORT, {**isolated, "preview_id": stamp["preview_id"]})[0] == 409
        refreshed = call(base, PREVIEW, isolated)[1]
        assert refreshed["late_events"] == 1 and refreshed["affected_days"] == []
        end_state = state(path)
    with server(path) as base:
        code, receipt = call(base, IMPORT, signed)
        assert code == 200 and receipt["id"] == batch["id"] and receipt["replayed"]
        assert call(base, IMPORT, {**signed, "filename":"收班.csv"})[0] == 409 and state(path) == end_state
    return {"scope": "Synthetic scans, separate service process over HTTP, isolated SQLite; no throughput claim.",
            "simultaneous_previews": len(replies), "production_tables_identical_after_preview": True,
            "mixed_file": {k: view[k] for k in ("accepted", "duplicates", "rejected", "late_events", "affected_days", "partitions")},
            "physical_csv_lines_checked": [r["row_number"] for r in view["rows"]], "changed_input_conflicts": 4,
            "malformed_csv_http": 400, "max_previewed_rows": len(limit["rows"]), "over_limit_http": 400,
            "same_day_stream_revision_conflict_http": 409, "unrelated_import_accepted": True,
            "watermark_only_conflict_http": 409, "late_events_after_watermark_advance": refreshed["late_events"],
            "concurrent_confirmation_http": statuses, "distinct_batches_for_same_confirmation": 1,
            "competing_previews_confirmation_http": conflicting, "whole_file_replay_new_events": replay["accepted"],
            "direct_import_after_preview_conflict_http": 409, "original_receipt_read_after_restart": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        report = run(Path(directory) / "warehouse.sqlite")
    files = ("app.py", "warehouse.py", "import_preview.py", "schema.sql", "static/import-preview.js", "static/index.html",
             "static/workspace.js", "static/workspace.css", "verification/import_preview_acceptance.py", "verification/browser_import_preview.py")
    report["source_sha256"] = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in files}
    output = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if opts.output:
        opts.output.write_text(output, encoding="utf-8")
    print(output)
