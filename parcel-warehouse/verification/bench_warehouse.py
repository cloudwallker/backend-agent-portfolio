"""Measure a late-arrival backfill and a fresh rebuild through the loopback HTTP API."""

import argparse
import csv
import hashlib
import io
import json
import os
import platform
import sqlite3
import statistics
import tempfile
from contextlib import closing
from datetime import datetime, timedelta, timezone
from importlib.metadata import version
from itertools import zip_longest
from pathlib import Path
from time import perf_counter_ns

from acceptance import FIELDS, FIRST, ROOT, check, days, request, server


BATCH_SIZE = 3000
METRICS = ("shipped", "delivered", "eligible", "on_time", "late", "in_transit", "on_time_rate")
DEFAULT_OUTPUT = ROOT / "verification" / "results" / "warehouse_metrics.json"


def csv_payload(rows, name):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(FIELDS)
    writer.writerows(rows)
    return {"filename": name, "csv": buffer.getvalue()}


def batches(rows, name):
    return [csv_payload(rows[i:i + BATCH_SIZE], f"{name}-{i // BATCH_SIZE + 1}.csv")
            for i in range(0, len(rows), BATCH_SIZE)]


def workload(day_count):
    complete, initial, held, targets = [], [], [], []
    for index in range(day_count):
        day = FIRST + timedelta(days=index)
        target = index % 30 == 8
        if target:
            targets.append(day.isoformat())
        for item in range(120):
            parcel = f"FIX-{day:%Y%m%d}-{item:03}"
            # 16:30 UTC on the previous calendar date is 00:30 on this shipping day.
            shipment = (parcel + "-S", parcel, "SHIPPED", f"{day - timedelta(days=1)}T16:30:00Z",
                        f"{day}T12:00:00+08:00", f"合成始发站{item % 3 + 1}")
            complete.append(shipment)
            initial.append(shipment)
            if item < 108:
                on_time = item % 3 != 2
                hour = 12 if on_time else 13
                delivery = (parcel + "-D", parcel, "DELIVERED", f"{day}T{hour}:00:00+08:00", "", "签收站")
                complete.append(delivery)
                (held if target and item < 18 and on_time else initial).append(delivery)
    return {
        "day_count": day_count, "targets": targets, "held_count": len(held),
        "initial": batches(initial, "initial"), "full": batches(complete[::-1], "full"),
        "patch": csv_payload(held, "backfill.csv"), "reordered": csv_payload(held[::-1], "reverse.csv"),
    }


def import_fresh(base, payloads, expected):
    # CSV text was prebuilt. HTTP JSON encoding, parsing, transaction commit and reading the receipt are timed.
    start = perf_counter_ns()
    results = [request(base, "/api/imports", payload) for payload in payloads]
    elapsed_ms = (perf_counter_ns() - start) / 1e6
    check(all(status == 201 and not batch["replayed"] and not batch["duplicates"] and not batch["rejected"]
              for status, batch in results), "unexpected fresh import receipt")
    check(sum(batch["accepted"] for _, batch in results) == expected, "wrong total accepted")
    return elapsed_ms, results[-1][1]


def projected(rows):
    return {day: tuple(row[name] for name in METRICS) for day, row in rows.items()}


def oracle(data, before_patch):
    # Every day: 120 shipped, 108 signed, 72 on time. Holding 12 on-time signatures
    # changes only the target days to 96 signed, 60 on time and 24 in transit.
    expected = {}
    for i in range(data["day_count"]):
        day = (FIRST + timedelta(days=i)).isoformat()
        if before_patch and day in data["targets"]:
            expected[day] = (120, 96, 96, 60, 36, 24, 62.50)
        else:
            expected[day] = (120, 108, 108, 72, 36, 12, 66.67)
    return expected


def read_only(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def persistent_counts(path):
    with closing(read_only(path)) as db:
        tables = ("import_batch", "scan_event", "parcel_fact", "partition_change", "quarantine")
        result = {table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in tables}
        result["duplicate_rows"] = db.execute("SELECT COALESCE(SUM(duplicates),0) FROM import_batch").fetchone()[0]
        return result


def replay_effects(base, path, data, original, after):
    old = persistent_counts(path)
    same_status, same = request(base, "/api/imports", {**data["patch"], "filename": "renamed.csv"})
    counts = persistent_counts(path)
    check(same_status == 200 and same["replayed"] and same["id"] == original["id"], "file replay receipt")
    check(counts == old and days(base) == after, "identical CSV changed persisted state")
    status, reordered = request(base, "/api/imports", data["reordered"])
    check(status == 201 and not reordered["replayed"] and reordered["id"] != original["id"]
          and reordered["duplicates"] == data["held_count"] and reordered["accepted"] == 0
          and reordered["rejected"] == 0 and not reordered["affected_days"], "reordered upload receipt")
    final = persistent_counts(path)
    expected = {**old, "import_batch": old["import_batch"] + 1,
                "duplicate_rows": old["duplicate_rows"] + data["held_count"]}
    check(final == expected and days(base) == after, "reordering changed facts or revisions")
    return {
        "renamed_same_bytes": {"http_status": same_status, "original_batch_id_reused": True,
                               "delta": {key: counts[key] - old[key] for key in old}},
        "reversed_rows": {"http_status": status, "original_batch_id_reused": False,
                          "delta": {key: final[key] - counts[key] for key in counts}},
    }


def incremental(path, data):
    with server(path) as base:
        import_fresh(base, data["initial"], data["day_count"] * 228 - data["held_count"])
        before = days(base)
        check(projected(before) == oracle(data, before_patch=True), "initial daily metrics differ from oracle")
        ms, patch = import_fresh(base, [data["patch"]], data["held_count"])
        after = days(base)
        targets = data["targets"]
        check(patch["late_events"] == data["held_count"] and patch["affected_days"] == targets, "late partitions")
        check(sorted(d for d in before if before[d] != after[d]) == targets, "non-target partition changed")
        check(all(after[d]["revision"] == before[d]["revision"] + 1 for d in targets), "partition versions")
        check(projected(after) == oracle(data, before_patch=False), "revised daily metrics differ from oracle")
        return ms, projected(after), replay_effects(base, path, data, patch, after)


def full_build(path, data):
    with server(path) as base:
        ms, _ = import_fresh(base, data["full"], data["day_count"] * 228)
        actual = projected(days(base))
        check(actual == oracle(data, before_patch=False), "full-build daily metrics differ from oracle")
        return ms, actual


def verify_rows(left_path, right_path, day_count):
    # Ignore batch IDs, line numbers and revision history: the two arrival orders differ.
    queries = {
        "events": ("SELECT event_id,parcel_id,kind,occurred_at,promised_at,local_day,station "
                   "FROM scan_event ORDER BY event_id", day_count * 228),
        "facts": ("SELECT parcel_id,day,ship_id,delivery_id,shipped_at,promised_at,delivered_at "
                  "FROM parcel_fact ORDER BY parcel_id", day_count * 120),
    }
    with closing(read_only(left_path)) as left, closing(read_only(right_path)) as right:
        for name, (query, expected) in queries.items():
            count = 0
            for a, b in zip_longest(left.execute(query), right.execute(query)):
                check(a == b, f"{name}: incremental and rebuild rows differ")
                count += 1
            check(count == expected, f"{name}: expected {expected}, got {count}")
        return left.execute("PRAGMA journal_mode").fetchone()[0]


def paired_run(data, full_first):
    with tempfile.TemporaryDirectory(prefix="parcel-benchmark-") as tmp:
        inc_path, full_path = Path(tmp) / "incremental.sqlite", Path(tmp) / "full.sqlite"
        if full_first:
            rebuild_ms, rebuilt = full_build(full_path, data)
        backfill_ms, revised, replay = incremental(inc_path, data)
        if not full_first:
            rebuild_ms, rebuilt = full_build(full_path, data)
        check(revised == rebuilt, "per-day metrics differ between arrival orders")
        mode = verify_rows(inc_path, full_path, data["day_count"])
    return {"order": "full_then_backfill" if full_first else "backfill_then_full",
            "backfill_ms": round(backfill_ms, 3), "full_import_ms": round(rebuild_ms, 3)}, replay, mode


def measure(day_count, rounds):
    data = workload(day_count)
    _, warmup_replay, mode = paired_run(data, full_first=True)
    timings = []
    for number in range(rounds):
        timing, replay, journal = paired_run(data, full_first=bool(number % 2))
        check(replay == warmup_replay and journal == mode, "replay effects or journal mode changed")
        timings.append({"round": number + 1, **timing})
    summary = {}
    for operation in ("backfill_ms", "full_import_ms"):
        values = [row[operation] for row in timings]
        summary[operation] = {"min": min(values), "median": round(statistics.median(values), 3), "max": max(values)}
    return {
        "business_days": day_count, "parcels": day_count * 120, "events": day_count * 228,
        "full_import_batches": len(data["full"]), "preload_batches": len(data["initial"]),
        "held_deliveries": data["held_count"], "partitions_revised": data["targets"],
        "per_day_oracle": dict(zip(METRICS, next(iter(oracle(data, False).values())))),
        "before_patch_each_affected_day": dict(zip(METRICS, oracle(data, True)[data["targets"][0]])),
        "verified_each_round": {"scan_rows_equal": day_count * 228, "parcel_facts_equal": day_count * 120,
                                "days_matching_oracle_and_rebuild": day_count, "metrics_per_day": list(METRICS)},
        "replay_effects_each_round": warmup_replay, "sqlite_journal_mode": mode,
        "rounds": timings, "summary": summary,
    }


def environment():
    cpu = platform.processor() or platform.machine()
    if os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            cpu = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    files = ["warehouse.py", "schema.sql", "app.py", "import_preview.py", "handoffs.py", "followups.py", "operations.py",
           "sample_data.py", "analytics.py", "stream_ingest.py", "investigator.py", "manifests.py", "dispatch_cases.py",
             "verification/acceptance.py", "verification/bench_warehouse.py"]
    return {"os": platform.system(), "os_version": platform.version(), "arch": platform.machine(),
            "cpu": cpu, "logical_cpus": os.cpu_count(), "python": platform.python_version(),
            "flask": version("flask"), "sqlite": sqlite3.sqlite_version,
            "source_sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in files}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5, help="measured pairs per scale, at least three")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    if args.rounds < 3:
        parser.error("--rounds must be at least three")
    report = {
        "started_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "environment": environment(),
        "method": {"batch_max_rows": BATCH_SIZE, "days": [30, 90], "warmup_pairs_per_scale": 1,
                   "measured_pairs_per_scale": args.rounds, "transport": "serial loopback HTTP POST /api/imports",
                   "timed": "JSON encode, loopback HTTP, CSV parsing, SQLite transactions and decoded responses",
                   "excluded": "CSV generation, service/schema startup, incremental preload, verification and replays",
                   "cache": "fresh files for each pair; operating system page cache not flushed"},
        "scales": [measure(n, args.rounds) for n in (30, 90)],
    }
    report["finished_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for scale in report["scales"]:
        print(f"{scale['business_days']} days: {scale['summary']}")


if __name__ == "__main__":
    main()
