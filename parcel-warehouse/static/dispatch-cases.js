"use strict";
let casePage = 1, caseRequest = 0;
let caseReview = null;

async function showDispatchCase(id, snapshot = dispatchResult, fromQueue = false) {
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
  const review = $("dispatch-case-review");
  review.reset();
  message("dispatch-review-error", "");
  review.hidden = Boolean(item.resolution);
  const receipt = $("dispatch-receipt");
  receipt.hidden = !item.resolution;
  receipt.replaceChildren();
  caseReview = {id, snapshot, fromQueue};
  if (item.resolution) {
    const proof = item.resolution;
    const row = proof.review_row;
    const outcomes = {matched_local: "本站发运匹配", removed_from_plan: "更正清单移除",
      reassigned_first_shipment: "首发归属更正"};
    let source;
    if (proof.outcome === "reassigned_first_shipment") {
      source = "更早的首发扫描 · " + row.scan.local_day + " · " + row.scan.station +
        " · " + row.scan.filename + " 第 " + row.scan.row_number + " 行 · " + row.scan.event_id;
    } else if (row) {
      source = "清单第 " + row.plan_row + " 行 · " + row.scan.filename + " 第 " + row.scan.row_number + " 行 · " + row.scan.event_id;
    } else {
      source = "上游完整更正版已移除本件，本站当日也未出现计划外发运。";
    }
    receipt.append(node("h3", "已办结 · " + outcomes[proof.outcome]),
      node("p", "快照 #" + proof.check_id + " · V" + proof.snapshot.version + " · " + proof.snapshot.filename),
      node("p", source), node("p", proof.reviewer + " · " + localTime(proof.reviewed_at)), node("p", proof.note));
  } else {
    const snap = caseReview.snapshot;
    const row = snap.rows.find(r => r.parcel_id === item.parcel_id);
    $("dispatch-review-source").textContent = "选定快照 #" + snap.id + " · V" + snap.version + " · " +
      snap.filename + " · " + (row ? dispatchLabels[row.status] : "未列入该版清单，也未计入本站当日首发");
  }
  if (!$("dispatch-case-dialog").open) $("dispatch-case-dialog").showModal();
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
  const data = await api("manifest-checks/" + snapshot.id + "/cases?page=" + page + "&state=" + $("dispatch-case-state").value);
  if (serial !== caseRequest) return;
  if (!data.cases.length && page > 1) return refreshDispatchCases(Math.max(1, Math.ceil(data.total / 25)));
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
$("dispatch-case-state").onchange = () => refreshDispatchCases(1).catch(fail);
$("dispatch-case-review").onsubmit = async event => {
  event.preventDefault();
  const {id, snapshot, fromQueue} = caseReview;
  const button = event.submitter;
  button.disabled = true;
  try {
    await api("dispatch-cases/" + id + "/resolution", {check_id: snapshot.id,
      reviewer: $("dispatch-reviewer").value, note: $("dispatch-review-note").value});
    await showDispatchCase(id, snapshot, fromQueue);
    if (fromQueue) await refreshShiftQueue();
    else await refreshDispatchCases(casePage);
  } catch (error) {
    message("dispatch-review-error", error.message);
  } finally { button.disabled = false; }
};

