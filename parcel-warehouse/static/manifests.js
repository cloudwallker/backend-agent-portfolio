"use strict";
const dispatchLabels = {local: "本站已扫", other_station: "异站已扫", missing: "当日缺扫", unexpected: "计划外"};
let dispatchPlans = [], dispatchResult = null, dispatchPage = 0, dispatchRequest = 0;
const dispatchSize = 25;

function currentPlan() {
  return dispatchPlans.find(p => p.id === Number($("manifest-pick").value));
}
function planVersion(station, day) {
  return dispatchPlans.find(p => p.station === station && p.day === day)?.version || 0;
}
function dispatchButton(label, action) {
  const button = node("button",label,"minor");
  button.type = "button";
  button.onclick = () => action().catch(fail);
  return button;
}
async function sourceLine(planId, row) {
  const plan = await api("manifests/" + planId);
  const entry = plan.lines.find(line => line.row_number === row);
  $("manifest-line-body").replaceChildren(node("h3",plan.filename),
    node("p",plan.station + " · " + plan.day + " · V" + plan.version),
    node("p","第 " + entry.row_number + " 行 · parcel_id"), node("code", entry.parcel_id));
  $("manifest-line").showModal();
}
function renderDispatchRows() {
  const rows = (dispatchResult?.rows || []).filter(row => $("manifest-filter").value === "all" || row.status !== "local");
  const start = dispatchPage * dispatchSize;
  drawTable("manifest-rows",rows.slice(start,start + dispatchSize).map(row => {
    const plan = row.plan_row ? dispatchButton("清单行 " + row.plan_row,
      () => sourceLine(dispatchResult.manifest_id,row.plan_row)) : "未列入";
    const scan = row.scan ? batchLink(row.scan.batch_id,row.scan) : "无当日发运扫描";
    return [row.parcel_id, node("span",dispatchLabels[row.status],"dispatch-state " + row.status),
      plan, row.scan?.station || "—", scan];
  }), dispatchResult ? "没有符合条件的运单。" : "选择清单并核对，或载入交班样例。");
  $("manifest-range").textContent = rows.length ? (start + 1) + "–" + Math.min(start + dispatchSize,rows.length) + " / " + rows.length + " 件" : "0 件";
  $("manifest-prev").disabled = dispatchPage === 0;
  $("manifest-next").disabled = start + dispatchSize >= rows.length;
}
function showDispatch(snapshot) {
  dispatchResult = snapshot;
  dispatchPage = 0;
  const summary = $("manifest-summary");
  summary.replaceChildren();
  $("manifest-stamp").textContent = "";
  if (snapshot) {
    const c = snapshot.counts;
    for (const [label,value] of [["计划内本站 / 应发",c.local + " / " + c.planned],["异站已扫",c.other_station],["当日缺扫",c.missing],["计划外",c.unexpected]]) {
      const card = node("div");
      card.append(node("small",label),node("strong",value));
      summary.append(card);
    }
    $("manifest-stamp").textContent = "快照 #" + snapshot.id + " · " + snapshot.filename + " · " + localTime(snapshot.created_at);
  } else {
    summary.append(node("p",currentPlan() ? "此版本尚无交接快照。" : "尚未导入应发清单。","empty"));
  }
  renderDispatchRows();
  refreshDispatchCases(1).catch(fail);
}
async function loadDispatchHistory(id) {
  const request = ++dispatchRequest;
  const plan = currentPlan();
  showDispatch(null);
  const box = $("manifest-history");
  box.replaceChildren();
  $("manifest-freeze").disabled = !plan || plan.version !== planVersion(plan.station,plan.day);
  $("manifest-late").hidden = !plan || plan.station !== "南城集货站" || plan.day !== "2026-11-07" || $("manifest-freeze").disabled;
  if (!plan) return;
  const data = await api("manifests/" + plan.id + "/checks");
  if (request !== dispatchRequest) return;
  for (const item of data.checks) {
    const b = dispatchButton("快照 #" + item.id + " · " + localTime(item.created_at) + " · 本站 " + item.counts.local + "/" + item.counts.planned, async () => {
      const click = ++dispatchRequest;
      const record = await api("manifest-checks/" + item.id);
      if (click === dispatchRequest) showDispatch(record);
    });
    box.append(b);
  }
  const key = id || data.checks[0]?.id;
  if (key) {
    const record = await api("manifest-checks/" + key);
    if (record.manifest_id !== plan.id) throw Error("该交接快照不属于所选清单。");
    if (request === dispatchRequest) showDispatch(record);
  }
}
async function loadManifests(selectedId, checkId) {
  const request = ++dispatchRequest;
  const old = selectedId || currentPlan()?.id;
  const data = await api("manifests");
  if (request !== dispatchRequest) return;
  dispatchPlans = data.manifests;
  const pick = $("manifest-pick");
  pick.replaceChildren(...dispatchPlans.map(plan => new Option(plan.station + " · " + plan.day + " · V" + plan.version,plan.id)));
  if (dispatchPlans.some(p => p.id === old)) pick.value = old;
  await loadDispatchHistory(checkId);
}
async function freezeDispatch(id) {
  const snapshot = await api("manifests/" + id + "/checks",{});
  await loadManifests(id,snapshot.id);
}
function dispatchAction(id, action) {
  const button = $(id);
  button.onclick = async () => {
    button.disabled = true;
    message("manifest-error","");
    try { await action(); } catch (err) { message("manifest-error",err.message); }
    finally {
      if (id === "manifest-freeze") {
        const p = currentPlan();
        button.disabled = !p || p.version !== planVersion(p.station,p.day);
      } else button.disabled = false;
    }
  };
}
$("manifest-pick").onchange = () => loadDispatchHistory().catch(fail);
$("manifest-filter").onchange = () => { dispatchPage = 0; renderDispatchRows(); };
$("manifest-prev").onclick = () => { dispatchPage--; renderDispatchRows(); };
$("manifest-next").onclick = () => { dispatchPage++; renderDispatchRows(); };
$("manifest-line-close").onclick = () => $("manifest-line").close();
dispatchAction("manifest-freeze",() => freezeDispatch(currentPlan().id));
dispatchAction("manifest-example",async () => {
  const s = (await api("samples")).manifest;
  await api("manifests",{station:s.station,day:s.day,filename:s.filename,csv:s.csv,expected_version:0});
  await api("imports",{filename:"dispatch-scans.csv",csv:s.scans_csv});
  const plans = (await api("manifests")).manifests;
  const plan = plans.find(p => p.station === s.station && p.day === s.day);
  await freezeDispatch(plan.id);
});
dispatchAction("manifest-late",async () => {
  const id = currentPlan().id;
  const s = (await api("samples")).manifest;
  await api("imports",{filename:"dispatch-backfill-F.csv",csv:s.late_csv});
  await freezeDispatch(id);
});
function showExpectedVersion() {
  const v = planVersion($("manifest-station").value.trim(),$("manifest-day").value);
  $("manifest-base").textContent = v ? "当前为 V" + v + "，提交完整清单可生成更正版。" : "该站点日将建立首版清单。";
}
$("manifest-open").onclick = () => {
  const p = currentPlan();
  $("manifest-form").reset();
  $("manifest-station").value = p?.station || "";
  $("manifest-day").value = p?.day || "";
  message("manifest-dialog-error","");
  showExpectedVersion();
  $("manifest-dialog").showModal();
};
$("manifest-station").oninput = showExpectedVersion;
$("manifest-day").oninput = showExpectedVersion;
$("manifest-close").onclick = () => $("manifest-dialog").close();
$("manifest-file").onchange = async event => {
  const file = event.target.files[0];
  if (file) { $("manifest-csv").value = await file.text(); $("manifest-filename").value = file.name; }
};
$("manifest-form").onsubmit = async event => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  const station = $("manifest-station").value.trim(), day = $("manifest-day").value;
  try {
    const plan = await api("manifests",{station,day,filename:$("manifest-filename").value,
      csv:$("manifest-csv").value,expected_version:planVersion(station,day)});
    await loadManifests(plan.id);
    $("manifest-dialog").close();
  } catch (err) {
    if (err.status === 409) { await loadManifests(); showExpectedVersion(); }
    message("manifest-dialog-error",err.message);
  } finally { button.disabled = false; }
};
