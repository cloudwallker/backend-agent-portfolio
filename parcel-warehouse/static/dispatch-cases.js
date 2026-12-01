"use strict";
let casePage = 1, caseRequest = 0;

async function showDispatchCase(id) {
  const item = await api("dispatch-cases/" + id);
  const origin = item.origin;
  const evidence = item.original_row;
  $("dispatch-case-title").textContent = "工单 #" + id + " · " + item.parcel_id;
  $("dispatch-case-proof").replaceChildren(
    node("p", origin.station + " · " + origin.day + " · " + item.team),
    node("h3", "建单依据 · " + dispatchLabels[item.issue]),
    node("p", "快照 #" + origin.id + " · V" + origin.version + " · " + origin.filename +
      (evidence.plan_row ? " 第 " + evidence.plan_row + " 行" : " · 计划外")),
    node("p", evidence.scan ? evidence.scan.station + " · " + evidence.scan.filename + " 第 " +
      evidence.scan.row_number + " 行 · " + evidence.scan.event_id : "原快照没有当日发运扫描"));
  $("dispatch-case-dialog").showModal();
}
async function refreshDispatchCases(page) {
  const serial = ++caseRequest;
  const snapshot = dispatchResult;
  casePage = page;
  $("dispatch-open-cases").disabled = !snapshot || snapshot.counts.local === snapshot.rows.length;
  message("dispatch-work-message", "");
  if (!snapshot) {
    drawTable("dispatch-case-rows", [], "选择交接快照可查看该站点日的工单。");
    $("dispatch-case-count").textContent = "";
    $("dispatch-case-prev").disabled = $("dispatch-case-next").disabled = true;
    return;
  }
  const data = await api("manifest-checks/" + snapshot.id + "/cases?page=" + page);
  if (serial !== caseRequest) return;
  drawTable("dispatch-case-rows", data.cases.map(item => [
    dispatchButton(item.parcel_id, () => showDispatchCase(item.id)),
    dispatchLabels[item.issue], item.team, "快照 #" + item.origin_check
  ]), "暂无工单。");
  $("dispatch-case-count").textContent = snapshot.station + " · " + snapshot.day + " · " + data.total + " 张";
  $("dispatch-case-prev").disabled = page <= 1;
  $("dispatch-case-next").disabled = page * 25 >= data.total;
}
$("dispatch-open-cases").onclick = async () => {
  const snapshot = dispatchResult;
  if (!snapshot) return;
  $("dispatch-open-cases").disabled = true;
  try {
    const result = await api("manifest-checks/" + snapshot.id + "/cases", {});
    if (snapshot !== dispatchResult) return;
    await refreshDispatchCases(1);
    if (snapshot === dispatchResult) message("dispatch-work-message", "快照差异已关联 " + result.case_ids.length + " 张工单。");
  } catch (error) {
    if (snapshot === dispatchResult) message("dispatch-work-message", error.message);
  } finally {
    if (snapshot === dispatchResult) $("dispatch-open-cases").disabled = false;
  }
};
$("dispatch-case-prev").onclick = () => refreshDispatchCases(casePage - 1).catch(fail);
$("dispatch-case-next").onclick = () => refreshDispatchCases(casePage + 1).catch(fail);
$("dispatch-case-close").onclick = () => $("dispatch-case-dialog").close();

