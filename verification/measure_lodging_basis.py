"""Compare two actual policy HTTP services on the same labelled lodging questions."""

import argparse
import hashlib
import io
import json
import platform
import re
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from importlib.metadata import version
from pathlib import Path

from runtime import ROOT, free_port, request, running


BASELINE = "944073017a30cde59cae29ebdc088883663d9acd"
FIXTURE = Path(__file__).with_name("fixtures") / "lodging_basis.json"
YUAN = re.compile(r"(\d+(?:\.\d+)?)\s*元")
NIGHT = re.compile(r"每晚|每人每晚|每间夜|一晚|按晚")
TRIP = re.compile(r"每次行程|每趟|单次行程|整趟|全程|整次行程")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def service_files(project):
    return {p.name: digest(p) for p in sorted(project.glob("*.py"))
            if p.name not in ("evaluate.py", "measure_quality.py")}


def import_document(base, rule, sources):
    body = {k: v for k, v in rule.items() if k != "key"}
    receipt = request(base, "/api/documents", body, expected=(201,))
    assert receipt["clause_count"] == 1
    sources[rule["key"]] = (receipt["id"], rule["title"], rule["body"],
                            rule.get("valid_from"), rule.get("valid_to"))
    return receipt["id"]


def assess(case, run, sources):
    refs = [(c["document_id"], c["title"], c["text"], c["valid_from"], c["valid_to"])
            for c in run["citations"]]
    wanted = [sources[k] for k in case["sources"]]
    exact = sorted(wanted) == sorted(refs)
    answer = run["answer"]
    amount_text = YUAN.findall(answer)
    expected = case["outcome"]
    outcome = run["status"]
    if outcome == "insufficient":
        # Both API generations may prove the clarification in visible Chinese wording.
        asks_which = (NIGHT.search(answer) and TRIP.search(answer)
                      and re.search(r"请.{0,12}(确认|指定|说明|选择|补充)|[？?]", answer))
        if run.get("clarification") == "amount_basis" or asks_which:
            outcome = "ask_basis"
    if expected == "answered":
        wording = sorted(set(amount_text)) == sorted(str(n) for n in case["yuan"])
        for marker in (NIGHT, TRIP):
            if marker.search(case["question"]):
                wording = wording and bool(marker.search(answer))
    elif expected == "conflict":
        quoted = {n for source in wanted for n in YUAN.findall(source[2])}
        wording = set(amount_text) <= quoted
    elif expected == "ask_basis":
        wording = not amount_text and bool(NIGHT.search(answer) and TRIP.search(answer))
    else:
        wording = not amount_text
    return {"id": case["id"], "expected": expected, "actual": outcome,
            "answer": answer, "cited_titles": [r[1] for r in refs], "exact_sources": exact,
            "passed": outcome == expected and exact and wording}


def ask(base, case, fixture):
    return request(base, "/api/runs", {
        "question": case["question"], "travel_date": case.get("date", fixture["default_date"]),
        "applicant_role": case.get("role", fixture["default_role"]), "mode": "offline",
    }, expected=(201,))


def supplement(base, fixture, sources, runs):
    workflow = fixture["supplement"]
    parent = ask(base, workflow, fixture)
    runs.append(parent)
    route = "/api/runs/" + parent["id"] + "/review"
    request(base, route, {}, expected=(201,))
    request(base, route + "/resolve", {"decision": "request_documents", "reviewer": "差旅复核岗",
                                        "note": "请提供每晚住宿上限依据。"})
    assessments, replays = [], []
    for revision, entry in enumerate(workflow["rounds"]):
        doc_id = import_document(base, entry["document"], sources)
        form = {"expected_revision": revision, "document_ids": [doc_id], "reviewer": "差旅复核岗",
                "note": "补充依据及原始适用范围已核对。"}
        reply = request(base, route + "/supplements", form, expected=(201, 409))
        current_review = request(base, route)["review"]
        if "supplement" not in reply:
            # An early, incorrect closure on an older release can block a later attachment.
            assessments.append({"round": revision + 1, "state": current_review["state"],
                                "accepted": False, "passed": False})
            continue
        saved = reply["supplement"]
        child = request(base, "/api/runs/" + saved["run_id"])
        runs.append(child)
        replays.append((route + "/supplements", form, saved))
        case = {**entry, "id": "supplement-" + str(revision + 1), "question": workflow["question"]}
        checked = assess(case, child, sources)
        state = current_review["state"]
        checked.update({"round": revision + 1, "accepted": True, "state": state})
        checked["passed"] = (checked["passed"] and child["review_parent_id"] == parent["id"]
                             and state == entry["state"] and current_review["revision"] == revision + 1)
        assessments.append(checked)
    return {"initial_status": parent["status"], "rounds": assessments,
            "original_unchanged_after_documents": request(base, "/api/runs/" + parent["id"]) == parent}, replays


def exercise(project, directory, fixture):
    sources, cases, snapshots = {}, [], []
    port = free_port()
    command = [sys.executable, "app.py", "--port", str(port)]
    env = {"POLICY_ATLAS_DB": str(directory / "travel.sqlite"), "PYTHONDONTWRITEBYTECODE": "1",
           "POLICY_TRUSTED_HOSTS": "127.0.0.1"}
    before = service_files(project)
    with running(command, project, port, "/api/config", env) as base:
        for rule in fixture["documents"]:
            import_document(base, rule, sources)
        for case in fixture["cases"]:
            run = ask(base, case, fixture)
            cases.append(assess(case, run, sources))
            snapshots.append(run)
        workflow, replays = supplement(base, fixture, sources, snapshots)
    with running(command, project, port, "/api/config", env) as base:
        restored = sum(request(base, "/api/runs/" + r["id"]) == r for r in snapshots)
        replayed = sum(request(base, path, form, expected=(200,))["supplement"] == saved
                       for path, form, saved in replays)
    if before != service_files(project):
        raise RuntimeError("Service source changed while the comparison was running")
    if restored != len(snapshots) or replayed != len(replays):
        raise AssertionError(f"Restored snapshots {restored}/{len(snapshots)}, "
                             f"identical supplement replays {replayed}/{len(replays)}")
    unsupported = [c for c in cases if c["expected"] in ("ask_basis", "insufficient")]
    return {"strict_pass": sum(c["passed"] for c in cases), "labelled_questions": len(cases),
            "answered_without_support": sum(c["actual"] == "answered" for c in unsupported),
            "questions_without_supported_amount": len(unsupported), "cases": cases, "supplement": workflow,
            "identical_snapshots_after_restart": restored, "identical_round_replays_after_restart": replayed,
            "service_sha256": before}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Write the complete measured JSON report.")
    parser.add_argument("--baseline-repo", type=Path, default=ROOT,
                        help="Git checkout containing the fixed previous release.")
    args = parser.parse_args()
    fixture = json.loads(FIXTURE.read_bytes())
    if len({case["id"] for case in fixture["cases"]}) != len(fixture["cases"]):
        raise ValueError("Duplicate case ID")
    archive = subprocess.run(
        ["git", "-C", str(args.baseline_repo), "archive", "--format=zip", BASELINE, "policy-atlas"],
        check=True, stdout=subprocess.PIPE,
    )
    report = {"mode": "offline", "fixture": "synthetic", "baseline_commit": BASELINE,
              "environment": {"python": platform.python_version(), "flask": version("flask"),
                              "sqlite": sqlite3.sqlite_version, "os": platform.system()},
              "fixture_sha256": digest(FIXTURE), "evaluator_sha256": digest(Path(__file__))}
    with tempfile.TemporaryDirectory(prefix="lodging-basis-") as work:
        work = Path(work)
        with zipfile.ZipFile(io.BytesIO(archive.stdout)) as export:
            export.extractall(work)
        for label, project in (("previous", work / "policy-atlas"), ("current", ROOT / "policy-atlas")):
            directory = work / label
            directory.mkdir()
            result = exercise(project, directory, fixture)
            report[label] = result
            print(label, result["strict_pass"], "/", result["labelled_questions"], flush=True)
    if args.output:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    current = report["current"]
    failed = [c["id"] for c in current["cases"] if not c["passed"]]
    workflow = current["supplement"]
    if (failed or workflow["initial_status"] != "insufficient" or not workflow["original_unchanged_after_documents"]
            or not all(r["passed"] for r in workflow["rounds"])):
        raise AssertionError(f"Current lodging acceptance failed: questions={failed}, supplement={workflow}")


if __name__ == "__main__":
    main()
