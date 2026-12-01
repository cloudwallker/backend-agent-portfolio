"""Time a three-partition CSV preview on a 90-day warehouse and verify its forecast over HTTP."""
import argparse
import hashlib
import json
import statistics
import tempfile
from pathlib import Path
from time import perf_counter_ns

from bench_warehouse import days, environment, import_fresh, oracle, persistent_counts, projected, request, server, workload


def measure():
    data = workload(90)
    with tempfile.TemporaryDirectory(prefix="scan-preview-") as scratch:
        database = Path(scratch) / "scans.sqlite"
        with server(database) as base:
            import_fresh(base, data["initial"], 90 * 228 - data["held_count"])
            before = days(base)
            initial = persistent_counts(database)
            assert projected(before) == oracle(data, before_patch=True)
            status, warmup = request(base, "/api/import-previews", data["patch"])
            assert status == 200 and warmup["accepted"] == data["held_count"]
            assert warmup["affected_days"] == data["targets"]

            elapsed = []
            for _ in range(5):
                start = perf_counter_ns()
                status, preview = request(base, "/api/import-previews", data["patch"])
                elapsed.append(round((perf_counter_ns() - start) / 1e6, 3))
                assert status == 200 and preview == warmup
            after_preview = persistent_counts(database)
            assert after_preview == initial and days(base) == before

            confirmation = {**data["patch"], "preview_id": warmup["preview_id"]}
            status, saved = request(base, "/api/imports", confirmation)
            assert status == 201 and saved["accepted"] == warmup["accepted"]
            after = days(base)
            assert projected(after) == oracle(data, before_patch=False)
            actual_days = sorted(day for day in before if before[day] != after[day])
            assert actual_days == saved["affected_days"] == data["targets"]
            partitions = warmup["partitions"]
            assert [item["day"] for item in partitions] == actual_days
            for item in partitions:
                for label, snapshot in (("before", before), ("after", after)):
                    assert all(snapshot[item["day"]][key] == value for key, value in item[label].items())
            persisted = persistent_counts(database)
            status, replay = request(base, "/api/imports", confirmation)
            assert status == 200 and replay["id"] == saved["id"] and replay["replayed"]
            after_retry = persistent_counts(database)
            assert after_retry == persisted and days(base) == after

    return {
        "fixture": "Synthetic dispatch data; HTTP, SQLite and one reader in each timed request",
        "environment": environment(),
        "initial_scans": initial["scan_event"], "final_scans": persisted["scan_event"],
        "parcels": initial["parcel_fact"], "business_days": len(before),
        "proposed_scans": data["held_count"], "preview_partitions": partitions,
        "unchanged_partitions_after_commit": len(before) - len(actual_days),
        "new_batches_during_preview": after_preview["import_batch"] - initial["import_batch"],
        "new_batches_after_retry": after_retry["import_batch"] - persisted["import_batch"],
        "unmeasured_warmups": 1, "preview_http_ms": elapsed, "median_preview_http_ms": statistics.median(elapsed),
        "evaluator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.dumps(measure(), ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf8")
    print(result, end="")
