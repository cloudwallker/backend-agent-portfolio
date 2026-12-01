"use strict";
const $ = id => document.getElementById(id);
const pages = {
  overview: ["履约总览", "按发运日追踪签收进度、准点表现和异常运单。"],
  ingest: ["数据接入", "核对扫描事件的导入结果、受影响分区与质量隔离记录。"],
  analytics: ["履约分析", "按发运日期和站点比较准点率、签收耗时及每日趋势。"],
  streams: ["事件流", "按偏移提交扫描事件，查看断点续传和重复提交的处理结果。"],
  diagnostics: ["诊断记录", "回看规则 Agent 在运行当时读取的指标、运单与扫描证据。"],
  handoffs: ["异常交接", "按负责班组跟进异常运单，对照最新签收状态和交接记录。"],
  manifests: ["发运交班", "逐件核对整站当天的应发清单和发运扫描，留存当班发现的差异与凭证。"],
  shifts: ["班组待办", "查看当前仍待核对的发运差异。按原业务日从早到晚排序，滞留天数从该日算到所选截止日。"],
  followups: ["签收催办", "先处理逾期最久的运单，再查看临近承诺时刻的未签收件。"]
};
const kinds = {SHIPPED: "发运", ARRIVED: "到站", DELIVERED: "签收"};
let historyRows = [];
let viewGeneration = 0;

function node(tag, text, cls) {
  const item = document.createElement(tag);
  if (text != null) item.textContent = text;
  if (cls) item.className = cls;
  return item;
}
function message(id, value) {
  $(id).textContent = value || "";
  $(id).hidden = !value;
}
async function api(path, payload) {
  const options = payload === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)
  };
  const response = await fetch("/api/" + path, options);
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const expected = Number.isSafeInteger(data.expected_offset) ? " 当前需要偏移 " + data.expected_offset + "。" : "";
    const error = Error((data.error || data.message || "请求未完成，HTTP " + response.status) + expected);
    error.status = response.status;
    throw error;
  }
  return response.json();
}
const fmt = n => Number(n).toLocaleString("zh-CN");
function percent(onTime, delivered) {
  if (!delivered) return "—";
  const tenths = Math.round((1000 * onTime) / delivered);
  return (tenths / 10).toFixed(1) + "%";
}
function localTime(stamp) {
  const when = new Date(stamp);
  return isNaN(when.getTime()) ? String(stamp) : when.toLocaleString("zh-CN", {timeZone: "Asia/Shanghai", hour12: false});
}
function drawTable(id, values, empty) {
  const rows = values.map(cells => {
    const tr = node("tr");
    tr.append(...cells.map(value => {
      if (!(value instanceof HTMLElement)) return node("td",value);
      const cell = node("td");
      cell.append(value);
      return cell;
    }));
    return tr;
  });
  if (!rows.length) {
    const tr = node("tr");
    const cell = node("td", empty,"empty");
    cell.colSpan = $(id).closest("table").tHead.rows[0].cells.length;
    tr.append(cell);
    rows.push(tr);
  }
  $(id).replaceChildren(...rows);
}
function drawChart(days) {
  const recent = days.slice(0,7).reverse();
  const maximum = Math.max(1,...recent.map(row => row.shipped));
  const bars = recent.map(row => {
    const li = node("li");
    const track = node("div",null,"track");
    track.setAttribute("aria-hidden","true");
    const tip = "准点 " + row.on_time + "，延迟 " + row.late + "，在途 " + row.in_transit;
    li.title = tip;
    li.setAttribute("aria-label", row.day + "：" + tip + "，发运 " + row.shipped);
    for (const [cls,count] of [["on",row.on_time],["late",row.late],["transit",row.in_transit]]) {
      const segment = node("div",null,"segment " + cls);
      segment.style.width = (count/maximum*100) + "%";
      track.append(segment);
    }
    li.append(node("span",row.day), track, node("b",fmt(row.shipped) + " 件"));
    return li;
  });
  $("chart").replaceChildren(...(bars.length ? bars : [node("li","暂无发运数据","empty")]));
}
function drawDashboard(data) {
  const days = [...data.days].sort((a,b) => b.day.localeCompare(a.day));
  const sum = key => days.reduce((v,row) => v + row[key],0);
  $("shipped").textContent = fmt(sum("shipped"));
  $("delivered").textContent = fmt(sum("delivered"));
  $("transit").textContent = "另有 " + fmt(sum("in_transit")) + " 件在途";
  $("rate").textContent = percent(sum("on_time"), sum("eligible"));
  $("rate-detail").textContent = "准点 " + fmt(sum("on_time")) + " / 可核算签收 " + fmt(sum("eligible"));
  $("late").textContent = fmt(sum("late"));
  drawChart(days);
  const partitions = days.map(d => {
    const version = node("button","v" + d.revision,"minor");
    version.setAttribute("aria-label","查看 " + d.day + " 分区版本");
    version.onclick = () => showRevisions(d.day).catch(fail);
    return [d.day,d.shipped,d.delivered,d.late,d.in_transit,percent(d.on_time, d.delivered),version];
  });
  drawTable("partitions",partitions,"暂无分区，请导入发运事件。");
  const selected = $("day").value;
  $("day").replaceChildren(...days.map(d => new Option(d.day,d.day)));
  if (days.some(d => d.day === selected)) $("day").value = selected;
  $("diagnose-form").querySelector("button").disabled = !days.length;
  drawTable("batches",data.batches.map(b => [batchLink(b.id),b.filename,b.accepted,b.late_events,b.duplicates,b.rejected,b.affected_days.join("、") || "—",localTime(b.created_at)]),"暂无导入批次");
  const errors = data.quarantine.map(quarantineRow);
  $("quarantine").replaceChildren(...(errors.length ? errors : [node("p","当前没有隔离记录。","empty")]));
}
function quarantineRow(record) {
  const details = node("details");
  details.append(node("summary","批次 " + record.batch_id + " · 第 " + record.row_number + " 行　" + record.reason),
                 node("pre",JSON.stringify(record.raw,null,2)));
  return details;
}
function batchLink(id, evidence) {
  const label = "批次 " + id + (evidence ? " / 行 " + evidence.row_number : "");
  const button = node("button",label,"minor");
  button.type = "button";
  button.onclick = async () => {
    button.disabled = true;
    try {
      const batch = await api("imports/" + encodeURIComponent(id));
      $("batch-title").textContent = "批次 " + batch.id + " · " + batch.filename;
      const parts = [node("p","导入时间 " + localTime(batch.created_at)),
                     node("p","写入 " + batch.accepted + " 行，重复 " + batch.duplicates + " 行，隔离 " + batch.rejected + " 行。")];
      if (evidence) {
        parts.push(node("h3","引用记录 · 第 " + evidence.row_number + " 行"),
                   node("p",evidence.event_id + " · " + evidence.parcel_id),
                   node("p",[kinds[evidence.kind],evidence.station,localTime(evidence.occurred_at)].join(" · ")));
      }
      parts.push(node("h3","本批质量隔离（" + batch.quarantine.length + "）"));
      parts.push(...batch.quarantine.map(quarantineRow));
      $("batch-body").replaceChildren(...parts);
      $("batch-dialog").showModal();
    } catch(err) { fail(err); } finally { button.disabled = false; }
  };
  return button;
}
$("close-batch").onclick = () => $("batch-dialog").close();
async function showRevisions(day) {
  const data = await api("partitions/" + encodeURIComponent(day));
  $("lineage-title").textContent = day + " · 分区版本";
  $("lineage-body").replaceChildren(...data.revisions.map(r => {
    return node("p","v" + r.revision + " · 批次 " + r.batch_id + "　发运 " + r.shipped + " 件，签收 " + r.delivered + " 件，准点 " + r.on_time + " 件。");
  }));
  $("lineage-dialog").showModal();
}
$("close-lineage").onclick = () => $("lineage-dialog").close();
function renderHistory(activeId) {
  const buttons = historyRows.map(run => {
    const b = node("button",run.day + (run.kind === "followup" ? " · 催办取证" : " · 履约诊断"),"history-item");
    b.type = "button";
    b.setAttribute("aria-pressed",String(activeId === run.id));
    b.append(node("small",localTime(run.created_at)));
    b.onclick = () => { location.hash = "diagnostics/" + encodeURIComponent(run.id); };
    return b;
  });
  $("history").replaceChildren(...(buttons.length ? buttons : [node("p","尚无诊断记录。","empty")]));
}
function renderReport(result) {
  const metrics = result.metrics;
  const parts = [node("h3",result.day + (result.kind === "followup" ? " · 催办取证" : " · 诊断快照")), node("small",localTime(result.created_at)),
                 node("p",result.summary,"report-summary")];
  if (result.kind === "followup") {
    parts.push(node("p","判断时刻（UTC+8）" + localTime(result.reference_at) + " · 承诺签收 " + localTime(result.promised_at)),
               node("p",(result.mode === "reference" ? "指定基准" : "查询时钟") +
                 " · 临期窗口 " + result.window_minutes + " 分钟 · 队列生成 " + localTime(result.generated_at)));
  }
  if (metrics) parts.push(node("p","分区 v" + metrics.revision + "　·　发运 " + metrics.shipped + " 件　·　签收 " + metrics.delivered + " 件　·　准点率 " + percent(metrics.on_time, metrics.delivered)));
  for (const finding of result.findings) {
    const item = node("details",null,"finding");
    item.append(node("summary",finding.title + "　" + fmt(finding.count) + " 件"));
    if (finding.parcel_ids.length) item.append(node("p","关联运单：" + finding.parcel_ids.join("、")));
    for (const parcel of finding.parcel_ids) {
      const handoff = node("button", "交接 " + parcel, "minor");
      handoff.type = "button";
      handoff.onclick = () => prepareCase(result.id, parcel).catch(fail);
      item.append(handoff);
    }
    for (const e of finding.evidence) {
      const event = node("p",[e.parcel_id,e.event_id,kinds[e.kind] || e.kind,e.station,localTime(e.occurred_at)].join(" · ") + "　","event");
      event.append(batchLink(e.batch_id,e));
      item.append(event);
      if (e.promised_at) item.append(node("small","承诺送达 " + localTime(e.promised_at)));
    }
    parts.push(item);
  }
  parts.push(node("h3","工具调用轨迹"));
  const steps = node("ol");
  for (const step of result.trace) {
    const li = node("li");
    li.append(node("code",step.tool),node("div",step.observation));
    steps.append(li);
  }
  $("report-body").replaceChildren(...parts,steps);
}
async function navigate() {
  const version = ++viewGeneration;
  let [page,id,checkId] = location.hash.slice(1).split("/");
  if (!Object.hasOwn(pages,page)) page = "overview";
  for (const name of Object.keys(pages)) $(name).hidden = name !== page;
  document.querySelectorAll("nav a").forEach(a => {
    if (a.hash === "#" + page) a.setAttribute("aria-current","page"); else a.removeAttribute("aria-current");
  });
  [$("title").textContent,$("subtitle").textContent] = pages[page];
  message("error","");
  if (page === "overview" || page === "ingest") {
    const data = await api("dashboard");
    if (version === viewGeneration) drawDashboard(data);
  }
  if (page === "analytics") await loadAnalytics();
  if (page === "streams") await loadStreams();
  if (page === "handoffs") await loadHandoffs(id);
  if (page === "manifests") await loadManifests(Number(id) || undefined, Number(checkId) || undefined);
  if (page === "shifts") await loadShiftQueue();
  if (page === "followups") await refreshFollowups();
  if (page === "diagnostics") {
    const rows = await api("investigations");
    if (version !== viewGeneration) return;
    historyRows = rows;
    const activeId = id || rows[0]?.id;
    renderHistory(activeId);
    if (activeId) {
      const result = await api("investigations/" + encodeURIComponent(activeId));
      if (version === viewGeneration) renderReport(result);
    }
  }
}
const fail = err => message("error",err.message);
window.addEventListener("hashchange",() => navigate().catch(fail));
$("diagnose-form").onsubmit = async event => {
  event.preventDefault();
  const button = event.submitter;
  const selectedDay = $("day").value;
  button.disabled = true;
  message("error","");
  try {
    const run = await api("investigations",{day:selectedDay});
    message("notice","");
    location.hash = "diagnostics/" + encodeURIComponent(run.id);
  } catch(err) { fail(err); } finally { button.disabled = false; }
};
$("open-import").onclick = () => {
  message("import-error","");
  $("import-dialog").showModal();
};
$("close-import").onclick = () => $("import-dialog").close();
for (const type of ["initial","late","stations"]) {
  $("sample-" + type).onclick = async () => {
    try {
      const values = await api("samples");
      $("filename").value = type + "-scans.csv";
      $("csv").value = values[type + "_csv"];
      message("import-error","");
    } catch(err) { message("import-error",err.message); }
  };
}
$("csv-file").onchange = async event => {
  const file = event.target.files[0];
  if (!file) return;
  try {
    if (file.size > 4*1024*1024) throw Error("CSV 文件超过接口的 4 MiB 请求上限。");
    $("csv").value = new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());
    $("filename").value = file.name;
    message("import-error","");
  } catch(err) { message("import-error",err.message); }
};
$("import-form").onsubmit = async event => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    const b = await api("imports",{filename:$("filename").value, csv:$("csv").value});
    const info = b.replayed ? "已载入原批次结果。" : "导入完成。";
    message("notice",info + "写入 " + b.accepted + " 行，重复 " + b.duplicates + " 行，隔离 " + b.rejected + " 行。涉及分区：" + (b.affected_days.join("、") || "无") + "。");
    $("import-dialog").close();
    $("import-form").reset();
    if (location.hash === "#ingest") await navigate();
    else location.hash = "ingest";
  } catch(err) { message("import-error",err.message); } finally { button.disabled = false; }
};
window.addEventListener("DOMContentLoaded", () => {
  navigate().catch(fail);
});
