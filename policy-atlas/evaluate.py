"""Replay fixed questions against a fresh demo corpus; no provider / network required."""
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

from app import ROOT, create_app
from retrieval import search
from store import connect, read_clauses


def evaluate_dates(client):
    fixture = json.loads((ROOT/"date_evaluations.json").read_text(encoding="utf-8"))
    versions = {}
    for index, doc in enumerate(fixture["versions"]):
        doc_id = client.post("/api/documents", json=doc).get_json()["id"]
        versions[index] = (doc_id, doc["body"], doc["valid_from"], doc["valid_to"])
    errors = []
    for travel_date, status, indices in fixture["cases"]:
        run = client.post("/api/runs", json={"question":fixture["question"],"travel_date":travel_date}).get_json()
        cited = {(c["document_id"],c["text"],c["valid_from"],c["valid_to"]) for c in run["citations"]}
        expected = {versions[i] for i in indices}
        if run["status"] != status or run["travel_date"] != travel_date or cited != expected:
            errors.append({"travel_date":travel_date,"expected":status,"actual":run["status"]})
    total = len(fixture["cases"])
    return {"total":total,"passed":total-len(errors),"errors":errors}


def evaluate():
    cases = json.loads((ROOT/"evaluations.json").read_text(encoding="utf-8"))
    counts = Counter()
    comparison = {name: {"answerable_hits": 0, "insufficient_false_answers": 0, "conflict_hits": 0, "passed": 0}
                  for name in ("top1", "checked_agent")}
    errors = []
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp)/"eval.db"
        client = create_app(db_path).test_client()
        for question, expected, quotes, *fixture in cases:
            for title, body in (fixture[0] if fixture else []):
                client.post("/api/documents", json={"title":title,"body":body})
            result = client.post("/api/runs", json={"question":question}).get_json()
            with connect(db_path) as db:
                baseline = read_clauses(db, search(db, question, limit=1))
            for name, status, citations in [
                    ("top1", "answered" if baseline else "insufficient", baseline),
                    ("checked_agent", result["status"], result["citations"])]:
                source_text = "\n".join(c["text"] for c in citations)
                correct = (status == expected and all(q in source_text for q in quotes)
                           and (expected != "insufficient" or not citations))
                comparison[name]["answerable_hits"] += int(correct and expected == "answered")
                comparison[name]["insufficient_false_answers"] += int(expected == "insufficient" and status == "answered")
                comparison[name]["conflict_hits"] += int(correct and expected == "conflict")
                comparison[name]["passed"] += int(correct)
            source = "\n".join(c["text"] for c in result["citations"])
            ok = result["status"] == expected and all(quote in source for quote in quotes)
            if expected == "insufficient":
                ok &= not result["citations"]
            for c in result["citations"]:
                doc = client.get(f"/api/documents/{c['document_id']}").get_json()
                ok &= doc["clauses"][c["ordinal"]-1]["text"] == c["text"]
            counts[expected] += int(ok)
            if not ok:
                errors.append({"question":question,"expected":expected,"actual":result["status"],"sources":source})
        date_cases = evaluate_dates(client)
    return {"total":len(cases),"passed":len(cases)-len(errors),"passed_by_label":counts,"comparison":comparison,
            "date_cases":date_cases,"errors":errors}


if __name__ == "__main__":
    report = evaluate()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(int(bool(report["errors"] or report["date_cases"]["errors"])))

