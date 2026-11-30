"""Measure the public policy HTTP API on labelled role and effective-date cases."""
import argparse
import hashlib
import json
import platform
import re
import sqlite3
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

from runtime import ROOT, free_port, request, running

FIXTURE = Path(__file__).with_name("fixtures") / "applicant_scope.json"
AMOUNT = re.compile(r"\d+(?:\.\d+)?\s*元")


def assess(case, run, rules):
    refs = [(row["title"], row["text"], row["valid_from"], row["valid_to"]) for row in run["citations"]]
    wanted = [(rules[key]["title"], rules[key]["body"], rules[key]["valid_from"], rules[key]["valid_to"])
              for key in case["sources"]]
    expected = case["expected"]
    status = run["status"]
    asks_role = run.get("clarification") == "applicant_role"
    if "clarification" not in run and status == "insufficient":
        asks_role = bool(re.search(r"请(?:补充|确认|提供|选择|说明)[^。？；]{0,12}身份", run["answer"]))
    outcome = "ask_role" if status == "insufficient" and asks_role else status
    correct_sources = sorted(refs) == sorted(wanted)
    if expected == "answered":
        amounts = {value for rule in wanted for value in AMOUNT.findall(rule[1])}
        wording_ok = bool(amounts) and amounts == set(AMOUNT.findall(run["answer"]))
    elif expected in ("insufficient", "ask_role"):
        wording_ok = not AMOUNT.search(run["answer"]) and not any(
            phrase in run["answer"] for phrase in ("禁止报销", "不得报销", "不能报销", "不可报销"))
    else:
        wording_ok = True
    return {"id": case["id"], "expected": expected, "outcome": outcome, "answer": run["answer"],
            "source_titles": [row[0] for row in refs], "exact_sources": correct_sources,
            "passed": expected == outcome and correct_sources and wording_ok}


def evaluate(project, legacy, directory):
    fixture = json.loads(FIXTURE.read_text(encoding="utf8"))
    rules = {rule["key"]: rule for rule in fixture["rules"]}
    command = [sys.executable, "app.py", "--port"]
    port = free_port()
    database = {"POLICY_ATLAS_DB": str(directory / "policy.sqlite"), "POLICY_TRUSTED_HOSTS": "127.0.0.1"}
    def start():
        return running(command + [str(port)], project, port, "/api/config", database)
    results, snapshots = [], []
    with start() as base:
        for rule in rules.values():
            request(base, "/api/documents", {k: v for k, v in rule.items() if k != "key"}, expected=(201,))
        for case in fixture["cases"]:
            role = case["applicant_role"]
            payload = {"question": case["question"], "travel_date": case["travel_date"], "mode": "offline"}
            if role:
                if legacy:
                    # The previous API accepted free text only. Give both versions the same facts.
                    payload["question"] = role + "，" + payload["question"]
                else:
                    payload["applicant_role"] = role
            run = request(base, "/api/runs", payload, expected=(201,))
            results.append(assess(case, run, rules))
            snapshots.append(run)
    with start() as base:
        replayed = sum(request(base, "/api/runs/" + run["id"]) == run for run in snapshots)
    if replayed != len(snapshots):
        raise AssertionError("A saved run changed after process restart")
    def counted(subset, condition):
        rows = [r for r in results if subset(r)]
        return {"count": sum(condition(r) for r in rows), "total": len(rows)}
    return {
        "strict_pass": counted(lambda r: True, lambda r: r["passed"]),
        "correct_on_answerable": counted(lambda r: r["expected"] == "answered", lambda r: r["passed"]),
        "confident_on_nonanswerable": counted(lambda r: r["expected"] != "answered", lambda r: r["outcome"] == "answered"),
        "correct_role_questions": counted(lambda r: r["expected"] == "ask_role", lambda r: r["passed"]),
        "exact_citations_when_required": counted(lambda r: r["expected"] in ("answered", "conflict"),
                                                 lambda r: r["exact_sources"]),
        "snapshots_equal_after_restart": replayed, "cases": results,
        "service_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                           for p in sorted(project.glob("*.py")) if p.name not in ("evaluate.py", "measure_quality.py")},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy-policy", type=Path, help="Optional previous policy-atlas source directory")
    parser.add_argument("--output", type=Path, help="Write full case results and source fingerprints")
    args = parser.parse_args()
    report = {"fixture_sha256": hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
              "evaluator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "mode": "offline",
              "environment": {"python": platform.python_version(), "flask": version("flask"),
                              "sqlite": sqlite3.sqlite_version},
              "method": "same labelled facts, role in free text for the previous API and structured when supplied for the current API"}
    projects = [("current", ROOT / "policy-atlas")]
    if args.legacy_policy:
        projects.insert(0, ("previous", args.legacy_policy.resolve(strict=True)))
    for name, project in projects:
        with tempfile.TemporaryDirectory(prefix="policy-scope-") as tmp:
            report[name] = evaluate(project, name == "previous", Path(tmp))
        print(name, report[name]["strict_pass"], flush=True)
    if args.output:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
