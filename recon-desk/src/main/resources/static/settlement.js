const el=id=>document.getElementById(id);
const labels={READY:"可核销",BLOCKED:"待核实",CONFIRMED:"渠道已核销"};
const reasons={
  OTHER_STATEMENT_RESERVED:"其他结算单已实名关联这笔订单或银行回单，请核查原单",
  BANK_DATE_BEFORE_ORDER:"银行业务日早于订单业务日，请核对结算来源",
  ORDER_MISSING:"订单批次缺少结算单引用的订单",ORDER_GROSS_MISMATCH:"订单应收与渠道毛额不符",
  FEE_EVIDENCE_MISSING:"非零手续费缺少费用凭证号",BANK_MISSING:"指定银行批次没有该回单",
  NET_MISMATCH:"银行实收与渠道应付净额不符",BATCH_NOT_READY:"请先在对账工作台完成双方批次的日结核账",
  ORDER_AMBIGUOUS:"同一范围内存在重名订单",BANK_AMBIGUOUS:"同一范围内重复导入了同号银行回单",
  BANK_ALLOCATION_CONFLICT:"银行流水已关联其他订单，或同组包含其他回单",
  OTHER_ORDER_RECEIPT:"订单另有银行入账，需要人工辨认",ISSUE_ALREADY_REVIEWED:"涉及的日结差异已经人工处置",
  SETTLEMENT_ALREADY_USED:"订单或回单已由另一张结算单核销",CROSS_DAY_ALREADY_USED:"订单或回单已用于跨日核销"
};
const money=n=>n==null?"—":"¥"+(n/100).toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2});
let batches=[],sheet,token,reviewer,sampleId,revision=0;
async function call(path,body,headers={}) {
  const options={cache:"no-store",redirect:"error",headers};
  if(body!==undefined) Object.assign(options,{method:"POST",headers:{...headers,"Content-Type":"application/json"},body:JSON.stringify(body)});
  const res=await fetch("/api/"+path,options);
  const data=await res.json();
  if(!res.ok) throw new Error(data.message||"请求失败（"+res.status+"）");
  return data;
}
function showIdentity() {
  const personal=reviewer?.mode==="TOKEN" && reviewer.canApprove;
  el("identity").textContent="审批身份 · "+(reviewer?.reviewer||"访客");
  el("identityHelp").textContent=personal?"本页核销将以此身份留痕，刷新后需重新验证。":
    reviewer?.mode==="DEMO"?"共享席位可查看结算单。确认核销需配置个人审批令牌。":"访客可导入结算单；启用个人身份后可确认核销。";
  el("identityAction").hidden=reviewer?.mode!=="TOKEN";
  el("identityAction").textContent=personal?"退出身份":"启用审批身份";
  el("approve").hidden=!personal || sheet?.status!=="READY";
  el("watchForm").hidden=!personal || !sheet?.problems.includes("BANK_MISSING") || watch !== null;
  el("linkForm").hidden=!personal || !watch || !!receiptLink || sheet?.status==="CONFIRMED";
  const choose=el("candidateRows").querySelector("button");
  if(choose)choose.hidden=!personal;
  el("handoffForm").hidden=!personal || !ownership || sheet?.status==="CONFIRMED"
    || ownership.currentOwner!==reviewer.reviewer || el("toOwner").options.length<2;
}
let watch, receiptLink, ownership, detailVersion=0, boardVersion=0;
const businessToday=()=>new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Shanghai"}).format(new Date());
el("through").value=businessToday();
async function showDue() {
  const version=++boardVersion;
  const batch=el("batch").value, day=el("through").value;
  el("dueList").replaceChildren();
  if(!batch || !day)return;
  const rows=await call("batches/"+batch+"/receipt-watches?through="+encodeURIComponent(day));
  if(version!==boardVersion)return;
  if(!rows.length)el("dueList").textContent="截至所选日期，无到期跟进单。";
  for(const row of rows) {
    const button=document.createElement("button");
    button.textContent=[row.dueDay,row.statementRef,row.bankRef,row.owner,row.receiptAttached?"已补回单，待核销":"待回单"].join(" · ");
    button.onclick=()=>{el("batch").value=row.batchId;syncHash();load(row.batchId,row.statementId).catch(report);};
    el("dueList").append(button);
  }
}
el("through").onchange=()=>showDue().catch(report);
async function watchDetail(id) {
  const version=++detailVersion;
  const path="settlements/"+id+"/receipt-watch";
  const detail=await call(path);
  const state=detail.watch ? await call(path+"/handoffs") : null;
  if(sheet?.id!==id || version!==detailVersion)return;
  ownership=state;
  el("handoffs").hidden=!state;
  if(state) {
    el("currentOwner").textContent="现负责人："+state.currentOwner+" · 已交接 "+state.revision+" 次";
    el("handoffHistory").replaceChildren(...state.history.map(entry=>{
      const row=document.createElement("li");
      row.textContent=entry.fromOwner+" → "+entry.toOwner+" · "+entry.reason+" · "+new Date(entry.transferredAt).toLocaleString("zh-CN",{hour12:false});
      return row;
    }));
  }
  el("candidatePanel").hidden=!detail.watch || !!detail.link || sheet.status==="CONFIRMED";
  el("candidateScope").textContent=[sheet.merchant+" / "+sheet.channel,sheet.bankRef,"应付净额 "+money(sheet.netCents)].join(" · ");
  watch=detail.watch;
  receiptLink=detail.link;
  const batchLabel=id=>batches.find(b=>b.id===id)?.name||id;
  el("linkedRecord").textContent=receiptLink ? "原查账批次："+batchLabel(receiptLink.originalBankBatchId)+
    " · 实际回单批次："+batchLabel(receiptLink.bankBatchId)+" · "+receiptLink.reviewer+" · "+receiptLink.note : "";
  el("arrivedBatch").replaceChildren(new Option("选择同商户、同渠道的银行批次",""),
    ...batches.filter(b=>b.id!==sheet.bankBatchId && b.merchant===sheet.merchant && b.channel===sheet.channel)
      .map(b=>new Option(b.name+" · "+b.businessDate,b.id)));
  el("watchPanel").hidden=!watch && !sheet.problems.includes("BANK_MISSING");
  el("watchRecord").textContent=watch ? "原登记人："+watch.owner+" · "+watch.dueDay+" 跟进 · "+watch.reason : "欢迎在启用个人审批身份后登记跟催事由与约定日期。";
  showIdentity();
}
el("watchForm").onsubmit=async event=>{
  event.preventDefault();
  const id=sheet.id, button=event.submitter;
  button.disabled=true;
  try {
    await call("settlements/"+id+"/receipt-watch",{dueDay:el("dueDay").value,reason:el("watchReason").value},{Authorization:"Bearer "+token});
    await watchDetail(id);await showDue();
  } catch(error){report(error);} finally {button.disabled=false;}
};
let searchVersion=0;
el("searchReceipts").onclick=async()=>{
  const version=++searchVersion,id=sheet.id;
  const button=el("searchReceipts");
  button.disabled=true;
  el("arrivedBatch").value="";
  el("candidateRows").replaceChildren();
  el("candidateStatus").textContent="正在核对银行流水…";
  try {
    const result=await call("settlements/"+id+"/receipt-watch/candidates");
    if(version!==searchVersion || sheet?.id!==id)return;
    const ambiguous=result.status==="AMBIGUOUS";
    const message={MATCH:"找到 1 个可关联批次。请核对后选用，并填写补录依据。",
      AMBIGUOUS:"同号回单涉及 "+result.totalReceipts+" 个批次，请核对重复来源。",
      NO_MATCH:"暂无可关联批次。"+result.reasons.map(r=>r==="ORIGINAL_BATCH"?"回单来自原查账批次":reasons[r]||r).join("；"),
      ALREADY_LINKED:"原单已有实名关联记录，请刷新查看。",CONFIRMED:"原单已核销，请刷新查看。",NO_WATCH:"请先登记缺回单跟进。"};
    el("candidateStatus").textContent=message[result.status]+(result.truncated?" 仅列出前 "+result.ambiguousReceipts.length+" 条。":"");
    for(const item of (ambiguous?result.ambiguousReceipts:result.candidates)) {
      const row=document.createElement("li"), title=document.createElement("strong"), meta=document.createElement("span");
      title.textContent=item.batchName;
      meta.textContent=item.businessDay+" · 银行实收 "+money(item.amountCents);
      const detail=document.createElement("div");detail.append(title,meta);row.append(detail);
      if(!ambiguous) {
        const choose=document.createElement("button");choose.type="button";choose.textContent="选用此批次";
        choose.hidden=reviewer?.mode!=="TOKEN" || !reviewer.canApprove;
        choose.onclick=()=>{
          const select=el("arrivedBatch");
          if(!Array.from(select.options).some(option=>option.value===item.batchId))
            select.add(new Option(item.batchName+" · "+item.businessDay,item.batchId));
          select.value=item.batchId;el("linkNote").focus();
        };
        row.append(choose);
      }
      el("candidateRows").append(row);
    }
  } catch(error){if(version===searchVersion)el("candidateStatus").textContent=error.message;}
  finally {if(version===searchVersion)button.disabled=false;}
};
el("linkForm").onsubmit=async event=>{
  event.preventDefault();
  const id=sheet.id, button=event.submitter;
  button.disabled=true;
  try {
    await call("settlements/"+id+"/receipt-watch/receipt",{bankBatchId:el("arrivedBatch").value,note:el("linkNote").value},{Authorization:"Bearer "+token});
    if(sheet?.id===id)await load(el("batch").value,id);
  } catch(error){report(error);} finally {button.disabled=false;}
};
el("handoffForm").onsubmit=async event=>{
  event.preventDefault();
  const id=sheet.id,button=event.submitter;
  const body={expectedRevision:ownership.revision,toOwner:el("toOwner").value,reason:el("handoffReason").value.trim()};
  button.disabled=true;
  try {
    await call("settlements/"+id+"/receipt-watch/handoffs",body,{Authorization:"Bearer "+token});
    if(sheet?.id===id){el("handoffReason").value="";el("statusMsg").textContent="跟催负责人已更新。";}
  } catch(error){report(error);}
  finally {
    if(sheet?.id===id)await Promise.all([watchDetail(id),showDue()]).catch(report);
    button.disabled=false;
  }
};
function paint(data) {
  searchVersion++;el("searchReceipts").disabled=false;
  el("candidateRows").replaceChildren();el("candidateStatus").textContent="";el("candidatePanel").hidden=true;
  ownership=null;detailVersion++;
  el("handoffs").hidden=true;el("handoffForm").reset();
  receiptLink=undefined;
  el("linkForm").reset();
  watch=undefined;
  el("watchPanel").hidden=true;
  el("watchForm").reset();
  el("dueDay").value=businessToday();
  if(data)watchDetail(data.id).catch(report);
  sheet=data;el("sheet").hidden=!sheet;el("note").value="";
  if(!sheet)return;
  const t=sheet;
  el("scope").textContent=t.merchant+" / "+t.channel;
  el("statementNo").textContent=t.statementRef;
  el("state").textContent=labels[t.status];el("state").className=t.status==="BLOCKED"?"tag warn":"tag";
  for(const [id,v] of Object.entries({gross:t.grossCents,fees:t.feeCents,net:t.netCents,actual:t.bankCents,delta:t.deltaCents}))
    el(id).textContent=money(v);
  el("bankRef").textContent=t.bankRef;
  el("lines").replaceChildren(...t.lines.map(l=>{
    const tr=document.createElement("tr");
    [l.orderRef,money(l.orderCents),money(l.grossCents),money(l.feeCents),l.feeRef||(l.feeCents?"缺少凭证":"—")].forEach((v,i)=>{
      const cell=document.createElement("td");cell.textContent=v;if(i>0&&i<4)cell.className="num";tr.append(cell);
    });return tr;
  }));
  el("reasons").textContent=t.problems.map(r=>reasons[r]||r).join("；");
  el("signed").textContent=t.status==="CONFIRMED"?"核销人 "+t.confirmedBy+" · "+new Date(t.confirmedAt).toLocaleString("zh-CN",{hour12:false})+" · "+t.note:
    t.status==="READY"?"订单毛额、费用凭证与银行实收已核对，等待个人复核。":"";
  showIdentity();
}
async function load(id,preferred) {
  const version=++revision;
  showDue().catch(report);
  paint(null);el("statusMsg").textContent="";
  if(!id){el("statementList").textContent="先导入带商户、渠道和业务日的批次。";return;}
  const rows=await call("batches/"+id+"/settlements");
  if(version!==revision)return;
  if(!rows.length) {
    const empty=document.createElement("p");empty.textContent="该批次尚无结算单。";el("statementList").replaceChildren(empty);return;
  }
  const active=rows.find(s=>s.id===preferred)||rows[0];
  el("statementList").replaceChildren(...rows.map(s=>{
    const b=document.createElement("button");b.textContent=s.statementRef;b.setAttribute("aria-current",String(s.id===active.id));
    b.onclick=()=>load(id,s.id).catch(report);return b;
  }));
  const data=await call("settlements/"+active.id);
  if(version===revision)paint(data);
}
async function batchList(preferred,statement) {
  batches=(await call("batches")).filter(b=>b.merchant);
  for(const sel of ["batch","orders","bank"]) {
    el(sel).replaceChildren(...batches.map(b=>new Option(b.name+" · "+b.businessDate,b.id)));
    if(batches.some(b=>b.id===preferred))el(sel).value=preferred;
  }
  el("upload").disabled=!batches.length;
  await load(el("batch").value,statement);
  syncHash();
}
function syncHash() {
  if(el("batch").value)history.replaceState(null,"","#"+el("batch").value);
  el("back").href="/#"+el("batch").value;
}
function report(e){el("statusMsg").textContent=e.message;}
el("batch").onchange=()=>{syncHash();load(el("batch").value).catch(report);};
el("reload").onclick=()=>load(el("batch").value,sheet?.id).catch(report);
const sample={name:"青禾门店 · 渠道合并结算",merchant:"QH-STORE",channel:"ACQ-CNY",businessDate:"2026-06-30",
  orders:[{orderRef:"QH-101",amountCents:35800},{orderRef:"QH-102",amountCents:14200}],
  payments:[{bankRef:"BN-QH-630",orderRef:"PAYOUT-630",amountCents:49000}]};
el("sample").onclick=async e=>{
  const button=e.currentTarget;button.disabled=true;
  try{
    const row=await call("batches",sample,{"Idempotency-Key":"channel-template-v1"});
    sampleId=row.id;await call("batches/"+row.id+"/runs",{});
    await batchList(row.id);el("statusMsg").textContent="示例订单与银行流水已导入。点击「导入结算单」，再填入示例单据。";
  }catch(err){report(err);}finally{button.disabled=false;}
};
el("upload").onclick=()=>{
  el("import").reset();el("importError").textContent="";
  el("orders").value=el("batch").value;el("bank").value=el("batch").value;el("importDialog").showModal();
};
el("fill").onclick=()=>{
  if(sampleId){el("orders").value=sampleId;el("bank").value=sampleId;}
  el("statement").value="ST-QH-0630";el("receipt").value="BN-QH-630";
  el("inputLines").value="QH-101,35800,800,FEE-630-A\nQH-102,14200,200,FEE-630-B";
};
el("import").onsubmit=async e=>{
  e.preventDefault();const b=e.submitter;b.disabled=true;
  try{
    const lines=el("inputLines").value.trim().split(/\r?\n/).map((row,i)=>{
      const parts=row.split(",").map(p=>p.trim());
      const [orderRef,gross,fee,feeRef]=parts;
      if(parts.length<3||parts.length>4||![gross,fee].every(s=>/^[0-9]+$/.test(s)&&Number.isSafeInteger(Number(s))))
        throw new Error("第 "+(i+1)+" 行格式有误，金额使用整数分");
      return {orderRef,grossCents:Number(gross),feeCents:Number(fee),feeRef:feeRef||null};
    });
    const data=await call("settlements",{batchId:el("orders").value,bankBatchId:el("bank").value,
      statementRef:el("statement").value.trim(),bankRef:el("receipt").value.trim(),lines});
    el("importDialog").close();await batchList(data.batchId,data.id);
  }catch(err){el("importError").textContent=err.message;}finally{b.disabled=false;}
};
document.querySelectorAll(".close").forEach(b=>b.onclick=()=>b.closest("dialog").close());
el("identityAction").onclick=async()=>{
  if(token){token=null;el("toOwner").replaceChildren();reviewer=await call("reviewer");showIdentity();return;}
  el("loginError").textContent="";el("auth").showModal();
};
el("auth").onclose=()=>el("login").reset();
el("login").onsubmit=async e=>{
  e.preventDefault();const b=e.submitter;b.disabled=true;const value=el("token").value;el("token").value="";
  try {const who=await call("reviewer",undefined,{Authorization:"Bearer "+value});
    const names=await call("receipt-watch/reviewers",undefined,{Authorization:"Bearer "+value});
    if(el("auth").open){
      token=value;reviewer=who;
      el("toOwner").replaceChildren(new Option("选择接班人",""),...names.map(name=>new Option(name,name)));
      showIdentity();el("auth").close();
    }
  }catch(err){el("loginError").textContent=err.message;}finally{b.disabled=false;}
};
el("approve").onsubmit=async e=>{
  e.preventDefault();const b=e.submitter;b.disabled=true;
  try{const data=await call("settlements/"+sheet.id+"/confirm",{note:el("note").value.trim()},{Authorization:"Bearer "+token});
    paint(data);await showDue();el("statusMsg").textContent="已保存核销记录。";
  }catch(err){await load(el("batch").value,sheet?.id).catch(report);report(err);}finally{b.disabled=false;}
};
call("reviewer").then(who=>{reviewer=who;showIdentity();}).catch(report);
batchList(location.hash.slice(1)).catch(report);
