"""Black-box reconciliation of synthetic dated settlement batches on an isolated MySQL 8.4."""

import argparse
import hashlib
import json
import platform
import secrets
import shutil
import subprocess
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request

from acceptance import completed_batch
from mysql_acceptance import private_mysql
from runtime import HTTP, ROOT, free_port, java_binary, request, running


ORDER_DAY, NEXT_DAY, THIRD_DAY = "2026-11-30", "2026-12-01", "2026-12-02"
MERCHANT, CHANNEL = "merchant-A", "card"
FANOUT = 8
NOTE = "双方单号、金额和收款凭证一致"


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def batch(name, merchant=MERCHANT, channel=CHANNEL, day=ORDER_DAY):
    result = {"name": name, "orders": [], "payments": []}
    if day is not None:
        result.update(merchant=merchant, channel=channel, businessDate=day)
    return result


def order(data, ref, cents):
    data["orders"].append({"orderRef": ref, "amountCents": cents})


def payment(data, ref, voucher, cents):
    data["payments"].append({"orderRef": ref, "bankRef": voucher, "amountCents": cents})


def fixture():
    # Truth is labeled here before any service call. No service output is used to set eligibility.
    data = {
        "O":batch("月末应收"), "P":batch("次日结算", day=NEXT_DAY),
        "T":batch("次次日结算", day=THIRD_DAY), "F":batch("其他商户", merchant="merchant-a", day=NEXT_DAY),
        "C":batch("其他渠道", channel="Card", day=NEXT_DAY), "S":batch("同日另批"),
        "E":batch("较早结算", day="2026-11-29"), "L":batch("无日期的历史批次", day=None),
    }
    positives = {}
    excluded = {}
    for i in range(20):
        ref, cents, voucher = f"GOOD-{i:02}", 10001 + 29*i, f"V-GOOD-{i:02}"
        order(data["O"], ref, cents)
        payment(data["P"], ref, voucher, cents)
        positives[ref] = (voucher, cents)
        if i < 5:
            # Same ref AND same voucher text are allowed in another merchant namespace.
            payment(data["F"], ref, voucher, cents)
    for i in range(5):
        cents = 6000 + 2*i
        for code, target, reason in (
            ("MERCHANT","F","other_merchant"), ("CHANNEL","C","other_channel"),
            ("SAME","S","same_day"), ("EARLY","E","earlier_payment"), ("LEGACY","L","unscoped_batch"),
            ("MONEY","P","one_cent_mismatch"), ("AMB","P","two_equal_payments"),
            ("SPLIT","P","split_across_days"), ("BANK","P","duplicate_voucher_in_scope"),
        ):
            ref, voucher = f"{code}-{i}", f"V-{code}-{i}"
            order(data["O"], ref, cents)
            first = cents + 1 if code == "MONEY" else cents
            if code == "SPLIT":
                first = 2000 + i
            payment(data[target], ref, voucher, first)
            if code == "AMB":
                payment(data["T"], ref, voucher+"B", cents)
            if code == "SPLIT":
                payment(data["T"], ref, voucher+"B", cents-first)
            if code == "BANK":
                payment(data["T"], "UNRELATED-"+str(i), voucher, cents)
            excluded[ref] = (target, reason)
    order(data["O"], "APPROVED", 7501)
    payment(data["P"], "APPROVED", "V-APPR", 7501)
    excluded["APPROVED"] = ("P", "already_reviewed")
    return data, positives, excluded


def submit_batch(base, data, key):
    uploaded = request(base, "/api/batches", data, {"Idempotency-Key": "cross-day-"+key})
    batch_id = uploaded["id"]
    path = "/api/batches/" + batch_id
    request(base, path+"/runs", {})
    return batch_id, completed_batch(base, path)


def entry(detail, ref):
    rows = [r for r in detail["entries"] if r["orderRef"] == ref]
    check(len(rows) == 1, "expected one daily result for "+ref)
    return rows[0]


def confirm(base, pair, token=None, note=NOTE):
    body = {"orderIssueId":pair[0], "paymentIssueId":pair[1], "note":note}
    headers = {"Content-Type":"application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = Request(base+"/api/cross-day/confirm", data=json.dumps(body).encode(), headers=headers)
    try:
        with HTTP.open(req,timeout=20) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


def exact(base, pair, status, token=None, note=NOTE):
    actual, body = confirm(base, pair, token, note)
    check(actual == status, f"expected confirmation HTTP {status}, got {actual}")
    return body


def cross_view(base, batch_id):
    return request(base, f"/api/batches/{batch_id}/cross-day")


def daily(base, batch_id):
    return request(base, f"/api/batches/{batch_id}")


def candidate_key(row):
    keys = ("orderIssueId","paymentIssueId","orderBatchId","paymentBatchId","orderRef","bankRef",
            "amountCents","merchant","channel","orderDate","paymentDate")
    return tuple(row[key] for key in keys)


def check_views(base, ids, expected_candidates, links):
    for batch_id in ids.values():
        view = cross_view(base, batch_id)
        expected = [key for key in expected_candidates if batch_id in key[2:4]]
        check(Counter(map(candidate_key,view["candidates"])) == Counter(expected), "candidate set differs from gold")
        expected_links = {r["id"]:r for r in links if batch_id in (r["orderBatchId"],r["paymentBatchId"])}
        actual_links = {r["id"]:r for r in view["confirmed"]}
        check(actual_links == expected_links and len(view["confirmed"]) == len(expected_links), "confirmed links differ")


def compare_daily(base, ids, before, confirmed_count):
    traces = 0
    for role, batch_id in ids.items():
        prior, current = before[role], daily(base, batch_id)
        for field in ("batch","run","entries"):
            check(prior[field] == current[field], f"original {field} changed for {role}")
        prefix = len(prior["trace"])
        check(current["trace"][:prefix] == prior["trace"], "original audit changed")
        additions = current["trace"][prefix:]
        expected = confirmed_count if role in ("O","P") else 0
        check(len(additions) == expected and all(r["tool"] == "cross_day_confirm" for r in additions),
              f"unexpected appended audit for {role}")
        traces += len(additions)
    return traces


def check_original_ledgers(sql, ids, inputs):
    orders = [(ids[k],r["orderRef"],str(r["amountCents"])) for k,b in inputs.items() for r in b["orders"]]
    payments = [(ids[k],r["bankRef"],r["orderRef"],str(r["amountCents"]))
                for k,b in inputs.items() for r in b["payments"]]
    for query, expected in (("SELECT batch_id,order_ref,cents FROM order_lines",orders),
                            ("SELECT batch_id,bank_ref,order_ref,cents FROM payment_lines",payments)):
        actual = [tuple(line.split("\t")) for line in sql(query).splitlines()]
        check(sorted(actual)==sorted(expected), "persisted source ledger differs from submitted lines")
    return {"order_lines":len(orders),"payment_lines":len(payments)}


def run_scenario(base, tokens):
    data, positives, exclusions = fixture()
    ids, before = {}, {}
    for role, contents in data.items():
        ids[role], before[role] = submit_batch(base, contents, role)
    approved_id = entry(before["O"],"APPROVED")["issueId"]
    request(base, "/api/issues/"+approved_id+"/decision", {"action":"APPROVE","note":"原日结已复核"},
            {"Authorization":"Bearer "+tokens[0]},expected=(204,))
    before["O"] = daily(base,ids["O"])
    expected = []
    for ref,(voucher,cents) in positives.items():
        a, b = entry(before["O"],ref),entry(before["P"],ref)
        check((a["kind"],a["decision"],b["kind"],b["decision"]) == ("MISSING","OPEN","ORPHAN","OPEN"),
              "invalid starting daily issues")
        expected.append((a["issueId"],b["issueId"],ids["O"],ids["P"],ref,voucher,cents,
                         MERCHANT,CHANNEL,ORDER_DAY,NEXT_DAY))
    check_views(base,ids,expected,[])
    for ref,(target,_) in exclusions.items():
        pair = (entry(before["O"],ref)["issueId"], entry(before[target],ref)["issueId"])
        exact(base,pair,409,tokens[0])
    for ref in list(positives)[:5]:
        exact(base,(entry(before["O"],ref)["issueId"],entry(before["F"],ref)["issueId"]),409,tokens[0])

    pair = expected[0][:2]
    exact(base,pair,401)
    barrier = threading.Barrier(FANOUT)
    def compete(index):
        barrier.wait(timeout=20)
        return confirm(base,pair,tokens[index])
    with ThreadPoolExecutor(max_workers=FANOUT) as pool:
        responses = list(pool.map(compete,range(FANOUT)))
    statuses = Counter(status for status,_ in responses)
    check(statuses == {200:1,409:FANOUT-1}, f"unexpected race distribution {statuses}")
    winner = next(i for i,(status,_) in enumerate(responses) if status == 200)
    first = responses[winner][1]
    check(first["confirmedBy"] == f"QA-{winner}" and first["note"] == NOTE and first["confirmedAt"],
          "confirmation identity, time or reason missing")
    with ThreadPoolExecutor(max_workers=FANOUT) as pool:
        replays = list(pool.map(lambda _:exact(base,pair,200,tokens[winner]),range(FANOUT)))
    check(all(row == first for row in replays),"winning retry changed original confirmation")
    exact(base,pair,409,tokens[winner],note="改写原因")
    exact(base,(expected[1][0],first["paymentIssueId"]),409,tokens[winner])

    links = [first] + [exact(base,key[:2],200,tokens[0]) for key in expected[1:]]
    check([candidate_key(r) for r in links] == expected and len({r["id"] for r in links}) == len(expected),
          "confirmed IDs or evidence did not match the twenty gold pairs")
    check_views(base,ids,[],links)
    # A new pair now has the same ref, scope and amount on both sides, using a previously consumed bankRef.
    later_order = batch("再次出现的凭证：应收",day="2026-12-03")
    later_payment = batch("再次出现的凭证：流水",day="2026-12-04")
    order(later_order,"REUSE",first["amountCents"])
    payment(later_payment,"REUSE",first["bankRef"],first["amountCents"])
    for role,payload in (("RO",later_order),("RP",later_payment)):
        data[role] = payload
        ids[role],before[role] = submit_batch(base,payload,role)
    reuse_pair = (entry(before["RO"],"REUSE")["issueId"],entry(before["RP"],"REUSE")["issueId"])
    exact(base,reuse_pair,409,tokens[0])
    check_views(base,ids,[],links)
    traces = compare_daily(base,ids,before,len(links))
    summary = {
        "eligible_gold_pairs":len(expected), "gold_pairs_observed_from_both_batches":len(expected),
        "confirmed_distinct_links":len(links),"expected_exclusions_rejected":dict(Counter(reason for _,reason in exclusions.values())),
        "excluded_order_groups":len(exclusions),
        "cross_merchant_decoys_sharing_good_voucher_rejected":5, "previously_consumed_voucher_new_pair_http":409,
        "original_daily_batches_unchanged":len(ids), "original_daily_entries_compared":sum(len(d["entries"]) for d in before.values()),
        "appended_confirmation_audits":traces, "competing_reviewers":FANOUT,"race_http":{"200":1,"409":FANOUT-1},
        "same_reviewer_retries_returning_original_confirmation":len(replays),"anonymous_http":401,
    }
    return ids,before,links,summary,data


def measure(bin_dir, jar):
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    java = java_binary()
    ver = subprocess.run([java,"-version"],capture_output=True,text=True,check=True)
    reviewers = {f"QA-{i}":secrets.token_urlsafe(32) for i in range(FANOUT)}
    with private_mysql(bin_dir) as (tmp, db_env, sql):
        mysql_version = sql("SELECT VERSION()")
        check(mysql_version.startswith("8.4."), "requires MySQL 8.4.x")
        port = free_port()
        measured_jar = tmp / "cross-day-acceptance.jar"
        shutil.copyfile(jar,measured_jar)
        jar_sha256 = hashlib.sha256(measured_jar.read_bytes()).hexdigest()
        command = [java,"-jar",str(measured_jar),f"--server.port={port}","--recon.sample=false"]
        env = {**db_env,"RECON_REVIEWERS_JSON":json.dumps(reviewers)}
        with running(command,tmp,port,"/api/batches",env) as base:
            check(request(base,"/api/batches") == [], "requires empty schema")
            ids,before,links,summary,data = run_scenario(base,list(reviewers.values()))
            ledger_counts = check_original_ledgers(sql,ids,data)
            check(sql("SELECT COUNT(*) FROM cross_day_links") == str(len(links)), "database link total")
        with running(command,tmp,port,"/api/batches",env) as base:
            check_views(base,ids,[],links)
            compare_daily(base,ids,before,len(links))
            old = links[0]
            restored = exact(base,(old["orderIssueId"],old["paymentIssueId"]),200,reviewers[old["confirmedBy"]])
            check(old == restored, "restart replay changed original confirmation")
            check_original_ledgers(sql,ids,data)
            check(sql("SELECT COUNT(*) FROM cross_day_links") == str(len(links)), "restart duplicated a link")
        check(sql("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() AND engine<>'InnoDB'") == "0",
              "non-InnoDB table found")
    check(hashlib.sha256(jar.read_bytes()).hexdigest() == jar_sha256,"input JAR changed during acceptance")
    fixture_bytes = json.dumps(fixture(),ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
    return {
        "scope":"Synthetic one-to-one settlement. The 20 gold pairs settle the next day across a month boundary; partial and multi-payment matches are excluded.",
        "started_at_utc":started,
        "environment":{"mysql":mysql_version,"engine":"InnoDB","java":(ver.stderr+ver.stdout).splitlines()[0],
                       "os":platform.system(),"python":platform.python_version()},
        "sha256":{"jar":jar_sha256,"labeled_fixture":hashlib.sha256(fixture_bytes).hexdigest(),
                  "acceptance_script":hashlib.sha256(Path(__file__).read_bytes()).hexdigest()},
        **summary,"raw_ledger_rows_matched_to_original_input":ledger_counts,
        "restart_confirmed_links_rechecked":len(links),"restart_idempotent_replay":True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-bin",type=Path,required=True)
    parser.add_argument("--jar",type=Path,default=ROOT/"recon-desk"/"target"/"recon-desk-1.0.0.jar")
    parser.add_argument("--output",type=Path,default=ROOT/"verification"/"results"/"cross_day_metrics.json")
    args = parser.parse_args()
    result = measure(args.mysql_bin,args.jar.resolve(strict=True))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    print(json.dumps(result,ensure_ascii=False))
