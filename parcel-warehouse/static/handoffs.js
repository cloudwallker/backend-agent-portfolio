"use strict";

const factLabels = {unknown:"无有效发运", in_transit:"在途", on_time:"准点签收", late:"逾期签收"};
const actionLabels = {create:"建单", transfer:"转交", close:"结案", reopen:"重新打开"};
let caseSource, caseTeams = [], caseGeneration = 0;

function prepareCase(source, parcel) {
  return prepareHandoff("handoffs", {investigation_id:source, parcel_id:parcel});
}
async function prepareHandoff(path, body) {
  if (!caseTeams.length) caseTeams = (await api("handoffs")).teams;
  caseSource = {path,body};
  $("case-parcel").textContent = body.parcel_id + " · 已有工单将直接打开。";
  $("case-team").replaceChildren(...caseTeams.map(team => new Option(team, team)));
  message("case-create-error", "");
  $("case-dialog").showModal();
}
$("cancel-case").onclick = () => $("case-dialog").close();
$("case-create").onsubmit = async event => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    const entry = await api(caseSource.path, {...caseSource.body, team:$("case-team").value});
    $("case-dialog").close();
    location.hash = "handoffs/" + entry.id;
  } catch (error) { message("case-create-error", error.message); }
  finally { button.disabled = false; }
};

function showCase(entry) {
  const link = node("a", "查看来源诊断");
  link.href = "#diagnostics/" + encodeURIComponent(entry.investigation_id);
  const status = entry.status === "open" ? "待处理" : "已结案";
  const current = node("p", "当前履约 · " + factLabels[entry.current_state], "case-fact");
  if (entry.delivered_at) current.append(node("small", "签收 " + localTime(entry.delivered_at)));
  const history = node("ol", null, "case-history");
  for (const change of entry.history) {
    const line = node("li");
    line.append(node("strong", actionLabels[change.action] + " · " + change.team),
                node("small", localTime(change.recorded_at)));
    if (change.note) line.append(node("p", change.note));
    history.append(line);
  }
  const form = node("form", null, "case-actions");
  const note = node("textarea");
  note.required = true;
  note.maxLength = 300;
  note.rows = 2;
  const noteLabel = node("label", "处理意见");
  noteLabel.append(note);
  form.append(noteLabel);
  const controls = node("div", null, "inline-actions");
  const team = node("select");
  team.setAttribute("aria-label", "转入班组");
  team.append(...caseTeams.filter(name => name !== entry.team).map(name => new Option(name, name)));
  const actions = entry.status === "open" ? ["transfer","close"] : ["reopen"];
  if (entry.status === "open") controls.append(team);
  for (const action of actions) {
    const button = node("button", actionLabels[action], action === "close" ? "dark" : "");
    button.value = action;
    button.type = "submit";
    controls.append(button);
  }
  const feedback = node("p", null, "inline-error");
  feedback.setAttribute("role","alert");
  feedback.hidden = true;
  form.append(controls, feedback);
  form.onsubmit = async event => {
    event.preventDefault();
    const button = event.submitter;
    const payload = {action:button.value, version:entry.version, note:note.value};
    if (payload.action === "transfer") payload.team = team.value;
    const buttons = [...controls.querySelectorAll("button")];
    buttons.forEach(b => b.disabled = true);
    try {
      await api("handoffs/" + entry.id + "/actions", payload);
      await loadHandoffs(entry.id);
    } catch (error) {
      if (error.status === 409) {
        await loadHandoffs(entry.id).catch(fail);
        message("error", error.message);
      } else {
        feedback.textContent = error.message;
        feedback.hidden = false;
      }
    } finally { buttons.forEach(b => b.disabled = false); }
  };
  $("case-detail").replaceChildren(node("h3",entry.parcel_id),
    node("p",status + " · " + entry.team + " · 工单 #" + entry.id),
    current, node("p",entry.source_day + " 诊断 · " + entry.finding), link,
    node("h3","交接沿革"), history, form);
}

async function loadHandoffs(id) {
  const generation = ++caseGeneration;
  const valid = () => generation === caseGeneration && location.hash.startsWith("#handoffs");
  if (!valid()) return;
  $("case-detail").replaceChildren(node("p","正在读取工单…","empty"));
  $("case-list").replaceChildren(node("p","正在读取班组队列…","empty"));
  let detail = id ? await api("handoffs/" + encodeURIComponent(id)) : null;
  if (!valid()) return;
  const status = detail ? detail.status : $("case-filter").value;
  const {teams,cases} = await api("handoffs?status=" + status);
  if (!valid()) return;
  caseTeams = teams;
  $("case-filter").value = status;
  if (!detail && cases.length) detail = await api("handoffs/" + cases[0].id);
  if (!valid()) return;
  const items = cases.map(row => {
    const button = node("button", row.parcel_id, "history-item");
    button.type = "button";
    button.setAttribute("aria-pressed",String(row.id === detail?.id));
    button.append(node("small", row.team + " · " + factLabels[row.current_state]));
    button.onclick = () => { location.hash = "handoffs/" + row.id; };
    return button;
  });
  $("case-list").replaceChildren(...(items.length ? items : [node("p","当前状态没有工单。","empty")]));
  if (detail) showCase(detail);
  else $("case-detail").replaceChildren(node("p","从诊断记录展开异常运单，点「交接」建立工单。","empty"));
}
$("case-filter").onchange = () => {
  if (location.hash !== "#handoffs") location.hash = "handoffs";
  else loadHandoffs().catch(fail);
};
