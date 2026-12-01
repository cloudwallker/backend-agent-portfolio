"""Reopen a previous receipt-watch database, attach late bank evidence and confirm the original payout."""
import argparse
import hashlib
import json
import secrets
from pathlib import Path

from measure_cross_day import batch, order, payment, submit_batch
from measure_receipt_watches import JAR, queue, race, service
from measure_settlements import post
from mysql_acceptance import private_mysql
from runtime import ROOT, free_port, request, running


def bank_day(base, ref, cents, merchant="QH", day="2026-12-02", name=None):
    data = batch(name or "银行到账 · "+ref, merchant=merchant, channel="CARD", day=day)
    payment(data, "PAYOUT-"+ref, "BN-"+ref, cents)
    return submit_batch(base,data, f"bank-{merchant}-{day}-{ref}")[0]


def channel_file(base, original, ref):
    return request(base, "/api/settlements", {
        "batchId": original, "bankBatchId": original, "statementRef": "ST-"+ref, "bankRef": "BN-"+ref,
        "lines": [{"orderRef": ref+"-1", "grossCents": 35800, "feeCents": 800, "feeRef":"FEE-"+ref+"-1"},
                  {"orderRef": ref+"-2", "grossCents": 14200, "feeCents": 200, "feeRef":"FEE-"+ref+"-2"}]})

def open_watch(base, ref, token, merchant="QH"):
    data = batch("渠道订单 · "+ref,merchant=merchant,channel="CARD",day="2026-12-01")
    order(data,ref+"-1",35800)
    order(data,ref+"-2",14200)
    original = submit_batch(base,data,"order-"+ref)[0]
    first = channel_file(base,original,ref)
    path = "/api/settlements/"+first["id"]
    status, watch = post(base,path+"/receipt-watch",{"dueDay":"2026-12-02","reason":"已发函核对合并入账"},token)
    assert status == 200 and first["problems"] == ["BANK_MISSING"]
    return original,path,watch


def rival_bindings(base,tokens):
    merchant="COMPETING"
    refs=("LEFT","RIGHT")
    channels=[]
    for ref in refs:
        data=batch("并发归属 · "+ref,merchant=merchant,channel="CARD",day="2026-12-01")
        order(data,ref,50000)
        original,_=submit_batch(base,data,"rival-"+ref)
        form={"batchId":original,"bankBatchId":original,"statementRef":"ST-"+ref,"bankRef":"BN-COMMON",
              "lines":[{"orderRef":ref,"grossCents":50000,"feeCents":1000,"feeRef":"FEE-"+ref}]}
        statement=request(base,"/api/settlements",form)
        path="/api/settlements/"+statement["id"]
        assert post(base,path+"/receipt-watch",{"dueDay":"2026-12-02","reason":"银行回单未达"},tokens[0])[0]==200
        channels.append((original,form,path))
    bank=bank_day(base,"COMMON",49000,merchant)
    evidence={"bankBatchId":bank,"note":"按原单归属核对银行回单。"}
    calls=race([lambda p=path,t=token: post(base,p+"/receipt-watch/receipt",evidence,t)
                for (_,_,path),token in zip(channels,tokens)])
    assert sorted(status for status,_ in calls)==[200,409],calls
    won=next(i for i,response in enumerate(calls) if response[0]==200)
    other=1-won
    winner,loser=channels[won],channels[other]
    assert "OTHER_STATEMENT_RESERVED" in calls[other][1]["message"]
    assert sum(row["receiptAttached"] for row in queue(base,bank))==1
    assert post(base,winner[2]+"/receipt-watch/receipt",evidence,tokens[won])==calls[won]
    assert "link" not in request(base,loser[2]+"/receipt-watch")
    # Bind the direct competitor to the arriving batch from the outset, with independent orders.
    direct=request(base,"/api/settlements",{**loser[1],"statementRef":"DIRECT","bankBatchId":bank})
    assert "OTHER_STATEMENT_RESERVED" in direct["problems"]
    assert post(base,"/api/settlements/"+direct["id"]+"/confirm",{"note":"复核到账"},tokens[0])[0]==409
    # A distinct receipt with the winner's order must also remain unavailable.
    another=bank_day(base,"SECOND",49000,merchant)
    same_order=request(base,"/api/settlements",{**winner[1],"statementRef":"ORDER-RIVAL","bankBatchId":another,"bankRef":"BN-SECOND"})
    assert "OTHER_STATEMENT_RESERVED" in same_order["problems"]
    for b in (winner[0],bank):
        issue=request(base,"/api/batches/"+b)["entries"][0]["issueId"]
        assert post(base,"/api/issues/"+issue+"/decision",{"action":"APPROVE","note":"单日复核"},tokens[0])[0]==409
    assert post(base,winner[2]+"/confirm",{"note":"确认原单净额"},tokens[won])[0]==200
    assert post(base,loser[2]+"/receipt-watch/receipt",evidence,tokens[other])[0]==409
    return {"statements_contending_for_same_receipt":2,"distinct_receipt_links_created":1,
            "competing_statement_conflicts":1,"direct_review_with_reserved_receipt_blocked":True,
            "separate_receipt_with_reserved_order_blocked":True,"ordinary_approvals_blocked_before_confirmation":2}


def cross_day_reservation(base,token):
    for first in ("CHANNEL","CROSS"):
        merchant="ROUTE-"+first
        data=batch("原订单",merchant=merchant,channel="CARD",day="2026-12-01")
        order(data,"ROUTE",10000)
        orig,_=submit_batch(base,data,"route-order-"+first)
        form={"batchId":orig,"bankBatchId":orig,"statementRef":"ROUTE-ST","bankRef":"BN-ROUTE",
              "lines":[{"orderRef":"ROUTE","grossCents":10000,"feeCents":0}]}
        path="/api/settlements/"+request(base,"/api/settlements",form)["id"]
        assert post(base,path+"/receipt-watch",{"dueDay":"2026-12-02","reason":"待收次日回单"},token)[0]==200
        data=batch("次日入账",merchant=merchant,channel="CARD",day="2026-12-02")
        payment(data,"ROUTE","BN-ROUTE",10000)
        received,_=submit_batch(base,data,"route-bank-"+first)
        pair,=request(base,"/api/batches/"+orig+"/cross-day")["candidates"]
        body={"orderIssueId":pair["orderIssueId"],"paymentIssueId":pair["paymentIssueId"],"note":"订单回单一致"}
        link=lambda:post(base,path+"/receipt-watch/receipt",{"bankBatchId":received,"note":"核对到款"},token)[0]
        confirm=lambda:post(base,"/api/cross-day/confirm",body,token)[0]
        if first=="CHANNEL":
            assert link()==200
            assert request(base,"/api/batches/"+orig+"/cross-day")["candidates"]==[]
            assert confirm()==409
        else:
            assert confirm()==200 and link()==409


def browser_receipt(base, token, output):
    from playwright.sync_api import expect, sync_playwright
    original,path,_ = open_watch(base,"UI-LATE",token,"DEMO")
    receipt = bank_day(base,"UI-LATE",49000,"DEMO",name="渠道收款 · 次日银行文件")
    with sync_playwright() as pw, pw.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": 1320,"height": 1080},locale="zh-CN")
        errors = []
        page.on("pageerror",lambda err: errors.append(str(err)))
        page.goto(base+"/settlements.html#"+original)
        page.locator("#identityAction").click()
        page.locator("#token").fill(token)
        page.locator("#login button.primary").click()
        page.locator("#arrivedBatch").select_option(receipt)
        page.locator("#linkNote").fill("次日银行文件中查到同号回单，已核对结算净额。")
        page.locator("#linkForm button").click()
        expect(page.locator("#state")).to_have_text("可核销")
        expect(page.locator("#actual")).to_contain_text("490.00")
        expect(page.locator("#linkedRecord")).to_contain_text("渠道收款 · 次日银行文件")
        page.locator("#note").fill("财务核对原单和回单，确认净入账。")
        page.locator("#approve button").click()
        expect(page.locator("#state")).to_have_text("渠道已核销")
        page.locator(".watch-board summary").click()
        page.locator("#through").fill("2026-12-02")
        expect(page.locator("#dueList")).to_contain_text("无到期跟进单")
        page.locator("#batch").select_option(receipt)
        expect(page.locator("#linkedRecord")).to_contain_text("次日银行文件")
        page.locator("#sheet").screenshot(path=str(output),animations="disabled")
        page.set_viewport_size({"width":390,"height":844})
        expect(page.locator("#linkedRecord")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        assert not errors,errors
    assert request(base,path)["confirmedBy"]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-bin",required=True,type=Path)
    parser.add_argument("--jar",type=Path,default=JAR)
    parser.add_argument("--previous-jar",type=Path,help="First receipt-watch release to generate an actual prior database")
    parser.add_argument("--preview",type=Path)
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    tokens=[secrets.token_urlsafe(32) for _ in range(6)]
    reviewers={"清算岗"+str(i):token for i,token in enumerate(tokens)}
    with private_mysql(args.mysql_bin) as (tmp, env, sql):
        version=sql("SELECT VERSION()")
        assert version.startswith("8.4.")
        env={**env,"RECON_REVIEWERS_JSON":json.dumps(reviewers)}
        port=free_port()
        with running(service(args.previous_jar or args.jar,port),tmp,port,"/api/batches",env) as base:
            orig,path,old_watch=open_watch(base,"A",tokens[0])
            initial_statement=request(base,path)
            old_id=initial_statement["id"]
        cmd=service(args.jar,port)
        with running(cmd,tmp,port,"/api/batches",env) as base:
            assert request(base,path)==initial_statement
            assert request(base,path+"/receipt-watch")==old_watch
            wrong_scope=bank_day(base,"A",49000,merchant="OTHER")
            correct=bank_day(base,"A",49000)
            incoming_path=path+"/receipt-watch/receipt"
            def candidate(bank_id):
                return {"bankBatchId":bank_id,"note":"已核对银行同号回单及490元净额。"}
            assert post(base,incoming_path,candidate(correct))[0]==401
            assert post(base,incoming_path,candidate(wrong_scope),tokens[0])[0]==409
            assert post(base,incoming_path,candidate(orig),tokens[0])[0]==409
            short,short_path,_=open_watch(base,"SHORT",tokens[0])
            short_bank=bank_day(base,"SHORT",48999)
            status,error=post(base,short_path+"/receipt-watch/receipt",candidate(short_bank),tokens[0])
            assert status==409 and "NET_MISMATCH" in error["message"]
            early,early_path,_=open_watch(base,"EARLY",tokens[0])
            early_bank=bank_day(base,"EARLY",49000,day="2026-11-30")
            status,error=post(base,early_path+"/receipt-watch/receipt",candidate(early_bank),tokens[0])
            assert status==409 and "BANK_DATE_BEFORE_ORDER" in error["message"]
            assert "link" not in request(base,short_path+"/receipt-watch")
            results=race([lambda t=t: post(base,incoming_path,candidate(correct),t) for t in tokens])
            assert sorted(status for status,_ in results)==[200]+[409]*5
            winner=next(i for i,(status,_) in enumerate(results) if status==200)
            record=results[winner][1]
            assert record["watch"]==old_watch["watch"] and record["link"]["originalBankBatchId"]==orig
            assert record["link"]["bankBatchId"]==correct
            ready=request(base,path)
            assert ready["id"]==old_id and ready["status"]=="READY" and ready["bankCents"]==49000
            assert not ready["confirmedBy"]
            assert channel_file(base,orig,"A")==ready  # original channel file replay
            item=next(r for r in queue(base,correct) if r["statementId"]==old_id)
            assert item["receiptAttached"]
            form={"note":"三方凭证已核对，确认合并净入账。"}
            status,signed=post(base,path+"/confirm",form,tokens[0])
            assert status==200 and signed["status"]=="CONFIRMED" and signed["id"]==old_id
            assert old_id not in [r["statementId"] for r in queue(base,correct)]
            for b, count in ((orig,2),(correct,1)):
                details=request(base,"/api/batches/"+b)
                assert details["followupCount"]==0 and len(details["settlementUses"])==count
                assert any(row["id"]==old_id for row in request(base,"/api/batches/"+b+"/settlements"))
            assert sql("SELECT COUNT(*) FROM channel_receipt_links")=="1"
            competing=rival_bindings(base,tokens)
            cross_day_reservation(base,tokens[0])
            if args.preview:
                browser_receipt(base,tokens[0],args.preview)
        with running(cmd,tmp,port,"/api/batches",env) as base:
            assert request(base,path)==signed and request(base,path+"/receipt-watch")==record
            assert post(base,incoming_path,candidate(correct),tokens[winner])==(200,record)
    report={"fixture":"synthetic","mysql":version,"jar_sha256":hashlib.sha256(args.jar.read_bytes()).hexdigest(),
            "upgrade_jar_sha256":hashlib.sha256(args.previous_jar.read_bytes()).hexdigest() if args.previous_jar else None,
            "script_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "preserved_original_statement":True,"preserved_original_watch":True,"order_gross_cents":50000,
            "channel_fee_cents":1000,"late_receipt_cents":49000,"shortfall_one_cent_blocked":True,
            "other_merchant_and_earlier_day_blocked":True,"concurrent_reviewers":6,"links_written":1,
            "rejected_competing_links":5,"daily_batches_released_after_confirmation":2,
            "orders_in_original_statement":len(ready["lines"]),"confirmed_bank_receipts":1,
            "competing_reservations":competing,"cross_day_exclusive_in_both_directions":True,
            "original_upload_replayed":True,"signed_case_and_link_unchanged_after_restart":True}
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps(report,ensure_ascii=False))


if __name__=="__main__":
    main()
