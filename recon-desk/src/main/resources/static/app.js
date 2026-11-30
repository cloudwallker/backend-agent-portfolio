const $ = id => document.getElementById(id);
const states = {QUEUED:"已排队",MATCHED:"已比对",REVIEW:"生成复核单",DONE:"核账完成",FAILED:"任务失败"};
const kinds = {MATCH:"一致",ORPHAN:"无对应订单",MISSING:"缺少流水",MULTIPLE:"多笔入账",AMOUNT:"金额不符"};
const decisions = {OPEN:"待复核",APPROVE:"已确认",ESCALATE:"已转交",CLAIMED:"调查中",CLOSED:"调查已结案",CROSS_DAY:"跨日已核销"};
const currency = new Intl.NumberFormat("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2});
const money = cents => currency.format(cents / 100);
let detail, selected, filter="all", timer, revision=0, reviewing, pendingImport;
let identity, activeToken, crossItem;
const linkedIssues=new Map();
const investigations=new Map();
const channelUses=new Map();
decisions.CHANNEL="渠道已核销";
function progress(entry) {
  if (channelUses.has(entry.issueId)) return "CHANNEL";
  if (linkedIssues.has(entry.issueId)) return "CROSS_DAY";
  const state=investigations.get(entry.issueId)?.state;
  return state && state!=="WAITING" ? state : entry.decision;
}
function setIdentity(current, token) {
  identity=current;
  activeToken=token;
  $("identityStatus").textContent=current.canApprove ? "审批身份 · "+current.reviewer : "审批身份 · 访客";
  $("identityHint").textContent=current.mode==="DEMO" ? "共享席位审批会以席位名称留痕。"
    : "个人令牌用于审批。访客可导入、核账、查看和导出交接单。";
  $("identityBtn").hidden=current.mode==="DEMO";
  $("identityBtn").textContent=current.canApprove ? "退出身份" : "启用审批身份";
  if (reviewing) {showReviewIdentity(reviewing);showInvestigation(reviewing);}
  if (crossItem) showCrossAccess();
}
function showReviewIdentity(entry) {
  const link=linkedIssues.get(entry.issueId);
  const open=progress(entry)==="OPEN";
  $("reviewForm").hidden=!open || !identity?.canApprove;
  let message="";
  if (open) {
    message=identity?.canApprove ? "将以「"+identity.reviewer+"」身份审批" : "请先启用审批身份，再处理差异。";
  } else if (channelUses.has(entry.issueId)) {
    const use=channelUses.get(entry.issueId);
    message="渠道已核销 · "+use.statementRef+" · "+use.bankRef+" · "+use.reviewer+" · "+use.note;
  } else if (link) {
    message="跨日核销 · "+link.confirmedBy+" · "+link.paymentDate+" · "+link.bankRef;
  } else if (entry.issueId) {
    message="复核人 · "+(entry.reviewedBy || "历史记录，身份未知");
    if (entry.reviewIdentity==="DEMO") message+="（共享席位）";
    if (entry.decidedAt) message+=" · "+new Date(entry.decidedAt).toLocaleString("zh-CN",{hour12:false});
  }
  $("reviewIdentity").textContent=message;
}
$("identityBtn").onclick=()=>{
  if (activeToken) {
    setIdentity({mode:"TOKEN",reviewer:null,canApprove:false},null);
    return;
  }
  $("authError").textContent="";
  $("authDialog").showModal();
};
$("authDialog").onclose=()=>$("authForm").reset();
$("authForm").onsubmit=async e=>{
  e.preventDefault();
  const token=$("tokenInput").value;
  $("tokenInput").value="";
  $("authSubmit").disabled=true;
  try {
    const current=await api("reviewer",{headers:{Authorization:"Bearer "+token},cache:"no-store",redirect:"error"});
    if (!$("authDialog").open) return;
    setIdentity(current,token);
    $("authDialog").close();
  } catch(error) {
    $("authError").textContent=error.message;
  } finally {
    $("authSubmit").disabled=false;
  }
};
function node(tag,text,cls) {
  const el=document.createElement(tag);
  el.textContent=text;
  if (cls) el.className=cls;
  return el;
}
async function api(path,options) {
  const r=await fetch("/api/"+path, options);
  if (!r.ok) {
    const error=await r.json().catch(()=>({}));
    const failure=new Error(error.message || "请求失败（"+r.status+"）");
    failure.status=r.status;
    throw failure;
  }
  return r.status===204 ? null : r.json();
}
function send(body,key) {
  const headers={"Content-Type":"application/json"};
  if (key) headers["Idempotency-Key"]=key;
  return {method:"POST",headers,body:JSON.stringify(body)};
}
function showError(error) {
  $("error").hidden=!error;
  $("error").textContent=error ? error.message : "";
}
async function list(preferred) {
  const batches=await api("batches");
  const sel=$("batchList");
  sel.replaceChildren(...batches.map(b=>new Option(b.name,b.id)));
  selected=batches.find(b=>b.id===preferred)?.id || batches[0]?.id;
  if (!selected) {
    $("stage").textContent="暂无批次";
    $("empty").textContent="导入第一组订单与银行流水即可开始。";
    return;
  }
  sel.value=selected;
  history.replaceState(null,"","#"+selected);
  await refresh();
}
async function refresh() {
  clearTimeout(timer);
  const version=++revision;
  try {
    const batchId=selected;
    const data=await api("batches/"+batchId);
    const cross=data.batch.merchant && data.run?.stage==="DONE" ? await api("batches/"+batchId+"/cross-day") : {candidates:[],confirmed:[]};
    if (version!==revision) return;
    linkedIssues.clear();
    for (const link of cross.confirmed) {
      linkedIssues.set(link.orderIssueId,link); linkedIssues.set(link.paymentIssueId,link);
    }
    investigations.clear();
    channelUses.clear();
    for (const use of data.settlementUses) channelUses.set(use.issueId,use);
    for (const item of data.investigations) investigations.set(item.issueId,item);
    detail={...data,cross};
    showError(null);
    render();
    if (data.run && !["DONE","FAILED"].includes(data.run.stage)) timer=setTimeout(refresh,450);
  } catch(error) {
    if (version===revision) {showError(error);timer=setTimeout(refresh,2500);}
  }
}
function render() {
  const {batch,run,entries,trace}=detail;
  $("channelLink").href="/settlements.html#"+batch.id;
  $("channelTotal").hidden=channelUses.size===0;
  $("channelCount").textContent=channelUses.size;
  $("stage").textContent=states[run?.stage] || "待核账";
  $("runBtn").hidden=!!run;
  $("orders").textContent=batch.orderCount+" 笔订单";
  $("payments").textContent=batch.paymentCount+" 条流水";
  const sums=entries.reduce((a,e)=>[a[0]+e.expectedCents,a[1]+e.receivedCents],[0,0]);
  [$("expected"),$("received"),$("difference")].forEach((el,i)=>{
    el.textContent=entries.length ? "¥"+money([sums[0],sums[1],sums[1]-sums[0]][i]) : "—";
  });
  renderCross();
  $("open").textContent=run?.stage==="DONE" ? entries.filter(e=>progress(e)==="OPEN").length : "—";
  $("issueCount").textContent="共 "+entries.filter(e=>e.issueId).length+" 张复核单";
  $("handoff").hidden=run?.stage!=="DONE";
  if (!$("handoff").hidden) {
    $("exportHandoff").href="/api/batches/"+encodeURIComponent(batch.id)+"/handoff.csv?view=investigation";
    $("followupCount").textContent=detail.followupCount;
    for (const [state,total,count] of [["CLAIMED","claimedTotal","handoffClaimed"],["CLOSED","closedTotal","handoffClosed"]]) {
      const n=detail.investigations.filter(item=>item.state===state).length;
      $(total).hidden=n===0; $(count).textContent=n;
    }
    $("crossTotal").hidden=!detail.cross.confirmed.length;
    $("handoffCross").textContent=detail.cross.confirmed.length;
    for (const [element,state] of [["handoffOpen","OPEN"],["handoffEscalated","ESCALATE"],["handoffApproved","APPROVE"]]) {
      $(element).textContent=entries.filter(entry=>progress(entry)===state).length;
    }
  }
  const visible=entries.filter(e=>{
    const state=progress(e);
    if (filter==="open") return state==="OPEN";
    if (filter==="followup") return ["OPEN","ESCALATE","CLAIMED"].includes(state);
    if (filter==="closed") return state && state!=="OPEN";
    return true;
  });
  $("rows").replaceChildren(...visible.map(e=>{
    const row=document.createElement("tr");
    const result=document.createElement("td");
    result.append(node("span",kinds[e.kind],e.kind==="MATCH" ? "tag" : "tag warn"));
    const action=document.createElement("td");
    const label=progress(e)==="OPEN" ? "复核" : e.decision==="ESCALATE" ? "调查记录" : "查看";
    const link=node("button",label);
    link.onclick=()=>openCase(e);
    action.append(link);
    row.append(node("td",e.orderRef),result,node("td",money(e.expectedCents),"num"),node("td",money(e.receivedCents),"num"),
      node("td",decisions[progress(e)] || "—","progress "+(progress(e) || "")),action);
    return row;
  }));
  $("empty").hidden=visible.length>0;
  $("empty").textContent=run ? (run.stage==="DONE" ? "此筛选下暂无明细。" : "等待任务生成结果…") : "订单与流水已导入。点击「开始核账」生成明细。";
  if (run?.stage==="FAILED") $("empty").textContent="任务已停止，请查看任务轨迹及服务日志。";
  $("trace").replaceChildren(...trace.map(ev=>{
    const li=document.createElement("li");
    li.append(node("time",new Date(ev.at).toLocaleTimeString("zh-CN",{hour12:false})),node("b",ev.tool),node("span",ev.detail));
    return li;
  }));
}
$("batchList").onchange=()=>{
  selected=$("batchList").value;
  $("handoff").hidden=true;
  $("crossDay").hidden=true;
  history.replaceState(null,"","#"+selected);
  refresh();
};
document.querySelectorAll("[data-filter]").forEach(btn=>btn.onclick=()=>{
  filter=btn.dataset.filter;
  document.querySelectorAll("[data-filter]").forEach(b=>b.setAttribute("aria-pressed",String(b===btn)));
  if (detail) render();
});
$("runBtn").onclick=async e=>{
  const btn=e.currentTarget;btn.disabled=true;
  try {await api("batches/"+selected+"/runs",{method:"POST"});await refresh();}
  catch(error){showError(error);} finally{btn.disabled=false;}
};
document.querySelectorAll(".close").forEach(b=>b.onclick=()=>b.closest("dialog").close());
$("importBtn").onclick=()=>{
  $("importError").textContent="";
  $("importDialog").showModal();
};
$("example").onclick=()=>{
  const choice=$("sampleChoice").value;
  if (choice!=="daily") {
    const orders=choice==="orders";
    $("batchName").value=orders ? "澄江门店 · 月末应收" : "澄江门店 · 次日到账";
    $("merchant").value="CJ-STORE";$("channel").value="BANK-CNY";
    $("businessDate").value=orders ? "2026-11-30" : "2026-12-01";
    $("orderInput").value=orders ? "SO-N401,58000\nSO-N402,28600" : "";
    $("payInput").value=orders ? "" : "BK-1201-A,SO-N401,58000\nBK-1201-B,SO-N402,28600";
    pendingImport={signature:JSON.stringify(importPayload()),key:"cross-day-template-v1-"+choice};
    return;
  }
  $("merchant").value="";$("channel").value="";$("businessDate").value="";
  $("batchName").value="华东门店 · 日终结算";
  $("orderInput").value="SO-101,12500\nSO-102,8600\nSO-103,30000";
  $("payInput").value="BN-001,SO-101,12500\nBN-002,SO-102,8300\nBN-003,SO-109,5000";
};
function parseLines(raw,bank) {
  return raw.split(/\r?\n/).map(s=>s.trim()).filter(Boolean).map((line,index)=>{
    const parts=line.split(",").map(s=>s.trim());
    const cents=parts.at(-1);
    if(parts.length!==(bank ? 3 : 2) || !/^[0-9]+$/.test(cents) || !Number.isSafeInteger(Number(cents)))
      throw new Error((bank ? "流水" : "订单")+"第 "+(index+1)+" 行格式有误");
    const item={orderRef:parts.at(-2),amountCents:Number(cents)};
    if(bank) item.bankRef=parts[0];
    return item;
  });
}
function importPayload() {
  const body={name:$("batchName").value.trim(),orders:parseLines($("orderInput").value,false),
    payments:parseLines($("payInput").value,true)};
  const context={merchant:$("merchant").value.trim(),channel:$("channel").value.trim(),businessDate:$("businessDate").value};
  if (Object.values(context).some(Boolean)) {
    if (!Object.values(context).every(Boolean)) throw new Error("商户、渠道和结算业务日须同时填写");
    Object.assign(body,context);
  }
  return body;
}
$("importForm").onsubmit=async e=>{
  e.preventDefault();
  const btn=e.submitter;btn.disabled=true;
  try {
    const body=importPayload();
    const signature=JSON.stringify(body);
    if(pendingImport?.signature!==signature) pendingImport={signature,key:crypto.randomUUID()};
    const batch=await api("batches",send(body,pendingImport.key));
    await list(batch.id);
    $("importDialog").close();$("importForm").reset();pendingImport=null;
  } catch(error){$("importError").textContent=error.message;} finally{btn.disabled=false;}
};
async function openCase(e) {
  reviewing=e;
  $("reviewTitle").textContent=e.orderRef+" · "+kinds[e.kind];
  $("reviewSummary").textContent="订单应收 ¥"+money(e.expectedCents)+"　银行实收 ¥"+money(e.receivedCents);
  $("evidence").textContent="读取银行流水…";
  showReviewIdentity(e);showInvestigation(e);
  $("closureForm").reset();
  $("reviewError").textContent="";$("note").value="";
  $("reviewDialog").showModal();
  try {
    const items=await api("batches/"+selected+"/payments?orderRef="+encodeURIComponent(e.orderRef));
    if(reviewing!==e)return;
    const evidence=items.map(p=>{const line=node("p","");line.append(node("span",p.bankRef),node("span","¥"+money(p.amountCents)));return line;});
    $("evidence").replaceChildren(...evidence);
    if(!items.length) $("evidence").append(node("p","该订单没有银行流水"));
    if(e.note) $("evidence").append(node("p",decisions[e.decision]+" · "+e.note));
  }catch(error){if(reviewing===e) $("reviewError").textContent=error.message;}
}
$("reviewDialog").onclose=()=>{reviewing=null;};
const displayTime=value=>new Date(value).toLocaleString("zh-CN",{hour12:false});
function showInvestigation(entry) {
  const item=investigations.get(entry.issueId), personal=identity?.mode==="TOKEN" && identity.canApprove;
  $("investigationPanel").hidden=!item;
  if (!item) return;
  $("investigationState").textContent={WAITING:"待接单",CLAIMED:"调查中",CLOSED:"已结案"}[item.state];
  $("investigationOwner").textContent=item.assignee
    ? "经办人 · "+item.assignee+"　受理于 "+displayTime(item.claimedAt)
    : personal ? "受理后将以「"+identity.reviewer+"」身份跟进此单。" : "启用个人审批身份后可受理此单。";
  $("claimInvestigation").hidden=item.state!=="WAITING" || !personal;
  $("closureForm").hidden=item.state!=="CLAIMED" || !personal || item.assignee!==identity.reviewer;
  $("investigationResult").hidden=item.state!=="CLOSED";
  if (item.state==="CLOSED") {
    $("closedRef").textContent=item.evidenceRef;
    $("closedNote").textContent=item.note;
    $("closedTime").textContent="结案于 "+displayTime(item.closedAt);
  }
}
async function submitInvestigation(button,action,payload) {
  const entry=reviewing;
  button.disabled=true; $("reviewError").textContent="";
  try {
    const request=send(payload);
    request.headers.Authorization="Bearer "+activeToken; request.redirect="error";
    await api("issues/"+entry.issueId+"/investigation/"+action,request);
    await refresh();
    if (reviewing===entry) showInvestigation(entry);
  } catch(error) {
    if (error.status===401) setIdentity({mode:"TOKEN",reviewer:null,canApprove:false},null);
    if (error.status===403 || error.status===409) await refresh();
    if (reviewing===entry) {showInvestigation(entry);$("reviewError").textContent=error.message;}
  } finally {button.disabled=false;}
}
$("claimInvestigation").onclick=e=>submitInvestigation(e.currentTarget,"claim",{});
$("closureForm").onsubmit=e=>{
  e.preventDefault();
  submitInvestigation(e.submitter,"close",{evidenceRef:$("evidenceRef").value.trim(),note:$("closureNote").value.trim()});
};
$("reviewForm").onsubmit=async e=>{
  e.preventDefault();
  const buttons=[...$("reviewForm").querySelectorAll("button")];buttons.forEach(b=>b.disabled=true);
  try {
    const request=send({action:e.submitter.value,note:$("note").value.trim()});
    if (activeToken) request.headers.Authorization="Bearer "+activeToken;
    request.redirect="error";
    await api("issues/"+reviewing.issueId+"/decision",request);
    $("reviewDialog").close();await refresh();
  }catch(error){
    if (error.status===401) setIdentity({mode:"TOKEN",reviewer:null,canApprove:false},null);
    $("reviewError").textContent=error.message;
  }finally{buttons.forEach(b=>b.disabled=false);}
};
function renderCross() {
  const {batch,run,cross}=detail;
  $("crossDay").hidden=!batch.merchant || run?.stage!=="DONE";
  if ($("crossDay").hidden) return;
  $("crossScope").textContent=batch.merchant+" / "+batch.channel+" · 业务日 "+batch.businessDate;
  const rows=[...cross.candidates,...cross.confirmed].map(item=>{
    const row=node("div","","cross-row"), first=node("div",""), evidence=node("div","");
    first.append(node("b",item.orderRef),node("small",item.orderDate+" 订单 → "+item.paymentDate+" 到账"));
    evidence.append(node("b",item.bankRef),node("small","银行凭证"));
    const state=node("span",item.id ? "已核销" : "待核销",item.id ? "tag" : "tag warn");
    const action=node("button",item.id ? "查看核销" : "查看凭证");
    action.onclick=()=>openCross(item);
    row.append(first,evidence,node("strong","¥"+money(item.amountCents)),state,action);
    return row;
  });
  if (!rows.length) rows.push(node("p","当前没有唯一跨日候选或已核销记录。","cross-sub"));
  $("crossRows").replaceChildren(...rows);
}
function showCrossAccess() {
  const canConfirm=!crossItem.id && identity?.mode==="TOKEN" && identity.canApprove;
  $("crossForm").hidden=!canConfirm;
  $("crossAccess").textContent=crossItem.id
    ? "核销人 · "+crossItem.confirmedBy+" · "+new Date(crossItem.confirmedAt).toLocaleString("zh-CN",{hour12:false})+"　"+crossItem.note
    : canConfirm ? "核销人 · "+identity.reviewer
    : identity?.mode==="DEMO" ? "确认核销需要服务端配置个人审批令牌。" : "请先启用个人审批身份，再确认核销。";
}
function openCross(item) {
  crossItem=item;
  const lines=[["结算范围",item.merchant+" / "+item.channel],["订单业务日",item.orderDate+" · "+item.orderRef],
    ["银行到账日",item.paymentDate+" · "+item.bankRef],["双方金额","¥"+money(item.amountCents)]];
  $("crossEvidence").replaceChildren(...lines.map(([label,value])=>{
    const p=node("p","");p.append(node("small",label),node("strong",value));return p;
  }));
  $("crossError").textContent="";$("crossNote").value="";showCrossAccess();$("crossDialog").showModal();
}
$("crossDialog").onclose=()=>{crossItem=null;};
$("crossRefresh").onclick=()=>refresh();
$("crossForm").onsubmit=async e=>{
  e.preventDefault();
  const btn=e.submitter;btn.disabled=true;
  try {
    const request=send({orderIssueId:crossItem.orderIssueId,paymentIssueId:crossItem.paymentIssueId,note:$("crossNote").value.trim()});
    request.headers.Authorization="Bearer "+activeToken;request.redirect="error";
    await api("cross-day/confirm",request);$("crossDialog").close();await refresh();
  } catch(error) {
    if (error.status===401) setIdentity({mode:"TOKEN",reviewer:null,canApprove:false},null);
    if (error.status===409) { $("crossForm").hidden=true; await refresh(); }
    $("crossError").textContent=error.message;
  } finally {btn.disabled=false;}
};
api("reviewer",{cache:"no-store"}).then(current=>setIdentity(current,null)).catch(showError);
list(location.hash.slice(1)).catch(showError);

