"""Measure date-scoped review and snapshot stability in a multi-year synthetic archive."""
import argparse
import calendar
import hashlib
import json
import platform
import re
import sqlite3
import sys
import tempfile
from datetime import date
from pathlib import Path
from importlib.metadata import version

from runtime import ROOT, free_port, request, running


CITIES = ("青岛", "苏州", "厦门", "宁波")
REFERENCE_DAYS = (date(2024, 1, 15), date(2025, 5, 15), date(2026, 11, 15))
SPECIAL_MONTH = (2026, 11)


def query(base, city, day=None):
    return request(base, "/api/runs", {
        "question": f"{city}酒店住宿每晚限额是多少？",
        "mode": "offline",
        "travel_date": day.isoformat() if day else None,
    })


def publish(base, city, year, month, amount, supplement=False):
    first = date(year, month, 1).isoformat()
    last = date(year, month, calendar.monthrange(year, month)[1]).isoformat()
    clause = f"{city}酒店住宿每晚限额为{amount}元。"
    response = request(base, "/api/documents", {
        "title": f"{city} {first[:7]} " + ("补充通知" if supplement else "执行标准"),
        "body": clause, "valid_from": first, "valid_to": last,
    })
    if not response["created"]:
        raise AssertionError("Expected a fresh version")
    return (response["id"], clause, first, last)


def citations(run):
    return sorted((row["document_id"], row["text"], row["valid_from"], row["valid_to"])
                  for row in run["citations"])


def read_count(run):
    reads = [step["observation"] for step in run["trace"] if step["tool"] == "read_sources"]
    if len(reads) != 1:
        raise AssertionError("Expected one source read in offline mode")
    return len(re.findall(r"#\d+", reads[0]))


def run_archive(temp):
    project = ROOT / "policy-atlas"
    port = free_port()
    command = [sys.executable, "app.py", "--port", str(port)]
    db = {"POLICY_ATLAS_DB": str(temp / "archive.sqlite")}
    gold = {}
    with running(command, project, port, "/api/config", db) as base:
        seed_clauses = sum(doc["clause_count"] for doc in request(base, "/api/documents"))
        for year in range(2024, 2027):
            for month in range(1, 13):
                for index, city in enumerate(CITIES):
                    key = (city, year, month)
                    if (year, month) == SPECIAL_MONTH and city == "宁波":
                        gold[key] = []  # Deliberate one-month policy gap.
                        continue
                    amount = 400 + index * 50 + 12 * (year - 2024) + month
                    gold[key] = [publish(base, city, year, month, amount)]
        day = REFERENCE_DAYS[-1]
        before = query(base, "青岛", day)
        key = ("青岛", day.year, day.month)
        if before["status"] != "answered" or citations(before) != gold[key]:
            raise AssertionError("Unexpected pre-supplement answer")
        gold[key].append(publish(base, "青岛", day.year, day.month, 700, supplement=True))

        cases = []
        for day in REFERENCE_DAYS:
            for city in CITIES:
                expected = sorted(gold[city, day.year, day.month])
                expected_status = {0: "insufficient", 1: "answered", 2: "conflict"}[len(expected)]
                run = query(base, city, day)
                correct = run["status"] == expected_status and citations(run) == expected
                if expected_status == "answered":
                    correct = correct and expected[0][1] in run["answer"]
                if not correct:
                    raise AssertionError(f"{city} {day} expected {expected_status} with {len(expected)} sources")
                cases.append({"city": city, "travel_date": day.isoformat(), "status": run["status"],
                              "expected_quotes": [source[1] for source in expected], "clauses_read": read_count(run)})
        undated = []
        for city in CITIES:
            run = query(base, city)
            if run["status"] != "insufficient" or run["citations"] or "上限" not in run["answer"]:
                raise AssertionError("Expected broad search to abstain on candidate overflow")
            undated.append({"city": city, "status": run["status"], "clauses_read": read_count(run)})
    with running(command, project, port, "/api/config", db) as base:
        saved = request(base, "/api/runs/" + before["id"])
        if saved != before:
            raise AssertionError("Archived answer changed after supplement and process restart")
    return {
        "mode": "offline", "source": "synthetic monthly accommodation policies",
        "environment": {"os": platform.system(), "python": platform.python_version(),
                        "sqlite": sqlite3.sqlite_version, "flask": version("flask")},
        "source_sha256": {file.name: hashlib.sha256(file.read_bytes()).hexdigest()
                          for file in [Path(__file__), *(project / name for name in ("agent.py", "audience.py", "lodging_basis.py", "retrieval.py", "reviews.py", "stays.py", "stay_rechecks.py", "stay_handovers.py", "stay_preview.py", "store.py", "app.py"))]},
        "months": 36, "cities": list(CITIES), "imported_single_clause_documents": sum(map(len, gold.values())),
        "default_seed_clauses": seed_clauses, "dated_cases": cases, "undated_cases": undated,
        "dated_correct": len(cases), "old_snapshot_exact_after_restart": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="policy-archive-") as tmp:
        report = run_archive(Path(tmp))
    result = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(result, encoding="utf-8")
    print(result)
