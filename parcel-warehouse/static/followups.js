"use strict";

const queuePageSize = 5;
let queueGeneration = 0, activeQueue = null, queueOffset = 0;

function utcMicros(stamp) {
  // API timestamps always include six fraction digits. Preserve the three that Date.parse drops.
  return BigInt(Date.parse(stamp))*1000n + BigInt(stamp.slice(-4,-1));
}
function queueBusy() {
  $("queue-prev").disabled = true;
  $("queue-next").disabled = true;
  $("queue-range").textContent = "";
  $("queue-counts").textContent = "";
  $("queue-stamp").textContent = "";
  drawTable("queue-rows", [], "正在读取…");
  message("queue-error","");
}
function queueError(error) {
  activeQueue = null;
  drawTable("queue-rows", [], "请刷新队列。");
  message("queue-error",error.message);
}
async function showQueuePage(queryId, offset, generation) {
  const result = await api("followups/" + queryId + "?offset=" + offset + "&limit=" + queuePageSize);
  if (queueGeneration !== generation || location.hash !== "#followups") return;
  activeQueue = result;
  queueOffset = offset;
  const rows = result.rows.map(row => {
    const delta = utcMicros(result.reference_at)-utcMicros(row.promised_at);
    const minutes = Number((delta < 0n ? -delta : delta)/60000000n);
    const duration = minutes ? minutes.toLocaleString("zh-CN") + " 分钟" : "不足 1 分钟";
    const priority = row.bucket === "overdue" ? "超时 " + duration :
      (row.promised_at === result.reference_at ? "到达承诺时刻" : "距到期 " + duration);
    const badge = node("span", priority, "queue-priority " + row.bucket);
    const scan = node("div",row.last_scan.station);
    scan.append(node("small",kinds[row.last_scan.kind] + " · " + localTime(row.last_scan.occurred_at)));
    const button = node("button","交接 " + row.parcel_id,"minor");
    button.type = "button";
    button.onclick = () => prepareHandoff("followups/" + queryId + "/handoffs",{parcel_id:row.parcel_id}).catch(fail);
    return [row.parcel_id,badge,localTime(row.promised_at),scan,button];
  });
  drawTable("queue-rows",rows,"当前窗口内没有待催办运单。");
  $("queue-counts").textContent = "已超时 " + result.counts.overdue + " 件　·　临期 " + result.counts.due_soon + " 件";
  $("queue-stamp").textContent = (result.mode === "reference" ? "指定基准 " : "查询时刻 ") + localTime(result.reference_at) +
    "　·　临期窗口 " + result.window_minutes + " 分钟";
  $("queue-range").textContent = result.total ? "第 " + (offset+1) + "–" + (offset+rows.length) + " 条，共 " + result.total + " 条" : "共 0 条";
  $("queue-prev").disabled = offset === 0;
  $("queue-next").disabled = result.next_offset == null;
}
async function refreshFollowups() {
  const generation = ++queueGeneration;
  queueBusy();
  const input = {window_minutes:Number($("queue-window").value)};
  const ref = $("queue-reference").value;
  if ($("queue-mode").value === "reference") {
    if (!ref) { queueError(Error("请选择用于判断承诺时限的基准时刻。")); return; }
    input.reference_at = ref + (ref.length === 16 ? ":00" : "") + "+08:00";
  }
  try {
    const snapshot = await api("followups",input);
    if (generation === queueGeneration) await showQueuePage(snapshot.id,0,generation);
  } catch (error) { if (generation === queueGeneration) queueError(error); }
}
async function stepQueue(offset) {
  if (!activeQueue) return;
  const id = activeQueue.id, generation = ++queueGeneration;
  queueBusy();
  try { await showQueuePage(id,offset,generation); }
  catch (error) { if (generation === queueGeneration) queueError(error); }
}
$("queue-prev").onclick = () => stepQueue(Math.max(0,queueOffset-queuePageSize));
$("queue-next").onclick = () => stepQueue(activeQueue.next_offset);
$("queue-form").onsubmit = event => { event.preventDefault(); refreshFollowups(); };
$("queue-mode").onchange = () => {
  const fixed = $("queue-mode").value === "reference";
  $("queue-ref-label").hidden = !fixed;
  $("queue-reference").required = fixed;
};
async function importQueueSample(receipt) {
  const {followup} = await api("samples");
  const result = await api("imports",{filename:receipt ? "followup-receipt.csv":"followup-scans.csv",
                                      csv:receipt ? followup.receipt_csv : followup.scans_csv});
  $("queue-mode").value = "reference";
  $("queue-mode").onchange();
  $("queue-reference").value = followup.reference_at.slice(0,19);
  $("queue-window").value = "30";
  message("notice",result.replayed ? "样例批次已存在。" : "已接纳 " + result.accepted + " 条扫描。");
  await refreshFollowups();
}
$("queue-sample").onclick = () => importQueueSample(false).catch(fail);
$("queue-receipt").onclick = () => importQueueSample(true).catch(fail);
