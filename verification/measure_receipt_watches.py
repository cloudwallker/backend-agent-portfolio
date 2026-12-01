"""Measure missing-receipt handover using real HTTP, personal reviewers and a disposable MySQL 8.4."""
import argparse
import hashlib
import json
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from measure_cross_day import batch, order, submit_batch
from measure_settlements import post
from mysql_acceptance import private_mysql
from runtime import ROOT, free_port, java_binary, request, running

JAR = ROOT / "recon-desk/target/recon-desk-1.0.0.jar"
DATE = "2026-12-02"


def orders_day(base, name, ref, merchant="QH", day="2026-12-01"):
    data = batch(name, merchant=merchant, channel="CARD", day=day)
    order(data, ref, 50000)
    return submit_batch(base, data, ref)[0]


def statement(base, batch_id, ref):
    return request(base, "/api/settlements", {
        "batchId": batch_id, "bankBatchId": batch_id, "statementRef": "ST-"+ref,
        "bankRef": "BN-"+ref, "lines": [{"orderRef": ref, "grossCents": 50000,
                                        "feeCents": 1000, "feeRef": "FEE-"+ref}]})


def queue(base, batch_id, day=DATE):
    return request(base, f"/api/batches/{batch_id}/receipt-watches?through={day}")


def race(actions):
    start = threading.Barrier(len(actions))
    def run(action):
        start.wait(timeout=20)
        return action()
    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        return list(pool.map(run, actions))


def service(jar, port):
    return [java_binary(), "-jar", str(jar.resolve()), f"--server.port={port}",
            "--recon.sample=false", "--recon.delay=40"]


def browser_watch(base, batch_id, token, screenshot):
    from playwright.sync_api import expect, sync_playwright
    with sync_playwright() as pw, pw.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": 1320, "height": 1000}, locale="zh-CN")
        page.goto(base+"/settlements.html#"+batch_id)
        page.locator("#identityAction").click()
        page.locator("#token").fill(token)
        page.locator("#login button.primary").click()
        page.locator("#dueDay").fill(DATE)
        page.locator("#watchReason").fill("银行次日提供回单，日班联系渠道清算岗。")
        page.locator("#watchForm button").click()
        expect(page.locator("#watchRecord")).to_contain_text(DATE)
        page.locator(".watch-board summary").click()
        page.locator("#through").fill(DATE)
        expect(page.locator("#dueList")).to_contain_text("ST-UI")
        page.locator("#through").blur()
        page.evaluate("window.scrollTo(0,0)")
        page.screenshot(path=str(screenshot), full_page=True, animations="disabled")
        page.set_viewport_size({"width": 390, "height": 844})
        page.locator("#dueList button").filter(has_text="ST-UI").click()
        expect(page.locator("#statementNo")).to_have_text("ST-UI")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jar", type=Path, default=JAR)
    parser.add_argument("--mysql-bin", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--preview", type=Path)
    args = parser.parse_args()
    tokens = [secrets.token_urlsafe(32) for _ in range(6)]
    auth = {"日班清算"+str(i): t for i,t in enumerate(tokens)}
    form = {"dueDay": DATE, "reason": "已向银行申请补发同号回单。"}
    with private_mysql(args.mysql_bin) as (tmp, env, sql):
        version = sql("SELECT VERSION()")
        assert version.startswith("8.4.")
        env = {**env, "RECON_REVIEWERS_JSON": json.dumps(auth)}
        port = free_port()
        cmd = service(args.jar, port)
        with running(cmd,tmp,port,"/api/batches",env) as base:
            first = orders_day(base,"月初渠道应收","A")
            second = orders_day(base,"日班交接","B",day=DATE)
            outside = orders_day(base,"另一商户","C",merchant="OTHER")
            s = statement(base,first,"A")
            assert s["problems"] == ["BANK_MISSING"]
            path = "/api/settlements/"+s["id"]+"/receipt-watch"
            assert post(base,path,form)[0] == 401
            assert post(base,path,{**form,"dueDay":"2026-11-30"},tokens[0])[0] == 400
            attempts = race([lambda t=t: post(base,path,form,t) for t in tokens])
            assert sorted(v[0] for v in attempts) == [200]+[409]*5
            winner = next(i for i,(status,_) in enumerate(attempts) if status==200)
            stored = attempts[winner][1]
            assert all(post(base,path,form,tokens[winner]) == (200,stored) for _ in range(3))
            assert post(base,path,{**form,"reason":"更换约定"},tokens[winner])[0] == 409
            future = statement(base,second,"B")
            future_path = "/api/settlements/"+future["id"]+"/receipt-watch"
            assert post(base,future_path,{**form,"dueDay":"2026-12-05"},tokens[0])[0] == 200
            before = queue(base,second)
            assert [r["statementId"] for r in before] == [s["id"]]
            assert queue(base,second,"2026-12-01") == [] and queue(base,outside) == []
            assert len(queue(base,second,"2026-12-05")) == 2
            if args.preview:
                ui = orders_day(base,"回单跟催演示","UI",merchant="QH-DEMO")
                statement(base,ui,"UI")
                browser_watch(base,ui,tokens[0],args.preview)
        with running(cmd,tmp,port,"/api/batches",env) as base:
            assert request(base,path) == stored and queue(base,second)==before
    result = {"fixture":"synthetic","mysql":version,"jar_sha256":hashlib.sha256(args.jar.read_bytes()).hexdigest(),
              "script_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),"due_at_cutoff":len(before),
              "due_before_cutoff":0,"due_after_second_deadline":2,"other_merchant_cases_visible":0,
              "competing_reviewers":6,"accepted":1,"conflicts":5,"same_owner_replays":3,
              "cross_batch_handover":True,"unchanged_after_restart":True}
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps(result,ensure_ascii=False))


if __name__=="__main__":
    main()
