"use strict";

let analyticsRequest = 0;
function filters() {
  const params = new URLSearchParams();
  for (const [key, value] of new FormData($("analytics-filter"))) {
    if (value.trim()) params.set(key, value.trim());
  }
  return params.toString();
}

const hoursFormat = new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 3});
const hours = value => value == null ? "—" : hoursFormat.format(value);
function analysisCells(key, group) {
  return [key, group.shipped, group.delivered, group.in_transit, percent(group.on_time, group.delivered),
          hours(group.median_hours), hours(group.p95_hours)];
}

async function loadAnalytics() {
  const number = ++analyticsRequest;
  const query = filters();
  const suffix = query ? "?" + query : "";
  const link = $("export-analytics");
  link.removeAttribute("href");
  try {
    const data = await api("analytics" + suffix);
    if (number !== analyticsRequest) return;
    const total = data.total;
    $("bi-shipped").textContent = fmt(total.shipped);
    $("bi-delivered").textContent = "已签收 " + fmt(total.delivered) + " 件";
    $("bi-rate").textContent = percent(total.on_time, total.delivered);
    $("bi-median").textContent = hours(total.median_hours);
    $("bi-p95").textContent = hours(total.p95_hours);
    if (!query) {
      $("stations-list").replaceChildren(...data.by_station.map(row => new Option(row.station)));
    }
    const stationRows = data.by_station.map(row => {
      const button = node("button", row.station, "minor");
      button.type = "button";
      button.onclick = () => {
        $("analytics-filter").elements.station.value = row.station;
        loadAnalytics();
      };
      return analysisCells(button, row);
    });
    drawTable("bi-stations", stationRows, "此范围内没有发运记录。");
    drawTable("bi-days", data.by_day.map(row => analysisCells(row.day, row)), "此范围内没有发运记录。");
    link.href = "/api/analytics.csv" + suffix;
    message("analytics-error", "");
  } catch (error) {
    if (number !== analyticsRequest) return;
    for (const id of ["bi-shipped", "bi-delivered", "bi-rate", "bi-median", "bi-p95"]) $(id).textContent = "—";
    drawTable("bi-stations", [], "等待有效查询");
    drawTable("bi-days", [], "等待有效查询");
    message("analytics-error", error.message);
  }
}

$("analytics-filter").onsubmit = event => {
  event.preventDefault();
  loadAnalytics();
};
$("analytics-filter").onreset = event => {
  event.preventDefault();
  for (const field of ["start", "end", "station"]) event.target.elements[field].value = "";
  loadAnalytics();
};

let exampleChunk, nextChunk, streamRequest = 0;
async function loadStreams() {
  const number = ++streamRequest;
  const data = await api("streams");
  if (number !== streamRequest) return;
  exampleChunk = data.example;
  nextChunk = data.continuation;
  drawTable("stream-sources", data.sources.map(row =>
    [row.source, row.next_offset, row.chunk_count, batchLink(row.last_batch_id)]), "还没有已提交的数据源。");
  drawTable("stream-chunks", data.recent_chunks.map(row =>
    [row.source, row.offset, row.next_offset, row.event_count, batchLink(row.batch_id)]), "还没有分段记录。");
}

async function fillChunk(continuation) {
  if (!exampleChunk || !nextChunk) await loadStreams();
  const chunk = continuation ? nextChunk : exampleChunk;
  if (!chunk) return;
  const fields = $("stream-submit").elements;
  fields.source.value = chunk.source;
  fields.offset.value = chunk.offset;
  fields.events.value = JSON.stringify(chunk.events, null, 2);
  message("stream-result", "");
  message("stream-error", "");
}
$("chunk-first").onclick = () => fillChunk(false).catch(fail);
$("chunk-next").onclick = () => fillChunk(true).catch(fail);
$("stream-submit").onsubmit = async event => {
  event.preventDefault();
  const fields = event.target.elements;
  const button = event.submitter;
  button.disabled = true;
  message("stream-result", "");
  message("stream-error", "");
  try {
    let events;
    try {
      events = JSON.parse(fields.events.value);
    } catch {
      throw Error("请输入有效的 JSON 事件数组。");
    }
    const path = "streams/" + encodeURIComponent(fields.source.value.trim()) + "/chunks";
    const result = await api(path, {offset: Number(fields.offset.value), events});
    const status = result.replayed ? "已重放原分段" : "分段已提交";
    message("stream-result", status + "，本段结束偏移 " + result.next_offset + "，关联批次 " + result.batch_id + "。");
    await loadStreams();
  } catch (error) {
    message("stream-error", error.message);
    if (error.status === 409) await loadStreams().catch(fail);
  } finally {
    button.disabled = false;
  }
};
