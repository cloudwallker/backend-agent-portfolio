"""Exercise duty handovers against a disposable MySQL 8.4 and optionally the browser workbench."""
import argparse
import hashlib
import json
import secrets
from pathlib import Path

from measure_late_receipts import bank_day, open_watch
from measure_receipt_watches import JAR, queue, race, service
from measure_settlements import post
from mysql_acceptance import private_mysql
from runtime import free_port, request, running

OPENED_BY="早班清算岗"
RECIPIENTS=["午班清算岗","夜班清算岗","周末清算岗","结算复核岗"]
DUE="2026-12-02"


def form(revision, target, reason):
    return {"expectedRevision":revision,"toOwner":target,"reason":reason}


def row(base,batch,statement_id):
    return next(item for item in queue(base,batch,DUE) if item["statementId"]==statement_id)


def browser(base,people,preview):
    from playwright.sync_api import expect, sync_playwright
    orig,path,_=open_watch(base,"SHIFT-DEMO",people[OPENED_BY],"SHIFT-DEMO")
    with sync_playwright() as pw, pw.chromium.launch() as chromium:
        page=chromium.new_page(viewport={"width":1320,"height":1000},locale="zh-CN")
        errors=[]
        page.on("pageerror",lambda problem:errors.append(str(problem)))
        page.goto(base+"/settlements.html#"+orig)
        expect(page.locator("#currentOwner")).to_contain_text(OPENED_BY)
        expect(page.locator("#handoffForm")).to_be_hidden()
        def login(owner):
            page.locator("#identityAction").click()
            page.locator("#token").fill(people[owner])
            page.locator("#login button.primary").click()
            expect(page.locator("#identity")).to_contain_text(owner)
        login(OPENED_BY)
        page.locator("#toOwner").select_option(RECIPIENTS[0])
        page.locator("#handoffReason").fill("银行将于下午补发回单，请接班后核对原订单和手续费。")
        page.locator("#handoffForm button").click()
        expect(page.locator("#currentOwner")).to_contain_text(RECIPIENTS[0])
        expect(page.locator("#watchRecord")).to_contain_text(OPENED_BY)
        expect(page.locator("#handoffHistory li")).to_have_count(1)
        expect(page.locator("#handoffForm")).to_be_hidden()
        page.locator(".watch-board summary").click()
        page.locator("#through").fill(DUE)
        expect(page.locator("#dueList")).to_contain_text(RECIPIENTS[0])
        page.reload()
        expect(page.locator("#currentOwner")).to_contain_text(RECIPIENTS[0])
        login(RECIPIENTS[0])
        expect(page.locator("#handoffForm")).to_be_visible()
        page.locator("#handoffHistory li").scroll_into_view_if_needed()
        page.locator("#watchPanel").screenshot(path=str(preview),animations="disabled")
        page.set_viewport_size({"width":390,"height":844})
        expect(page.locator("#handoffHistory")).to_contain_text("银行将于下午补发回单")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
    assert request(base,path+"/receipt-watch/handoffs")["revision"]==1


def execute(args):
    people={name:secrets.token_urlsafe(32) for name in [OPENED_BY,*RECIPIENTS]}
    token=people[OPENED_BY]
    with private_mysql(args.mysql_bin) as (tmp,env,sql):
        version=sql("SELECT VERSION()")
        assert version.startswith("8.4.")
        env={**env,"RECON_REVIEWERS_JSON":json.dumps(people)}
        port=free_port()
        with running(service(args.previous_jar or args.jar,port),tmp,port,"/api/batches",env) as base:
            original,path,old=open_watch(base,"SHIFT",token,"SHIFT")
            raw=request(base,path)
            if args.previous_jar:
                request(base,path+"/receipt-watch/handoffs",expected=(404,))
        cmd=service(args.jar,port)
        history=path+"/receipt-watch/handoffs"
        with running(cmd,tmp,port,"/api/batches",env) as base:
            baseline={"currentOwner":OPENED_BY,"revision":0,"history":[]}
            assert request(base,history)==baseline and request(base,path+"/receipt-watch")==old
            assert request(base,path)==raw
            request(base,"/api/receipt-watch/reviewers",expected=(401,))
            names=request(base,"/api/receipt-watch/reviewers",headers={"Authorization":"Bearer "+token})
            assert sorted(names)==sorted(RECIPIENTS)
            reason="早班休假，请接班后跟进银行回单。"
            choices=[form(0,name,reason) for name in RECIPIENTS]
            assert post(base,history,choices[0])[0]==401
            assert post(base,history,choices[0],people[RECIPIENTS[1]])[0]==403
            for target in (OPENED_BY,"未配置岗位"):
                assert post(base,history,form(0,target,reason),token)[0]==400
            assert post(base,history,form(8,RECIPIENTS[0],reason),token)[0]==409
            results=race([lambda data=data:post(base,history,data,token) for data in choices])
            assert sorted(s for s,_ in results)==[200,409,409,409]
            index=next(i for i,(s,_) in enumerate(results) if s==200)
            winner=RECIPIENTS[index]
            first=results[index][1]
            assert first["fromOwner"]==OPENED_BY and first["toOwner"]==winner and first["reason"]==reason
            assert first["revision"]==1 and first["transferredAt"]
            item=row(base,original,raw["id"])
            assert item["owner"]==winner and item["dueDay"]==old["watch"]["dueDay"]
            assert request(base,path+"/receipt-watch")==old
            # Only the current owner can transfer again. The former owner may still replay round one.
            next_form=form(1,OPENED_BY,"原经办人返岗，银行预计今日发送回单。")
            outcomes=race([lambda:post(base,history,next_form,token),
                           lambda:post(base,history,next_form,people[winner])])
            assert outcomes[0][0] in (403,409) and outcomes[1][0]==200
            second=outcomes[1][1]
            assert row(base,original,raw["id"])["owner"]==OPENED_BY
            assert post(base,history,choices[index],token)==(200,first)
            changed=form(0,winner,"不同理由")
            assert post(base,history,changed,token)[0]==409
            saved=request(base,history)
            assert saved=={"revision":2,"currentOwner":OPENED_BY,"history":[first,second]}
            assert sql("SELECT COUNT(*) FROM channel_watch_handoffs")=="2"
            assert sql("SELECT COUNT(*) FROM audit WHERE tool='receipt_handoff'")=="2"
            if args.preview: browser(base,people,args.preview)
        with running(cmd,tmp,port,"/api/batches",env) as base:
            assert request(base,history)==saved and request(base,path+"/receipt-watch")==old
            assert row(base,original,raw["id"])["owner"]==OPENED_BY
            received=bank_day(base,"SHIFT",49000,"SHIFT")
            assert post(base,path+"/receipt-watch/receipt",{"bankBatchId":received,"note":"补到原回单"},token)[0]==200
            assert post(base,path+"/confirm",{"note":"已复核净收款"},token)[0]==200
            assert post(base,history,form(2,RECIPIENTS[0],"拟再次新交接"),token)[0]==409
            assert post(base,history,next_form,people[winner])==(200,second)
            assert request(base,history)==saved and queue(base,original)==[]
    return {"fixture":"synthetic","mysql":version,"concurrent_destinations":len(choices),"first_transfer_writes":1,
            "stale_competitors_rejected":3,"different_authenticated_operators_in_second_race":2,
            "only_current_owner_transferred":True,"transfers_preserved_after_restart":len(saved["history"]),
            "original_watch_unchanged":True,"deadline_unchanged":True,"queue_owner_after_each_transfer_verified":True,
            "exact_replay_after_reassignment_and_confirmation":True,"new_transfer_after_confirmation_blocked":True}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-bin",required=True,type=Path)
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--jar",type=Path,default=JAR)
    parser.add_argument("--previous-jar",type=Path,help="Optional 20d8224 release to initialize the original database.")
    parser.add_argument("--preview",type=Path,help="Also exercise the real desktop and narrow-screen workbench.")
    args=parser.parse_args()
    result=execute(args)
    digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    result.update(jar_sha256=digest(args.jar),script_sha256=digest(Path(__file__)),
                  previous_jar_sha256=digest(args.previous_jar) if args.previous_jar else None)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps(result,ensure_ascii=False))


if __name__=="__main__":
    main()
