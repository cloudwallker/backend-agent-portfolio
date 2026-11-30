"""Verify a shipment update from producer checkpoint through BI, audit and monitoring."""
import csv
import io
import json
import tempfile
from pathlib import Path
from urllib.error import HTTPError

from acceptance import HTTP, check, request, server


DAY = "2026-11-23"
PARCEL = "BI-23-2-1"


def metrics(base):
    with HTTP.open(base + "/metrics", timeout=5) as response:
        lines = response.read().decode().splitlines()
    return {name: int(value) for name, value in
            (line.split() for line in lines if line and not line.startswith("#"))}


def event(kind, timestamp):
    return {"event_id": PARCEL + "-" + kind[0], "parcel_id": PARCEL, "kind": kind,
            "occurred_at": f"{DAY}T{timestamp}:00+08:00", "promised_at": "", "station": "香洲配送站"}


def run(folder):
    db = folder / "warehouse.sqlite"
    events = [event("ARRIVED", "15:00"), event("DELIVERED", "16:00")]
    path = "/api/streams/zhuhai/chunks"
    params = "?start=2026-11-23&end=2026-11-25"
    with server(db) as base:
        check(request(base, "/readyz")[1]["status"] == "ready", "readiness")
        sample = request(base, "/api/samples")[1]["stations_csv"]
        status, batch = request(base, "/api/imports", {"filename": "stations.csv", "csv": sample})
        check(status == 201 and batch["accepted"] == 54, "station fixture")
        before = request(base, "/api/analytics" + params)[1]
        check((before["total"]["shipped"], before["total"]["delivered"], before["total"]["on_time"],
               before["total"]["on_time_rate"], before["total"]["median_hours"], before["total"]["p95_hours"])
              == (30, 24, 15, 62.5, 8.5, 11), "manual BI baseline")
        check({r["station"]: r["on_time_rate"] for r in before["by_station"]}
              == {"东莞南城站": 60, "佛山禅城站": 100, "珠海香洲站": 0}, "station weighting")
        _, initial_report = request(base, "/api/investigations", {"day": DAY})
        initial_metrics = metrics(base)
        try:
            request(base, path, {"offset": 2, "events": events})
        except HTTPError as exc:
            with exc:
                body = json.load(exc)
                check(exc.code == 409 and body["code"] == "offset_gap" and body["expected_offset"] == 0, "gap response")
        else:
            raise AssertionError("gap accepted")
        check(metrics(base) == initial_metrics, "rejected chunk changed counters")
        status, chunk = request(base, path, {"offset": 0, "events": events})
        check(status == 201 and chunk["next_offset"] == 2 and chunk["affected_days"] == [DAY], "committed offset")
    with server(db) as base:
        status, replay = request(base, path, {"offset": 0, "events": events})
        check(status == 200 and replay["replayed"] and replay["batch_id"] == chunk["batch_id"], "replay after restart")
        updated = request(base, "/api/analytics" + params)[1]
        check((updated["total"]["on_time"], updated["total"]["delivered"], updated["total"]["on_time_rate"])
              == (16, 25, 64), "analytics after stream")
        changed = [a["day"] for a, b in zip(before["by_day"], updated["by_day"]) if a != b]
        check(changed == [DAY], "unexpected trend revisions")
        with HTTP.open(base + "/api/analytics.csv" + params, timeout=5) as response:
            rows = list(csv.DictReader(io.StringIO(response.read().decode("utf-8-sig"))))
        check(len(rows) == 7 and rows[0]["dimension"] == "total" and float(rows[0]["on_time_rate"]) == 64, "CSV export")
        check(request(base, "/api/investigations/" + initial_report["id"])[1] == initial_report, "old diagnosis")
        _, new_report = request(base, "/api/investigations", {"day": DAY})
        check(initial_report["metrics"]["in_transit"] == 2 and new_report["metrics"]["in_transit"] == 1, "new diagnosis")
        counts = metrics(base)
        check(counts["parcel_warehouse_accepted_events_total"] == 56 and
              counts["parcel_warehouse_stream_chunks_total"] == 1 and
              counts["parcel_warehouse_import_batches_total"] == 2, "authoritative monitoring counts")
    return {
        "parcels": 30, "stations": 3, "station_on_time_percent_before": [60, 100, 0],
        "weighted_percent_before": 62.5, "weighted_percent_after": 64, "revised_days": changed,
        "accepted_events_after_restart_and_replay": 56, "source_next_offset": replay["next_offset"],
        "csv_data_rows": len(rows), "previous_diagnosis_replayed": True,
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="parcel-pipeline-") as tmp:
        print(json.dumps(run(Path(tmp)), indent=2, ensure_ascii=False))
