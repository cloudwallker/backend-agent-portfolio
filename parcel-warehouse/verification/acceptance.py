"""Run the same synthetic event set through incremental and full HTTP imports."""
import csv
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener


ROOT = Path(__file__).resolve().parents[1]
HTTP = build_opener(ProxyHandler({}))
FIELDS = ("event_id", "parcel_id", "kind", "occurred_at", "promised_at", "station")
FIRST = date(2026, 8, 1)
TARGET = (FIRST + timedelta(days=8)).isoformat()
BUSINESS_FIELDS = ("shipped", "delivered", "on_time", "late", "in_transit", "on_time_rate")


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def request(base, path, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = Request(base + path, data=data, headers={"Content-Type": "application/json"})
    with HTTP.open(req, timeout=15) as response:
        return response.status, json.load(response)


@contextmanager
def server(db):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ, PARCEL_DB=str(db), PARCEL_SEED="0")
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen([sys.executable, str(ROOT / "app.py"), "--port", str(port)],
                                cwd=ROOT, env=env, stdout=log, stderr=log)
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    log.seek(0)
                    raise RuntimeError(log.read().decode(errors="replace"))
                try:
                    request(base, "/api/dashboard")
                    break
                except (URLError, TimeoutError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("Warehouse service did not become ready")
            yield base
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def fixture():
    initial, backfill = [], []
    for offset in range(30):
        day = FIRST + timedelta(days=offset)
        for item in range(12):
            parcel = f"LAB-{day:%m%d}-{item:02d}"
            # 16:30 UTC belongs to the following business date in UTC+8.
            start = f"{day - timedelta(days=1)}T16:30:00Z"
            deadline = f"{day}T12:00:00+08:00"
            initial.append((parcel + "-S", parcel, "SHIPPED", start, deadline, "始发站"))
            held = day.isoformat() == TARGET and item >= 6
            hour = "12" if held or item % 2 == 0 else "13"
            signed = (parcel + "-D", parcel, "DELIVERED", f"{day}T{hour}:00:00+08:00", "", "签收站")
            (backfill if held else initial).append(signed)
    return initial, backfill


def upload(base, rows, filename):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(FIELDS)
    writer.writerows(rows)
    return request(base, "/api/imports", {"filename": filename, "csv": stream.getvalue()})


def days(base):
    return {row["day"]: row for row in request(base, "/api/dashboard")[1]["days"]}


def measures(rows):
    return {day: {key: row[key] for key in BUSINESS_FIELDS} for day, row in rows.items()}


def run(tmp):
    initial, late = fixture()
    incremental_db = tmp / "incremental.sqlite3"
    with server(incremental_db) as base:
        status, batch = upload(base, initial, "initial.csv")
        check(status == 201 and batch["accepted"] == 714, "initial import count")
        before = days(base)
        check(len(before) == 30 and before[TARGET]["on_time_rate"] == 50, "initial cohorts or denominator")
        _, original_diagnosis = request(base, "/api/investigations", {"day": TARGET})
        check(original_diagnosis["metrics"]["in_transit"] == 6, "original diagnosis")
        status, patch = upload(base, late, "delayed.csv")
        check(status == 201 and patch["accepted"] == 6 and patch["late_events"] == 6, "backfill accounting")
        check(patch["affected_days"] == [TARGET], "backfill partition coverage")
        after = days(base)
        check(sorted(k for k in before if before[k] != after[k]) == [TARGET], "unexpected revision outside cohort")
        check(after[TARGET]["revision"] == before[TARGET]["revision"] + 1, "target revision")
        check(after[TARGET]["on_time_rate"] == 75 and after[TARGET]["in_transit"] == 0, "backfill indicators")
        # A hand-calculated oracle also detects faults shared by both loading paths.
        for offset in range(30):
            day = (FIRST + timedelta(days=offset)).isoformat()
            expected_on_time = 9 if day == TARGET else 6
            values = tuple(after[day][key] for key in BUSINESS_FIELDS)
            check(values == (12, 12, expected_on_time, 12 - expected_on_time, 0, 100 * expected_on_time / 12),
                  f"business-day mismatch on {day}")
        status, replay = upload(base, late, "copy.csv")
        check(status == 200 and replay["replayed"] and replay["id"] == patch["id"], "file replay")
        status, reversed_batch = upload(base, list(reversed(late)), "reordered.csv")
        check(status == 201 and reversed_batch["duplicates"] == 6 and
              reversed_batch["affected_days"] == [] and after == days(base), "event replay")
        _, investigation = request(base, "/api/investigations", {"day": TARGET})
        check(investigation["metrics"]["late"] == 3 and investigation["trace"], "diagnostic run")
        evidence = [event for group in investigation["findings"] for event in group["evidence"]]
        check(bool(evidence), "missing cited scan")
        for event in evidence:
            _, parcel = request(base, "/api/parcels/" + event["parcel_id"])
            check(any(all(raw[k] == v for k, v in event.items()) for raw in parcel["events"]), "broken scan citation")
        investigation_id = investigation["id"]
    with server(incremental_db) as base:
        check(after == days(base), "cohort changed after restart")
        check(request(base, f"/api/investigations/{investigation_id}")[1] == investigation,
              "stored investigation changed after restart")
        old_path = "/api/investigations/" + original_diagnosis["id"]
        check(request(base, old_path)[1] == original_diagnosis, "backfill rewrote historical evidence")
    with server(tmp / "full.sqlite3") as base:
        status, full = upload(base, list(reversed(initial + late)), "all.csv")
        check(status == 201 and full["accepted"] == 720, "full import count")
        check(measures(days(base)) == measures(after), "full and incremental metrics differ")
    return {
        "parcels": 360, "accepted_events": len(initial + late), "business_days_compared": len(after),
        "late_events_in_backfill": patch["late_events"], "partitions_revised_by_backfill": len(patch["affected_days"]),
        "target_day": TARGET, "on_time_rate_before": before[TARGET]["on_time_rate"],
        "on_time_rate_after": after[TARGET]["on_time_rate"], "duplicate_events_in_reordered_file": 6,
        "full_import_matches_incremental": True, "original_and_revised_diagnoses_survive_restart": True,
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="parcel-check-") as folder:
        print(json.dumps(run(Path(folder)), ensure_ascii=False, indent=2))
