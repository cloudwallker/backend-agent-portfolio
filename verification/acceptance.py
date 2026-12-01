"""Exercise the HTTP APIs against isolated databases, then restart each process."""

import argparse
import json
import os
import secrets
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from runtime import ROOT, free_port, java_binary, request, running


def inspect_policy_versions(base):
    question = "青岛酒店住宿每晚限额是多少？"

    def add(text, first, last):
        return request(base, "/api/documents", {"title": "青岛住宿制度", "body": text,
                                                "valid_from": first, "valid_to": last})

    def ask(date=None):
        return request(base, "/api/runs", {"question": question, "travel_date": date})

    old_text = "青岛酒店住宿每晚限额为450元。"
    new_text = "青岛酒店住宿每晚限额为520元。"
    old_id = add(old_text, None, "2028-02-29")["id"]
    new_id = add(new_text, "2028-03-02", None)["id"]
    assert add(new_text, "2028-03-02", None)["id"] == new_id
    prior = ask("2028-02-29")
    current = ask("2028-03-02")
    for run, date, doc_id, text in [(prior, "2028-02-29", old_id, old_text),
                                    (current, "2028-03-02", new_id, new_text)]:
        assert run["status"] == "answered" and run["travel_date"] == date, run
        assert [(c["document_id"], c["text"]) for c in run["citations"]] == [(doc_id, text)], run
    assert prior["citations"][0]["valid_to"] == "2028-02-29"
    assert current["citations"][0]["valid_from"] == "2028-03-02"
    gap, no_date = ask("2028-03-01"), ask()
    for run in (gap, no_date):
        assert run["status"] == "insufficient" and not run["citations"], run
    assert "出差日期" in no_date["answer"]
    later_id = add(old_text, "2028-03-02", "2028-03-02")["id"]
    assert later_id != old_id
    overlap = ask("2028-03-02")
    assert overlap["status"] == "conflict", overlap
    assert {c["document_id"] for c in overlap["citations"]} == {new_id, later_id}
    return current


def policy(temp, legacy_source=None):
    project = ROOT / "policy-atlas"
    port = free_port()
    command = [os.environ.get("POLICY_PYTHON", sys.executable), "app.py", "--port", str(port)]
    env = {"POLICY_ATLAS_DB": str(temp / "atlas.sqlite")}

    def start(source=project):
        return running(command, source, port, "/api/documents", env)

    clause = "苏州酒店住宿每晚限额为480元。"
    question = "在苏州住酒店，每晚住宿限额是多少？"

    def ask(base, query):
        return request(base, "/api/runs", {"question": query, "mode": "offline"})

    if legacy_source:
        with start(legacy_source) as base:
            fixture = {"title": "旧库样例", "body": "厦门酒店住宿每晚限额为335元。"}
            before = request(base, "/api/documents", fixture)
            legacy_run = ask(base, "厦门酒店住宿每晚限额是多少？")
            assert legacy_run["status"] == "answered"
            request(base, "/api/documents", {"title": "淮安行程标准", "body": "淮安住宿每次行程限额为1800元。"})
            basis_question = "淮安住宿每晚限额是多少？"
            prior_basis_run = ask(base, basis_question)
            # Older snapshots may predate structured roles. Compare the complete
            # record as written by the supplied release after opening the new DB.
            waiting_run = ask(base, "昆明酒店住宿每晚限额是多少？")
            assert waiting_run["status"] == "insufficient"
            review_path = "/api/runs/" + waiting_run["id"] + "/review"
            queue = request(base, review_path, {}, expected=(201, 404))
            old_review = None
            if queue and queue.get("review"):
                disposition = {"decision": "request_documents", "reviewer": "差旅复核岗", "note": "请补昆明住宿制度。"}
                old_review = request(base, review_path + "/resolve", disposition)["review"]
                # Supplement-aware releases keep the first request open at revision zero.
                prior_state = "awaiting_documents" if "revision" in old_review else "resolved"
                assert old_review["state"] == prior_state
    with start() as base:
        if legacy_source:
            assert request(base, "/api/documents", fixture)["id"] == before["id"]
            assert request(base, "/api/runs/" + legacy_run["id"]) == legacy_run
            assert request(base, "/api/runs/" + prior_basis_run["id"]) == prior_basis_run
            checked = ask(base, basis_question)
            assert checked["status"] == "insufficient" and not checked["citations"]
            fresh = request(base, "/api/runs", {"question": legacy_run["question"], "travel_date": "2028-02-29"})
            assert fresh["status"] == "answered" and fresh["citations"][0]["document_id"] == before["id"]
            if old_review:
                migrated = request(base, review_path)["review"]
                assert migrated["state"] == "awaiting_documents" and migrated["revision"] == 0
                assert all(migrated[k] == old_review[k] for k in ("opened_at", "resolved_at", "reviewer", "decision", "note"))
                doc = request(base, "/api/documents", {"title": "昆明出差住宿", "body": "昆明酒店住宿每晚限额为385元。"})
                form = {"expected_revision": 0, "document_ids": [doc["id"]], "reviewer": "差旅复核岗", "note": "已收住宿制度。"}
                submitted = request(base, review_path + "/supplements", form, expected=(201,))
                assert submitted["review"]["state"] == "resolved" and submitted["supplement"]["status"] == "answered"
        request(base, "/api/documents", {"title": "华东出差细则（验收）", "body": clause})
        request(base, "/api/documents", {"title": "宁波出差细则（验收）", "body": "宁波酒店住宿每晚限额为390元。"})
        answer = ask(base, question)
        assert answer["status"] == "answered", answer
        assert clause in [c["text"] for c in answer["citations"]], answer
        assert "480" in answer["answer"] and "390" not in answer["answer"], answer
        assert answer["trace"], answer
        missing = ask(base, "员工宠物寄养每天可以报销多少钱？")
        assert missing["status"] == "insufficient", missing
        request(base, "/api/documents", {"title": "苏州出差补充标准（验收）", "body": "苏州酒店住宿每晚限额为510元。"})
        conflict = ask(base, question)
        assert conflict["status"] == "conflict", conflict
        quotes = [c["text"] for c in conflict["citations"]]
        assert clause in quotes and "苏州酒店住宿每晚限额为510元。" in quotes, quotes
        dated = inspect_policy_versions(base)
    with start() as base:
        assert request(base, "/api/runs/" + dated["id"]) == dated
        if legacy_source and old_review:
            assert request(base, "/api/runs/" + waiting_run["id"]) == waiting_run
            replay = request(base, review_path + "/supplements", form, expected=(200,))
            assert replay["supplement"]["run_id"] == submitted["supplement"]["run_id"]
        stored = request(base, "/api/runs/" + str(answer["id"]))
        assert all(stored[key] == answer[key] for key in ("answer", "status", "citations", "trace")), stored
    print("PASS policy-atlas: city-specific retrieval, exact citation, abstention, conflict and replay", flush=True)
    print("PASS date boundaries, gap, overlapping versions, missing date, version identity and dated replay", flush=True)
    if legacy_source:
        print("PASS prior SQLite corpus, document identity and immutable historical snapshot", flush=True)


def completed_batch(base, batch_path):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        detail = request(base, batch_path)
        if detail["run"] and detail["run"]["stage"] == "DONE":
            return detail
        time.sleep(0.15)
    raise AssertionError(f"核账未按时结束: {detail['run']}")


def recon(temp, mysql=None, legacy_jar=None):
    project = ROOT / "recon-desk"
    jars = list((project / "target").glob("*.jar"))
    if len(jars) != 1:
        raise RuntimeError("请先在 recon-desk 执行 mvn package，以生成一个可运行的 JAR。")
    port = free_port()
    reviewers = {f"测试复核员{i+1}": secrets.token_urlsafe(32) for i in range(8)}
    auth_env = {**(mysql or {}), "RECON_REVIEWERS_JSON": json.dumps(reviewers, ensure_ascii=True)}

    def start(worker=True, jar=jars[0]):
        command = [java_binary(), "-jar", str(jar), f"--server.port={port}", "--recon.sample=false",
                   "--recon.worker=" + str(worker).lower()]
        if not mysql:
            command.append(f"--spring.datasource.url=jdbc:h2:file:{(temp / 'ledger').as_posix()};WRITE_DELAY=0")
        return running(command, project, port, "/api/batches", auth_env)

    def headers(name):
        return {"Authorization": "Bearer " + reviewers[name]}

    batch = {
        "name": "独立验收批次",
        "orders": [{"orderRef": "QA-A", "amountCents": 28000}, {"orderRef": "QA-B", "amountCents": 1999}],
        "payments": [{"bankRef": "TX-A", "orderRef": "QA-A", "amountCents": 28000},
                     {"bankRef": "TX-B", "orderRef": "QA-B", "amountCents": 1299}],
    }
    key = {"Idempotency-Key": "acceptance-concurrent-import"}
    if legacy_jar:
        with start(jar=legacy_jar) as base:
            old_id = request(base, "/api/batches", batch, {"Idempotency-Key": "v1-import"})["id"]
            old_path = "/api/batches/" + old_id
            request(base, old_path + "/runs", {})
            issue = next(row for row in completed_batch(base, old_path)["entries"] if row["issueId"])
            named_reviewer = next(iter(reviewers)) if "reviewedBy" in issue else None
            legacy_decision = {"action": "APPROVE", "note": "旧版处理意见"}
            old_decision_path = "/api/issues/" + issue["issueId"] + "/decision"
            auth = headers(named_reviewer) if named_reviewer else {}
            request(base, old_decision_path, legacy_decision, auth, expected=(204,))
            escalated_id = request(base, "/api/batches", batch, {"Idempotency-Key": "v1-escalation"})["id"]
            escalated_batch = "/api/batches/" + escalated_id
            request(base, escalated_batch + "/runs", {})
            old_issue = next(row for row in completed_batch(base, escalated_batch)["entries"] if row["issueId"])
            issue_path = "/api/issues/" + old_issue["issueId"]
            request(base, issue_path + "/decision", {"action": "ESCALATE", "note": "交下班核查差额"}, auth, expected=(204,))
    with start(worker=False) as base:
        if legacy_jar:
            old = next(r for r in request(base, old_path)["entries"] if r["issueId"])
            assert old["reviewIdentity"] == ("TOKEN" if named_reviewer else "UNKNOWN")
            assert old["reviewedBy"] == named_reviewer
            assert old["decision"] == "APPROVE" and old["note"] == legacy_decision["note"]
            assert request(base, "/api/batches", batch, {"Idempotency-Key": "v1-import"})["id"] == old_id
            matches = request(base, old_path + "/cross-day")
            assert matches["candidates"] == [] and matches["confirmed"] == []
            if named_reviewer:
                request(base, old_decision_path, legacy_decision, auth, expected=(204,))
            other = next(name for name in reviewers if name != named_reviewer)
            request(base, old_decision_path, legacy_decision, headers(other), expected=(409,))
            after_replay = next(r for r in request(base, old_path)["entries"] if r["issueId"])
            assert after_replay == old
            investigation = issue_path + "/investigation"
            assert request(base, investigation)["state"] == "WAITING"
            assert request(base, investigation + "/claim", {}, headers(other))["assignee"] == other
            settled = request(base, investigation + "/close", {"evidenceRef": "QA-SHIFT-01", "note": "已核对调整凭证"}, headers(other))
            assert settled["state"] == "CLOSED"
        identity = request(base, "/api/reviewer")
        assert identity["mode"] == "TOKEN" and not identity["canApprove"] and not identity["reviewer"]
        def submit(_):
            return request(base, "/api/batches", batch, key)

        with ThreadPoolExecutor(max_workers=8) as pool:
            receipts = list(pool.map(submit, range(8)))
        ids = {r["id"] for r in receipts}
        assert len(ids) == 1, receipts
        batch_path = "/api/batches/" + str(ids.pop())
        request(base, "/api/batches", {**batch, "name": "另一个批次"}, key, expected=(409,))
        with ThreadPoolExecutor(max_workers=8) as pool:
            queued = list(pool.map(lambda _: request(base, batch_path + "/runs", {}), range(8)))
        assert len({r["id"] for r in queued}) == 1, queued
        assert request(base, batch_path)["run"]["stage"] == "QUEUED"
    # The submitting process is gone. A new process must pick up the committed task.
    with start() as base:
        detail = completed_batch(base, batch_path)
        issues = [row for row in detail["entries"] if row.get("issueId") is not None]
        assert len(detail["entries"]) == 2 and len(issues) == 1, detail
        assert issues[0]["orderRef"] == "QA-B", issues
        assert issues[0]["expectedCents"] - issues[0]["receivedCents"] == 700, issues
        assert detail["trace"], detail
        decision_path = "/api/issues/" + str(issues[0]["issueId"]) + "/decision"
        review_note = {"action": "APPROVE", "note": "本期凭证已核实"}
        request(base, decision_path, review_note, expected=(401,))
        invalid = {"Authorization": "Bearer " + secrets.token_urlsafe(32)}
        request(base, decision_path, review_note, invalid, expected=(401,))
        assert request(base, batch_path)["entries"] == detail["entries"]

        def review(name):
            body = request(base, decision_path, review_note, headers(name), expected=(204, 409))
            return name if body is None else None

        with ThreadPoolExecutor(max_workers=8) as pool:
            accepted = [name for name in pool.map(review, reviewers) if name]
        assert len(accepted) == 1, accepted
        winner = accepted[0]
        request(base, decision_path, review_note, headers(winner), expected=(204,))
        other = next(name for name in reviewers if name != winner)
        request(base, decision_path, review_note, headers(other), expected=(409,))
        reviewed = request(base, batch_path)
        entry = next(row for row in reviewed["entries"] if row["issueId"])
        assert entry["reviewIdentity"] == "TOKEN" and entry["reviewedBy"] == winner, entry
        assert sum(e["tool"] == "human_decision" for e in reviewed["trace"]) == 1, reviewed
    with start() as base:
        restored = request(base, batch_path)
        assert restored["entries"] == reviewed["entries"] and restored["trace"] == reviewed["trace"]
        if legacy_jar:
            assert request(base, investigation) == settled
            archive = request(base, escalated_batch)
            assert next(row for row in archive["entries"] if row["issueId"])["decision"] == "ESCALATE"
    print("PASS recon-desk: eight concurrent imports, enqueues and competing reviews; pending job recovery and replay", flush=True)
    print("PASS anonymous read, credential checks, single authenticated winner, named durable review and idempotent replay", flush=True)
    if legacy_jar:
        print("PASS prior ledger database preserves decisions, available identities and import keys; unscoped batches stay separate", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", choices=["all", "recon", "policy"], default="all", nargs="?")
    parser.add_argument("--legacy-jar", type=Path, help="可选，使用上版对账 JAR 构造真实旧数据库")
    parser.add_argument("--legacy-policy", type=Path, help="可选，使用上版政策项目目录构造真实旧数据库")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="backend-portfolio-") as tmp:
        if args.project in ("all", "policy"):
            policy(Path(tmp), args.legacy_policy.resolve(strict=True) if args.legacy_policy else None)
        if args.project in ("all", "recon"):
            recon(Path(tmp), legacy_jar=args.legacy_jar.resolve(strict=True) if args.legacy_jar else None)
