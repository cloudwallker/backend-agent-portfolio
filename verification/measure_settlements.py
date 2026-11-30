"""Exercise fee-backed channel settlements against a disposable MySQL 8.4 instance."""

import argparse
import hashlib
import json
import platform
import secrets
import subprocess
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request

from measure_cross_day import batch, order, payment, submit_batch
from mysql_acceptance import private_mysql
from runtime import HTTP, ROOT, free_port, java_binary, request, running


WHY = "清算岗已逐项核对订单、渠道扣费凭证与银行回单"
FANOUT = 8


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def fixture():
    data = batch("渠道月结", merchant="QH", channel="CARD")
    forms = {}
    for tag, cents in (("balanced",49000), ("short",48999), ("no-fee-ref",49000),
                       ("gross",49000), ("no-bank",None), ("no-order",49000)):
        lines = []
        for suffix, gross, fee in (("A",35800,800), ("B",14200,200)):
            ref = f"{tag}-{suffix}"
            if tag != "no-order" or suffix != "B":
                order(data, ref, gross + (1 if tag == "gross" and suffix == "B" else 0))
            lines.append({"orderRef":ref, "grossCents":gross,"feeCents":fee,
                          "feeRef":None if tag == "no-fee-ref" and suffix == "A" else "F-"+ref})
        if cents is not None:
            payment(data, "GROUP-"+tag, "BN-"+tag, cents)
        forms[tag] = {"statementRef":"ST-"+tag, "bankRef":"BN-"+tag, "lines":lines}
    # These two pairs are simultaneously eligible for a channel or another disposition.
    order(data,"MANUAL",1000)
    payment(data,"GROUP-MANUAL","BN-MANUAL",1000)
    order(data,"CROSS",1000)
    return data, forms


def post(base, path, payload, token=None):
    headers = {"Content-Type":"application/json"}
    if token:
        headers["Authorization"]="Bearer "+token
    req=Request(base+path,data=json.dumps(payload).encode(),headers=headers)
    try:
        with HTTP.open(req,timeout=20) as resp:
            return resp.status, json.loads(resp.read() or "null")
    except HTTPError as error:
        with error:
            return error.code, json.loads(error.read() or "null")


def race(functions):
    barrier=threading.Barrier(len(functions))
    def enter(fn):
        barrier.wait(timeout=15)
        return fn()
    with ThreadPoolExecutor(max_workers=len(functions)) as pool:
        return list(pool.map(enter,functions))


def exercise(base, users, sql):
    data, forms=fixture()
    batch_id, snapshot=submit_batch(base,data,"statement-order")
    path="/api/settlements"
    truth={"balanced":[], "short":["NET_MISMATCH"], "no-fee-ref":["FEE_EVIDENCE_MISSING"],
           "gross":["ORDER_GROSS_MISMATCH"], "no-bank":["BANK_MISSING"], "no-order":["ORDER_MISSING"]}
    ids={}
    for name, form in forms.items():
        form.update(batchId=batch_id,bankBatchId=batch_id)
        if name=="balanced":
            creates=race([lambda:post(base,path,form) for _ in users])
            check(all(s==200 for s,d in creates) and len({d["id"] for s,d in creates})==1,"first import race")
            check(sql("SELECT COUNT(*) FROM channel_statements")=="1","single imported statement")
            v=creates[0][1]
        else:
            v=request(base,path,form)
        ids[name]=v["id"]
        check(v["problems"]==truth[name] and v["status"]==("BLOCKED" if truth[name] else "READY"),name)
        check((v["grossCents"],v["feeCents"],v["netCents"])==(50000,1000,49000),name+" totals")
        expected_delta=None if name=="no-bank" else -1 if name=="short" else 0
        check(v["deltaCents"]==expected_delta,name+" bank delta")
        if truth[name]:
            check(post(base,path+"/"+v["id"]+"/confirm",{"note":WHY},users[0])[0]==409,name+" confirm")
    # Import order is immaterial, but mutating a fee or reference under the same statement ID conflicts.
    base_form=forms["balanced"]
    reorder={**base_form,"lines":list(reversed(base_form["lines"]))}
    uploads=race([lambda:post(base,path,reorder) for _ in users])
    check(all(s==200 and d["id"]==ids["balanced"] for s,d in uploads),"duplicate import")
    check(post(base,path,{**base_form,"bankRef":"different"})[0]==409,"changed import")
    # A different statement pointing at the same financial facts must stay visible but cannot spend either.
    rival=request(base,path,{**base_form,"statementRef":"ST-OTHER"})
    confirm=path+"/"+ids["balanced"]+"/confirm"
    check(post(base,confirm,{"note":WHY})[0]==401,"anonymous")
    outcomes=race([lambda t=t:post(base,confirm,{"note":WHY},t) for t in users])
    counts=Counter(s for s,d in outcomes)
    check(counts=={200:1,409:7},"8 reviewer race")
    winner=next(i for i,(s,d) in enumerate(outcomes) if s==200)
    signed=outcomes[winner][1]
    check(signed["confirmedBy"]=="清算"+str(winner) and signed["note"]==WHY,"winning reviewer")
    replay=race([lambda:post(base,confirm,{"note":WHY},users[winner]) for _ in users])
    check(all(s==200 and d==signed for s,d in replay),"winning replay")
    check(post(base,confirm,{"note":"改写"},users[winner])[0]==409,"modified retry")
    check("SETTLEMENT_ALREADY_USED" in request(base,path+"/"+rival["id"])["problems"],"rival conflict")
    check(sql("SELECT COUNT(*) FROM channel_order_uses")=="2","two distinct orders claimed")
    check(sql("SELECT COUNT(*) FROM channel_confirmations")=="1","one distinct bank receipt claimed")
    check(sql("SELECT COUNT(*) FROM audit WHERE tool='channel_confirm'")=="1","one audit on shared batch")

    # Isolate each uniqueness dimension. Both alternatives balance to zero and introduce no raw reference ambiguity.
    fresh=batch("同日其他应收与回单",merchant="QH",channel="CARD")
    order(fresh,"UNUSED-ORDER",49000)
    payment(fresh,"FRESH-GROUP","UNUSED-BANK",49000)
    fresh_id,_=submit_batch(base,fresh,"statement-unused")
    fresh_lines=[{"orderRef":"UNUSED-ORDER","grossCents":49000,"feeCents":0,"feeRef":None}]
    for form in (
        {**base_form,"statementRef":"ST-SPENT-RECEIPT","batchId":fresh_id,"lines":fresh_lines},
        {**base_form,"statementRef":"ST-SPENT-ORDERS","bankBatchId":fresh_id,"bankRef":"UNUSED-BANK"},
    ):
        used=request(base,path,form)
        check(used["deltaCents"]==0 and used["problems"]==["SETTLEMENT_ALREADY_USED"],"independent uniqueness")
        check(post(base,path+"/"+used["id"]+"/confirm",{"note":WHY},users[1])[0]==409,"spent single dimension")

    # The same text can identify independent documents in another institution or channel.
    isolates=[]
    for label,merchant,channel in (("merchant","qh","CARD"),("channel","QH","card")):
        other={**data,"merchant":merchant,"channel":channel}
        other_id,_=submit_batch(base,other,"scope-"+label)
        check(post(base,path,{**base_form,"bankBatchId":other_id})[0]==409,"mixed "+label)
        scoped=request(base,path,{**base_form,"batchId":other_id,"bankBatchId":other_id})
        scoped=request(base,path+"/"+scoped["id"]+"/confirm",{"note":WHY},{"Authorization":"Bearer "+users[0]})
        check(scoped["confirmedBy"]=="清算0","scope isolation")
        isolates.append(scoped["id"])

    def simple(order_ref, bank_ref, bank_batch):
        form={"statementRef":"ST-"+order_ref,"batchId":batch_id,"bankBatchId":bank_batch,"bankRef":bank_ref,
              "lines":[{"orderRef":order_ref,"grossCents":1000,"feeCents":0,"feeRef":None}]}
        v=request(base,path,form)
        check(v["status"]=="READY","concurrent fixture must start eligible")
        return path+"/"+v["id"]+"/confirm"
    late=batch("次日银行回单",merchant="QH",channel="CARD",day="2026-12-01")
    payment(late,"CROSS","BN-CROSS",1000)
    later,_=submit_batch(base,late,"statement-late")
    cp=simple("CROSS","BN-CROSS",later)
    pairs=request(base,"/api/batches/"+batch_id+"/cross-day")["candidates"]
    pair=next(p for p in pairs if p["orderRef"]=="CROSS")
    cross_req={k:pair[k] for k in ("orderIssueId","paymentIssueId")}
    cross_req["note"]=WHY
    both=race([lambda:post(base,cp,{"note":WHY},users[0]),lambda:post(base,"/api/cross-day/confirm",cross_req,users[1])])
    check(sorted(v[0] for v in both)==[200,409],"cross-day race")
    check(int(sql("SELECT COUNT(*) FROM cross_day_links WHERE order_ref='CROSS'"))+
          int(sql("SELECT COUNT(*) FROM channel_order_uses WHERE order_ref='CROSS'"))==1,"cross-day exclusivity")
    mp=simple("MANUAL","BN-MANUAL",batch_id)
    issue=next(row["issueId"] for row in snapshot["entries"] if row["orderRef"]=="MANUAL")
    manual=race([lambda:post(base,mp,{"note":WHY},users[0]),
                 lambda:post(base,"/api/issues/"+issue+"/decision",{"action":"APPROVE","note":WHY},users[1])])
    check(sorted(v[0] for v in manual)==[200,409] or sorted(v[0] for v in manual)==[204,409],"ordinary approval race")
    check(int(sql("SELECT COUNT(*) FROM issues WHERE id='"+issue+"' AND decision='APPROVE'"))+
          int(sql("SELECT COUNT(*) FROM channel_order_uses WHERE order_ref='MANUAL'"))==1,"manual exclusivity")

    duplicate=batch("重复回单传输",merchant="QH",channel="CARD",day="2026-12-02")
    payment(duplicate,"GROUP-REPEAT","BN-balanced",49000)
    duplicate_id,_=submit_batch(base,duplicate,"statement-voucher-reupload")
    repeated=request(base,path,{**base_form,"statementRef":"ST-REPEATED","bankBatchId":duplicate_id})
    check(set(repeated["problems"])>={"BANK_AMBIGUOUS","SETTLEMENT_ALREADY_USED"},"reuploaded bank voucher")
    check(post(base,path+"/"+repeated["id"]+"/confirm",{"note":WHY},users[0])[0]==409,"reuploaded confirm")
    post_daily=request(base,"/api/batches/"+batch_id)
    initial={r["orderRef"]:r for r in snapshot["entries"]}
    # A race may legitimately leave an ordinary manual approval on MANUAL; every other entry must match byte for byte.
    check(all(r==initial[r["orderRef"]] for r in post_daily["entries"] if r["orderRef"]!="MANUAL"),"daily rows changed")
    stored={i:request(base,path+"/"+i) for i in [*ids.values(),rival["id"],*isolates,repeated["id"]]}
    check(stored[ids["balanced"]]==signed,"stored confirmation changed after reimport")
    return stored, (confirm,users[winner],signed), {
        "labeled_initial_statements":len(truth),"eligible":1,"blocked_by_expected_reason":5,"exact_one_cent_shortfall":-1,
        "orders_in_first_confirmation":2,"first_confirmation_distinct_bank_receipts":1,"first_confirmation_audits":1,
        "gross_cents":50000,"fees_cents":1000,"net_cents":49000,"concurrent_first_imports_single_statement":len(creates),
        "parallel_reimports_same_id":len(uploads),"separate_spent_order_and_spent_bank_cases_blocked":2,
        "competing_reviewers":FANOUT,"confirmation_http":{"200":counts[200],"409":counts[409]},
        "winner_replays_preserving_confirmation":len(replay),"isolated_scopes_with_identical_refs":len(isolates),
        "competing_workflows_exercised":["cross_day","ordinary_approval"],"exclusive_dispositions_per_race":1,
        "reuploaded_bank_receipt_rejected":True,"original_immutable_daily_entries_compared":len(initial)-1,
    }


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-bin",required=True,type=Path)
    parser.add_argument("--jar",type=Path,default=ROOT/"recon-desk"/"target"/"recon-desk-1.0.0.jar")
    parser.add_argument("--output",type=Path,default=ROOT/"verification"/"results"/"settlement_metrics.json")
    args=parser.parse_args()
    digest=hashlib.sha256(args.jar.read_bytes()).hexdigest()
    tokens=[secrets.token_urlsafe(32) for _ in range(FANOUT)]
    with private_mysql(args.mysql_bin) as (tmp, env, sql):
        version=sql("SELECT VERSION()")
        check(version.startswith("8.4."),"MySQL 8.4 required")
        env={**env,"RECON_REVIEWERS_JSON":json.dumps({"清算"+str(i):t for i,t in enumerate(tokens)})}
        port=free_port()
        cmd=[java_binary(),"-jar",str(args.jar.resolve()),f"--server.port={port}","--recon.sample=false","--recon.delay=40"]
        with running(cmd,tmp,port,"/api/batches",env) as base:
            stored, replay, result=exercise(base,tokens,sql)
        with running(cmd,tmp,port,"/api/batches",env) as base:
            for i, expected in stored.items():
                check(request(base,"/api/settlements/"+i)==expected,"restart statement differs")
            path,t,signed=replay
            check(post(base,path,{"note":WHY},t)==(200,signed),"restart replay differs")
    check(digest==hashlib.sha256(args.jar.read_bytes()).hexdigest(),"JAR changed during acceptance")
    java=subprocess.run([java_binary(),"-version"],capture_output=True,text=True,check=True)
    report={"scope":"Synthetic channel-statement reconciliation over actual HTTP endpoints, then a Java process restart",
            "environment":{"mysql":version,"os":platform.system(),"python":platform.python_version(),
                           "java":(java.stderr+java.stdout).splitlines()[0]},
            "jar_sha256":digest,"script_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            **result,"restart_statements_compared":len(stored),"restart_replay_preserved":True}
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False))


if __name__=="__main__":
    main()
