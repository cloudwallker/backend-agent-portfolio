"""Measure review routing and idempotent HTTP writes on a disposable MySQL 8.4 database."""

import argparse
import hashlib
import json
import platform
import random
import re
import secrets
import subprocess
import sysconfig
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from acceptance import completed_batch
from mysql_acceptance import private_mysql
from runtime import ROOT, free_port, java_binary, request, running


BATCHES = 10
FANOUT = 8
MIX = (("MATCH", 900), ("AMOUNT", 25), ("MISSING", 25), ("ORPHAN", 25), ("MULTIPLE", 25))


def ledger_fixture(batch_number):
    orders, payments, truth = [], [], {}
    for kind, count in MIX:
        for i in range(count):
            ref = f"B{batch_number:02}-{kind}-{i:03}"
            cents = 10000 + 17 * i
            if kind != "ORPHAN":
                orders.append({"orderRef": ref, "amountCents": cents})
            if kind == "MULTIPLE":
                amounts = [cents // 2, cents - cents // 2]
            elif kind == "AMOUNT":
                amounts = [cents + (37 if i % 2 else -37)]
            elif kind == "MISSING":
                amounts = []
            else:
                amounts = [cents]
            for index, amount in enumerate(amounts):
                payments.append({"bankRef": f"R-{ref}-{index}", "orderRef": ref, "amountCents": amount})
            truth[ref] = (kind, 0 if kind == "ORPHAN" else cents, sum(amounts), len(amounts))
    shuffle = random.Random(batch_number)
    shuffle.shuffle(orders)
    shuffle.shuffle(payments)
    return {"name": f"日结样本 {batch_number}", "orders": orders, "payments": payments}, truth


def race(operation):
    barrier = threading.Barrier(FANOUT)

    def enter(index):
        barrier.wait(timeout=30)
        return operation(index)

    with ThreadPoolExecutor(max_workers=FANOUT) as executor:
        return list(executor.map(enter, range(FANOUT)))


def check_approval_race(base, path, issue, tokens):
    decision_path = f"/api/issues/{issue}/decision"
    payload = {"action":"ESCALATE", "note":"拆分入账，转人工核对"}
    headers = [{"Authorization":"Bearer " + token} for token in tokens.values()]
    results = race(lambda i: request(base, decision_path, payload, headers[i], expected=(204,409)))
    winners = [i for i, body in enumerate(results) if body is None]
    assert len(winners) == 1
    winner = winners[0]
    race(lambda _: request(base, decision_path, payload, headers[winner], expected=(204,)))
    detail = request(base, path)
    persisted = next(entry for entry in detail["entries"] if entry["issueId"] == issue)
    assert persisted["reviewedBy"] == list(tokens)[winner] and persisted["decision"] == "ESCALATE"
    assert sum(event["tool"] == "human_decision" for event in detail["trace"]) == 1
    return {"competing_reviewers": FANOUT, "accepted": 1, "conflicts": FANOUT-1,
            "winner_simultaneous_replays_http_204": FANOUT, "persisted_reviewers": 1, "human_decision_events": 1}


def amount_only_baseline(data, truth):
    # Operate on the raw imported ledgers, independently of application output.
    ordered = Counter()
    paid = Counter()
    for row in data["orders"]:
        ordered[row["orderRef"]] += row["amountCents"]
    for row in data["payments"]:
        paid[row["orderRef"]] += row["amountCents"]
    assert set(ordered) | set(paid) == set(truth)
    outcomes = Counter()
    for ref, (kind, _, _, _) in truth.items():
        flagged = ordered[ref] != paid[ref]
        if kind == "MATCH":
            outcome = "false_positive" if flagged else "true_negative"
        else:
            outcome = "true_positive" if flagged else "false_negative"
        outcomes[outcome] += 1
    return outcomes


def score(rows, truth, totals):
    assert len(rows) == len(truth) and {r["orderRef"] for r in rows} == set(truth)
    for row in rows:
        kind, expected, received, receipts = truth[row["orderRef"]]
        assert (row["kind"],row["expectedCents"],row["receivedCents"],row["receipts"]) == (kind,expected,received,receipts)
        anomalous = kind != "MATCH"
        assert bool(row["issueId"]) == anomalous
        assert row["decision"] == ("OPEN" if anomalous else None)
        totals[kind] += 1



def measure(base, sql, tokens):
    assert request(base, "/api/batches") == []
    totals, baseline = Counter(), Counter()
    for number in range(BATCHES):
        data, truth = ledger_fixture(number)
        baseline.update(amount_only_baseline(data, truth))
        key = {"Idempotency-Key": f"bench-{number:02}"}
        if number == 0:
            responses = race(lambda _: request(base, "/api/batches", data, key))
            batch_ids = {r["id"] for r in responses}
            assert len(batch_ids) == 1
            path = "/api/batches/" + batch_ids.pop()
            requests = race(lambda _: request(base, path+"/runs", {}))
            assert len({r["id"] for r in requests}) == 1
        else:
            path = "/api/batches/" + request(base, "/api/batches", data, key)["id"]
            request(base, path+"/runs", {})
        detail = completed_batch(base, path)
        assert [ev["tool"] for ev in detail["trace"]] == ["import_batch","enqueue","compare_ledgers","choose_route","open_cases"]
        score(detail["entries"], truth, totals)
        if number == 0:
            selected = next(r["issueId"] for r in detail["entries"] if r["kind"] == "MULTIPLE")
            approval = check_approval_race(base,path,selected,tokens)
            rows = [int(n) for n in sql(
                "SELECT (SELECT COUNT(*) FROM batches),(SELECT COUNT(*) FROM runs),"
                "(SELECT COUNT(*) FROM issue_reviewers),(SELECT COUNT(*) FROM audit WHERE tool='human_decision')").split()]
            assert rows == [1,1,1,1]
    counts = {table:int(sql("SELECT COUNT(*) FROM " + table)) for table in
              ("batches","order_lines","payment_lines","runs","entries","issues","issue_reviewers")}
    assert counts == {"batches":10,"order_lines":9750,"payment_lines":10000,"runs":10,"entries":10000,"issues":1000,"issue_reviewers":1}
    assert totals == Counter({kind:n*BATCHES for kind,n in MIX})
    assert baseline == Counter(true_positive=750, false_negative=250, true_negative=9000)
    assert sql("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() AND engine<>'InnoDB'") == "0"
    count = counts["entries"]
    issues = counts["issues"]
    return {"database_rows":counts,"classification_by_kind":dict(sorted(totals.items())),
            "classification":{"groups_checked":count,"correct_kind_and_amounts":count,"false_positive":0,"false_negative":0},
            "review_worklist":{"review_every_group_baseline":count,"opened_cases":issues,
                               "avoided_reviews":count-issues,"reduction_percent":100*(count-issues)/count},
            "amount_only_baseline":{k:baseline[k] for k in ("true_positive","false_negative","false_positive","true_negative")},
            "concurrent_write_probe":{"same_key_imports":FANOUT, "persisted_batches":1,
                                      "same_batch_run_requests":FANOUT,"persisted_runs":1,**approval}}


def main():
    if not __debug__:
        raise RuntimeError("请启用 Python 断言运行本基准。")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-bin", type=Path, required=True)
    parser.add_argument("--jar", type=Path, default=ROOT/"recon-desk"/"target"/"recon-desk-1.0.0.jar")
    parser.add_argument("--output", type=Path, default=ROOT/"verification"/"results"/"recon_metrics.json")
    args = parser.parse_args()
    jar = args.jar.resolve(strict=True)
    java = java_binary()
    java_info = subprocess.run([java,"-version"], capture_output=True, text=True, check=True)
    version = re.search(r'version "([^"]+)"',java_info.stderr + java_info.stdout).group(1)
    with private_mysql(args.mysql_bin) as (temp, db_env, sql):
        mysql_version = sql("SELECT VERSION()")
        if not mysql_version.startswith("8.4."):
            raise ValueError("本次基准要求 MySQL 8.4.x。")
        tokens = {f"审核员{i}": secrets.token_urlsafe(32) for i in range(FANOUT)}
        port = free_port()
        command = [java, "-jar", str(jar), f"--server.port={port}", "--recon.sample=false"]
        with running(command, temp, port, "/api/batches", {**db_env,"RECON_REVIEWERS_JSON":json.dumps(tokens)}) as base:
            results = measure(base, sql, tokens)
    evidence = {"fixture":"ten synthetic batches, 1000 distinct references per batch, known labels",
                "environment":{"engine":"MySQL " + mysql_version + " / InnoDB","java":version,
                               "python":platform.python_version(),"os":platform.system(),"python_platform":sysconfig.get_platform(),
                               "spring_boot":"3.5.11","jar_sha256":hashlib.sha256(jar.read_bytes()).hexdigest()},
                **results}
    args.output.write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(results,ensure_ascii=False))


if __name__ == "__main__":
    main()

