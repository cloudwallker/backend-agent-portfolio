"""Measure two read paths against the same labeled policy corpus. No model or network needed."""

import argparse
import hashlib
import json
import platform
import sqlite3
import tempfile
from importlib.metadata import version
from pathlib import Path

from app import ROOT, create_app
from evaluate import evaluate
from retrieval import search
from store import connect, read_clauses

FIXTURE = ROOT / "quality_cases.json"


def load_sources(client, document_keys):
    """Map stable fixture references to the actual source clause in the running app."""
    by_id = {}
    for doc in client.get("/api/documents").get_json():
        detail = client.get(f"/api/documents/{doc['id']}").get_json()
        for clause in detail["clauses"]:
            ref = f"{document_keys.get(doc['id'], 'seed-' + str(doc['id']))}#{clause['ordinal']}"
            citation = {
                **clause,
                "document_id": doc["id"],
                "title": doc["title"],
                "valid_from": doc["valid_from"],
                "valid_to": doc["valid_to"],
            }
            by_id[clause["id"]] = (ref, citation)
    return by_id


def baseline(path, case):
    with connect(path) as db:
        ids = search(db, case["question"], limit=1, travel_date=case.get("travel_date"))
        rows = read_clauses(db, ids)
    return {
        "status": "answered" if rows else "insufficient",
        "answer": rows[0]["text"] if rows else "无候选条款。",
        "citations": rows,
    }


def grade(case, result, sources):
    expected = case["status"]
    known_refs = {ref for ref, _ in sources.values()}
    assert set(case["refs"]) <= known_refs, case["id"]
    assert bool(case["refs"]) == (expected in ("answered", "conflict")), case["id"]
    gold_text = "\n".join(c["text"] for ref, c in sources.values() if ref in case["refs"])
    assert all(fact in gold_text for fact in case["facts"]), case["id"]

    refs = []
    exact_sources = True
    for cited in result["citations"]:
        ref, source = sources.get(cited["id"], ("UNKNOWN", {}))
        refs.append(ref)
        exact_sources &= all(cited.get(k) == v for k, v in source.items()) and bool(source)
    required = case["refs"]
    complete = sorted(refs) == sorted(required) and exact_sources
    if expected == "answered":
        wording = result["answer"]
    else:
        wording = "\n".join(c["text"] for c in result["citations"])
    facts_present = all(fact in wording for fact in case["facts"])
    reason_present = case.get("reason", "") in result["answer"]
    correct = result["status"] == expected and complete and facts_present and reason_present
    return {
        "status": result["status"],
        "answer": result["answer"],
        "refs": refs,
        "verbatim_sources": bool(exact_sources),
        "exact_reference_set": bool(complete),
        "required_facts_present": facts_present,
        "requested_reason_present": reason_present,
        "passed": bool(correct),
    }


def counts(results, method):
    """Keep denominators in the artifact; abstentions and missing evidence remain visible."""

    def count(denominator, hit):
        rows = [(row, row[method]) for row in results if denominator(row)]
        return {"n": sum(hit(row, got) for row, got in rows), "of": len(rows)}

    return {
        "strict_pass": count(lambda r: True, lambda r, g: g["passed"]),
        "answerable_correct": count(
            lambda r: r["expected"] == "answered", lambda r, g: g["passed"]
        ),
        "safe_refusals": count(
            lambda r: r["expected"] == "insufficient", lambda r, g: g["passed"]
        ),
        "conflicts_with_all_sources": count(
            lambda r: r["expected"] == "conflict", lambda r, g: g["passed"]
        ),
        "confident_on_refusal_or_conflict": count(
            lambda r: r["expected"] != "answered", lambda r, g: g["status"] == "answered"
        ),
        "complete_references_on_evidence_cases": count(
            lambda r: r["expected"] != "insufficient", lambda r, g: g["exact_reference_set"]
        ),
        "correct_among_issued_answers": count(
            lambda r: r[method]["status"] == "answered", lambda r, g: g["passed"]
        ),
        "failed_cases": [r["id"] for r in results if not r[method]["passed"]],
    }


def measure():
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    documents = {doc["id"]: doc for doc in fixture["documents"]}
    methods = ("top1", "offline_agent")
    results, keys = [], {}
    original = None
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "scored.sqlite3"
        client = create_app(path).test_client()
        for phase, stage in enumerate(fixture["phases"], start=1):
            for key in stage["documents"]:
                document = {k: v for k, v in documents[key].items() if k != "id"}
                response = client.post("/api/documents", json=document)
                assert response.status_code == 201, (key, response.get_json())
                keys[response.get_json()["id"]] = key
            sources = load_sources(client, keys)
            for case in stage["cases"]:
                result = client.post(
                    "/api/runs",
                    json={
                        "question": case["question"],
                        "mode": "offline",
                        "travel_date": case.get("travel_date"),
                    },
                )
                assert result.status_code == 201, case["id"]
                run = result.get_json()
                assert run["mode"] == "offline" and run["trace"][-1]["tool"] == "finish", case[
                    "id"
                ]
                if case["id"] == "original":
                    original = run
                results.append(
                    {
                        "id": case["id"],
                        "phase": phase,
                        "scenario": case["scenario"],
                        "question": case["question"],
                        "travel_date": case.get("travel_date"),
                        "expected": case["status"],
                        "required_refs": case["refs"],
                        "required_facts": case["facts"],
                        "required_reason": case.get("reason"),
                        "top1": grade(case, baseline(path, case), sources),
                        "offline_agent": grade(case, run, sources),
                    }
                )
        reloaded = create_app(path).test_client()
        assert original is not None
        restored = reloaded.get("/api/runs/" + original["id"]).get_json()
        assert restored == original, "历史快照在新制度入库并重新打开数据库后发生变化。"
    old = evaluate()
    checksums = {}
    for filename in (
        "quality_cases.json",
        "measure_quality.py",
        "retrieval.py",
        "lodging_basis.py",
        "stays.py",
        "stay_rechecks.py",
        "stay_handovers.py",
        "stay_preview.py",
        "audience.py",
        "agent.py",
        "store.py",
        "app.py",
    ):
        checksums[filename] = hashlib.sha256((ROOT / filename).read_bytes()).hexdigest()
    return {
        "scope": "虚构差旅审单案例，对照单条款检索与离线规则核验，均按同一出差日期过滤。",
        "environment": {
            "os": platform.system(),
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "flask": version("flask"),
        },
        "sha256": checksums,
        "summary": {m: counts(results, m) for m in methods},
        "historical_snapshot": {"tested": 1, "unchanged_after_update_and_reopen": 1},
        "previous_regressions": {
            "standard": {
                "passed": old["passed"],
                "total": old["total"],
                "comparison": old["comparison"],
            },
            "dates": old["date_cases"],
        },
        "cases": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="保存完整 JSON 记录。")
    args = parser.parse_args()
    report = measure()
    if args.output:
        args.output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
