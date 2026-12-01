"""Find late payout evidence over HTTP; verify read-only results, old data, and separate signed actions."""
import argparse
import hashlib
import json
import secrets
from pathlib import Path

from measure_cross_day import batch, order, payment, submit_batch
from measure_late_receipts import bank_day, open_watch
from measure_receipt_watches import JAR, race, service
from measure_settlements import post
from mysql_acceptance import private_mysql
from runtime import free_port, request, running


def search(base,path,limit=10):
    return request(base,f"{path}/receipt-watch/candidates?limit={limit}")


def blocked(result,status,reason=None):
    assert result["status"]==status and result["candidates"]==[],result
    if reason:
        assert reason in result["reasons"], result


def bank(base,tag,ref,merchant="QH",channel="CARD",day="2026-12-02",cents=49000,run=True):
    data=batch("渠道入账 · "+tag,merchant=merchant,channel=channel,day=day)
    payment(data,"PAYOUT-"+tag,"BN-"+ref,cents)
    if run:
        return submit_batch(base,data,tag)[0]
    return request(base,"/api/batches",data,{"Idempotency-Key":"receipt-preview-"+tag})["id"]


def inspect_occupied(base,token):
    orig,path,_=open_watch(base,"HELD",token)
    received=bank_day(base,"HELD",49000)
    other=batch("同渠道第二组订单",merchant="QH",channel="CARD",day="2026-12-01")
    order(other,"HELD-RIVAL",50000)
    other_id=submit_batch(base,other,"held-rival")[0]
    competitor=request(base,"/api/settlements",{"batchId":other_id,"bankBatchId":other_id,
        "statementRef":"ST-RIVAL","bankRef":"BN-HELD","lines":[{"orderRef":"HELD-RIVAL",
        "grossCents":50000,"feeCents":1000,"feeRef":"F-RIVAL"}]})
    rival="/api/settlements/"+competitor["id"]
    assert post(base,rival+"/receipt-watch",{"dueDay":"2026-12-02","reason":"核对渠道原单"},token)[0]==200
    assert search(base,rival)["status"]=="MATCH"
    assert post(base,path+"/receipt-watch/receipt",{"bankBatchId":received,"note":"已对照银行回单"},token)[0]==200
    blocked(search(base,rival),"NO_MATCH","OTHER_STATEMENT_RESERVED")
    blocked(search(base,path),"ALREADY_LINKED")
    assert post(base,path+"/confirm",{"note":"已核对净到账"},token)[0]==200
    blocked(search(base,rival),"NO_MATCH","SETTLEMENT_ALREADY_USED")
    blocked(search(base,path),"CONFIRMED")
    assert len(request(base,"/api/batches/"+orig)["settlementUses"])==2


def inspect_cross_day(base,token):
    original=batch("跨日复核订单",merchant="QH",channel="CARD",day="2026-12-01")
    order(original,"TRANSIT",49000)
    orig=submit_batch(base,original,"x-order")[0]
    payout=request(base,"/api/settlements",{"batchId":orig,"bankBatchId":orig,"statementRef":"ST-TRANSIT",
        "bankRef":"BN-TRANSIT","lines":[{"orderRef":"TRANSIT","grossCents":49000,"feeCents":0}]})
    path="/api/settlements/"+payout["id"]
    assert post(base,path+"/receipt-watch",{"dueDay":"2026-12-02","reason":"等候跨日回单"},token)[0]==200
    data=batch("跨日复核回单",merchant="QH",channel="CARD",day="2026-12-02")
    payment(data,"TRANSIT","BN-TRANSIT",49000)
    submit_batch(base,data,"x-payment")
    assert search(base,path)["status"]=="MATCH"
    pair,=request(base,"/api/batches/"+orig+"/cross-day")["candidates"]
    status,_=post(base,"/api/cross-day/confirm",{"orderIssueId":pair["orderIssueId"],
        "paymentIssueId":pair["paymentIssueId"],"note":"跨日对上同笔银行流水"},token)
    assert status==200
    blocked(search(base,path),"NO_MATCH","CROSS_DAY_ALREADY_USED")


def browser(base,token,preview):
    from playwright.sync_api import expect, sync_playwright
    orig,path,_=open_watch(base,"NORTH-1201",token,"NORTH")
    with sync_playwright() as pw, pw.chromium.launch() as chromium:
        page=chromium.new_page(viewport={"width":1320,"height":1000},locale="zh-CN")
        errors=[]
        page.on("pageerror",lambda exc:errors.append(str(exc)))
        page.goto(base+"/settlements.html#"+orig)
        search_button=page.get_by_role("button",name="查找可关联的到账批次")
        search_button.click()
        expect(page.locator("#candidateStatus")).to_contain_text("暂无可关联批次")
        # The page was already open when the next bank batch arrived.
        paid=bank_day(base,"NORTH-1201",49000,"NORTH",name="北区门店 · 次日清算明细")
        search_button.click()
        expect(page.locator("#candidateRows")).to_contain_text("北区门店 · 次日清算明细")
        expect(page.locator("#candidateRows")).to_contain_text("490.00")
        choose=page.get_by_role("button",name="选用此批次")
        expect(choose).to_be_hidden()
        page.locator("#identityAction").click()
        page.locator("#token").fill(token)
        page.locator("#login button.primary").click()
        expect(choose).to_be_visible()
        expect(page.locator("#arrivedBatch")).to_have_value("")
        page.locator("#candidatePanel").screenshot(path=str(preview),animations="disabled")
        page.set_viewport_size({"width":390,"height":844})
        expect(choose).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        choose.click()
        expect(page.locator("#arrivedBatch")).to_have_value(paid)
        assert search(base,path)["status"]=="MATCH" and "link" not in request(base,path+"/receipt-watch")
        page.locator("#linkNote").fill("逐项核对银行流水与渠道扣费。")
        page.locator("#linkForm button").click()
        expect(page.locator("#state")).to_have_text("可核销")
        assert request(base,path)["confirmedBy"] is None
        page.locator("#note").fill("净入账与原单费用凭证一致。")
        page.locator("#approve button").click()
        expect(page.locator("#state")).to_have_text("渠道已核销")
        assert request(base,path)["status"]=="CONFIRMED"
        ambiguous_orig,_,_=open_watch(base,"CENTRAL",token,"NORTH")
        bank_day(base,"CENTRAL",49000,"NORTH")
        bank_day(base,"CENTRAL",48999,"NORTH",day="2026-12-03")
        page.goto(base+"/settlements.html#"+ambiguous_orig)
        page.reload()
        search_button.click()
        expect(page.locator("#candidateStatus")).to_contain_text("同号回单涉及 2 个批次")
        expect(page.locator("#candidateRows li")).to_have_count(2)
        expect(page.locator("#candidateRows button")).to_have_count(0)
        expect(page.locator("#arrivedBatch")).to_have_value("")
        assert not errors,errors
    return {"desktop_width_px":1320,"mobile_width_px":390,"new_batch_after_page_open":True,
            "manual_selection_then_attachment_then_confirmation":True,"ambiguous_rows_have_no_select_control":True}


def verify(args):
    token=secrets.token_urlsafe(32)
    with private_mysql(args.mysql_bin) as (temp,env,sql):
        version=sql("SELECT VERSION()")
        assert version.startswith("8.4.")
        env={**env,"RECON_REVIEWERS_JSON":json.dumps({"结算日班":token})}
        port=free_port()
        with running(service(args.previous_jar or args.jar,port),temp,port,"/api/batches",env) as base:
            orig,path,saved_watch=open_watch(base,"UPGRADE",token)
            paid=bank_day(base,"UPGRADE",49000)
            original=request(base,path)
            if args.previous_jar:
                request(base,path+"/receipt-watch/candidates",expected=(404,))
        cmd=service(args.jar,port)
        with running(cmd,temp,port,"/api/batches",env) as base:
            assert request(base,path)==original and request(base,path+"/receipt-watch")==saved_watch
            # Same voucher and amount, wrong merchant / channel; also correct scope and amount, wrong voucher.
            bank(base,"WRONG-M","UPGRADE",merchant="Qh")
            bank(base,"WRONG-C","UPGRADE",channel="Card")
            bank(base,"WRONG-REF","DIFFERENT")
            tables=sql("SHOW TABLES").splitlines()
            assert "audit" in tables and "channel_watch_handoffs" in tables
            checksum="CHECKSUM TABLE "+", ".join(tables)+" EXTENDED"
            before=sql(checksum)
            assert len(before.splitlines())==len(tables) and "NULL" not in before
            readings=race([lambda:search(base,path) for _ in range(8)])
            result=readings[0]
            assert all(item==result for item in readings)
            assert sql(checksum)==before, "Candidate reads changed persisted rows"
            assert result["status"]=="MATCH" and result["totalReceipts"]==1 and not result["truncated"]
            assert result["bankRef"]=="BN-UPGRADE" and result["expectedNetCents"]==49000
            match,=result["candidates"]
            assert match["batchId"]==paid and match["amountCents"]==49000 and match["businessDay"]=="2026-12-02"
            for bad_limit in (0,51):
                request(base,path+"/receipt-watch/candidates?limit="+str(bad_limit),expected=(400,))
            assert request(base,path+"/receipt-watch")==saved_watch
            payload={"bankBatchId":paid,"note":"比较原单渠道应付与银行净收款"}
            assert post(base,path+"/receipt-watch/receipt",payload)[0]==401
            assert post(base,path+"/confirm",{"note":"本人核对"},token)[0]==409
            assert post(base,path+"/receipt-watch/receipt",payload,token)[0]==200
            assert request(base,path)["status"]=="READY" and request(base,path)["confirmedBy"] is None
            blocked(search(base,path),"ALREADY_LINKED")
            assert post(base,path+"/confirm",{"note":"本人核对"})[0]==401
            assert post(base,path+"/confirm",{"note":"本人核对"},token)[0]==200
            blocked(search(base,path),"CONFIRMED")

            exceptions={"SHORT":("NET_MISMATCH",{"cents":48999}),
                        "EARLY":("BANK_DATE_BEFORE_ORDER",{"day":"2026-11-30"}),
                        "PENDING":("BATCH_NOT_READY",{"run":False})}
            for ref,(reason,kwargs) in exceptions.items():
                _,probe,_=open_watch(base,ref,token)
                blocked(search(base,probe),"NO_MATCH","BANK_MISSING")
                bank(base,"case-"+ref,ref,**kwargs)
                blocked(search(base,probe),"NO_MATCH",reason)
            _,dupe,_=open_watch(base,"DUP",token)
            first=bank_day(base,"DUP",49000)
            assert search(base,dupe)["candidates"][0]["batchId"]==first
            bank_day(base,"DUP",48999,day="2026-11-30")
            bank_day(base,"DUP",49000,day="2026-12-03")
            subset=search(base,dupe,1)
            blocked(subset,"AMBIGUOUS","BANK_AMBIGUOUS")
            assert subset["totalReceipts"]==3 and subset["truncated"] and len(subset["ambiguousReceipts"])==1
            full=search(base,dupe,50)
            assert len(full["ambiguousReceipts"])==3 and not full["truncated"]
            assert all(item["status"]=="AMBIGUOUS" for item in (full,subset))
            signed,error=post(base,dupe+"/receipt-watch/receipt",{"bankBatchId":first,"note":"使用上次查询内容"},token)
            assert signed==409 and "BANK_AMBIGUOUS" in error["message"]
            orig_review,review,_=open_watch(base,"DISPOSED",token)
            bank_day(base,"DISPOSED",49000)
            issue=request(base,"/api/batches/"+orig_review)["entries"][0]["issueId"]
            assert post(base,"/api/issues/"+issue+"/decision",{"action":"APPROVE","note":"已处置日结差异"},token)[0]==204
            blocked(search(base,review),"NO_MATCH","ISSUE_ALREADY_REVIEWED")
            inspect_occupied(base,token)
            inspect_cross_day(base,token)
            browser_result=browser(base,token,args.preview) if args.preview else None
        with running(cmd,temp,port,"/api/batches",env) as base:
            blocked(search(base,path),"CONFIRMED")
            assert request(base,path)["id"]==original["id"]
            assert request(base,path+"/receipt-watch")["watch"]==saved_watch["watch"]
            assert search(base,dupe,1)==subset
    return {"fixture":"synthetic","mysql":version,"concurrent_readers":len(readings),
            "persisted_tables_compared_by_checksum":len(tables),"tables_changed_by_search":0,
            "cross_merchant_cross_channel_or_wrong_voucher_excluded":3,"net_cents_matched":match["amountCents"],
            "ineligible_reasons_verified":[reason for reason,_ in exceptions.values()]+
                ["ISSUE_ALREADY_REVIEWED","OTHER_STATEMENT_RESERVED","SETTLEMENT_ALREADY_USED","CROSS_DAY_ALREADY_USED"],
            "ambiguous_receipts_before_limit":subset["totalReceipts"],"displayed_at_limit_one":len(subset["ambiguousReceipts"]),
            "eligible_after_truncation":len(subset["candidates"]),"stale_attach_http_status":signed,
            "prior_statement_and_followup_preserved":True,"verified_after_service_restart":True,"browser":browser_result}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-bin",type=Path,required=True)
    parser.add_argument("--previous-jar",type=Path,help="Initialize the same database using the 9871db6 release.")
    parser.add_argument("--jar",type=Path,default=JAR)
    parser.add_argument("--preview",type=Path,help="Exercise the desktop and mobile flows and save a Chromium screenshot.")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    result=verify(args)
    digest=lambda file:hashlib.sha256(file.read_bytes()).hexdigest()
    result.update(jar_sha256=digest(args.jar),script_sha256=digest(Path(__file__)),
                  previous_jar_sha256=digest(args.previous_jar) if args.previous_jar else None)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps(result,ensure_ascii=False))


if __name__=="__main__":
    main()
