"use strict";
let shiftVersion = 0;
let shiftCursors = [null], shiftNext = null;

function fillShiftOptions(id, values) {
  const select = $(id), selected = select.value;
  select.replaceChildren(...values.map(value => new Option(value, value)));
  if (values.includes(selected)) select.value = selected;
}
async function loadShiftQueue() {
  const generation = ++shiftVersion;
  const scopes = await api("dispatch-case-scopes");
  if (generation !== shiftVersion || location.hash !== "#shifts") return;
  fillShiftOptions("shift-station", scopes.stations);
  fillShiftOptions("shift-team", scopes.teams);
  if (!$("shift-day").value) $("shift-day").value = scopes.business_day;
  await refreshShiftQueue();
}
async function refreshShiftQueue(cursors = [null]) {
  const generation = ++shiftVersion;
  $("shift-prev").disabled = $("shift-next").disabled = true;
  if (!$("shift-station").value || !$("shift-filters").checkValidity()) {
    drawTable("shift-rows", [], $("shift-station").value ? "请检查筛选条件。" : "尚无站点清单，可从发运交班导入。");
    $("shift-count").textContent = $("shift-page").textContent = "";
    return;
  }
  const query = new URLSearchParams({station: $("shift-station").value, team: $("shift-team").value,
    as_of: $("shift-day").value, min_days: $("shift-min").value});
  const cursor = cursors[cursors.length - 1];
  if (cursor) query.set("cursor", cursor);
  drawTable("shift-rows", [], "正在查询该班组的工单…");
  $("shift-count").textContent = $("shift-page").textContent = "";
  const data = await api("dispatch-case-backlog?" + query);
  if (generation !== shiftVersion || location.hash !== "#shifts") return;
  if (!data.cases.length && cursors.length > 1) return refreshShiftQueue();
  drawTable("shift-rows", data.cases.map(item => {
    const link = node("a", "快照 #" + item.origin_check);
    link.href = "#manifests/" + item.origin_manifest + "/" + item.origin_check;
    const inspect = dispatchButton("按最新清单复核", async () => {
      inspect.disabled = true;
      try {
        const latest = await api("dispatch-cases/" + item.id + "/checks", {});
        if (generation === shiftVersion && location.hash === "#shifts") await showDispatchCase(item.id, latest, true);
      } finally { inspect.disabled = false; }
    });
    return [item.day, item.age_days + " 天", item.parcel_id,
      node("span", dispatchLabels[item.issue], "dispatch-state " + item.issue), link, inspect];
  }), "该班组在所选范围内没有待核对工单。");
  shiftCursors = cursors;
  shiftNext = data.next_cursor;
  $("shift-count").textContent = data.total + " 张待办";
  $("shift-page").textContent = "第 " + cursors.length + " 页 · 每页最多 25 张";
  $("shift-prev").disabled = cursors.length === 1;
  $("shift-next").disabled = !shiftNext;
}
$("shift-filters").onsubmit = event => { event.preventDefault(); refreshShiftQueue().catch(fail); };
$("shift-filters").onchange = () => refreshShiftQueue().catch(fail);
$("shift-prev").onclick = () => refreshShiftQueue(shiftCursors.slice(0, -1)).catch(fail);
$("shift-next").onclick = () => refreshShiftQueue([...shiftCursors, shiftNext]).catch(fail);

