"use strict";
const $ = id => document.getElementById(id);
const states = {answered:"已有依据", conflict:"条款待核", insufficient:"依据不足", failed:"运行失败"};
const reviewStates = {pending:"待处理", resolved:"已办结"};
const decisions = {guidance:"给出执行意见", request_documents:"要求补充材料"};
let activeRun = null;
let replaySource = "history";
let queuePage = 1;
let queueRequest = 0;
const labels = {search_policy:"检索制度",read_sources:"读取原文",compare_evidence:"核验证据",finish:"保存结论",model_error:"模型错误"};
const el = (name, text, cls) => {
  const node = document.createElement(name);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
};
function error(message) {
  $("error").textContent = message || "";
  $("error").hidden = !message;
}
async function api(path, data) {
  const response = await fetch(path, data ? {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(data)} : {});
  const result = await response.json();
  if (!response.ok && !(result.id && result.status === "failed")) throw Error(result.error || "请求未完成，请重试。");
  return result;
}
function page(name) {
  for (const id of ["ask","library","history","reviews"]) $(id).hidden = id !== name;
  document.querySelectorAll("nav button").forEach(button => button.classList.toggle("active", button.dataset.page === name));
  error();
  $("lookup-controls").hidden = false;
  $("library-preview").hidden = false;
  $("replay-heading").hidden = true;
  if (name === "reviews") refreshQueue().catch(e => error(e.message));
  if (name === "history") refreshHistory().catch(e => error(e.message));
  window.scrollTo(0,0);
}
function button(title, fn, cls) {
  const item = el("button", title, cls);
  item.type = "button";
  item.addEventListener("click", () => Promise.resolve().then(fn).catch(e => error(e.message)));
  return item;
}
function validity(doc) {
  if (doc.valid_from && doc.valid_to) return doc.valid_from + " 至 " + doc.valid_to + "（含首尾）";
  if (doc.valid_from) return "自 " + doc.valid_from + " 起";
  if (doc.valid_to) return "截至 " + doc.valid_to + "（含当天）";
  return "无日期限制";
}
async function showDocument(id) {
  const doc = await api("/api/documents/" + id);
  page("library");
  const detail = $("doc-detail");
  detail.replaceChildren(el("h2",doc.title),el("small",validity(doc)));
  for (const c of doc.clauses) {
    const item = el("div",undefined,"source");
    item.append(el("small","第 " + c.ordinal + " 条"),el("blockquote",c.text));
    detail.append(item);
  }
  detail.scrollIntoView({block:"start"});
}
async function refreshDocuments() {
  const docs = await api("/api/documents");
  $("doc-count").textContent = docs.length;
  for (const [id,list] of [["preview",docs.slice(0,3)],["library-docs",docs]]) {
    $(id).replaceChildren();
    for (const d of list) {
      const item = button("", () => showDocument(d.id), "doc");
      const name = el("b",d.title);
      if (d.valid_from || d.valid_to) name.append(el("small",validity(d),"doc-period"));
      item.append(name,el("small",d.clause_count+" 条　↗"));
      $(id).append(item);
    }
  }
}
function renderRun(run) {
  activeRun = run;
  $("review-panel").hidden = true;
  $("review-feedback").hidden = true;
  $("review-form").reset();
  $("result").hidden = false;
  $("question").value = run.question;
  $("travel-date").value = run.travel_date || "";
  $("applicant-role").value = run.applicant_role || "";
  $("verdict").textContent = states[run.status];
  $("verdict").dataset.status = run.status;
  $("answer").textContent = run.answer;
  let mode = run.mode === "model" ? "模型规划" : "离线规则规划";
  if (run.planner) mode += " · " + run.planner.model + " / " + run.planner.protocol;
  const trip = run.travel_date ? "出差日期 " + run.travel_date : "未指定出差日期";
  $("run-meta").textContent = [trip,mode,run.elapsed_ms+" ms",new Date(run.created).toLocaleString("zh-CN")].join("　·　");
  const scope = run.role_check;
  $("scope-panel").hidden = !scope || !(scope.clauses.length || run.applicant_role || scope.role);
  $("clarify-role").hidden = run.clarification !== "applicant_role";
  $("scope-role").textContent = scope?.role || run.applicant_role || "待确认身份";
  $("scope-records").replaceChildren();
  const outcomes = {applicable:"适用", excluded:"原文排除此身份", outside_scope:"此身份不在适用范围",
                    needs_role:"待确认身份", unresolved:"原文限定待核实"};
  for (const r of scope?.clauses || []) {
    const row = el("p");
    row.append(button(r.title + " § " + r.ordinal, () => showDocument(r.document_id)), "　" + outcomes[r.result]);
    const rule = [];
    if (r.include.length) rule.push("适用：" + r.include.join("、"));
    if (r.exclude.length) rule.push("排除：" + r.exclude.join("、"));
    row.append(el("small", rule.length ? rule.join("　·　") : r.text));
    $("scope-records").append(row);
  }
  if (scope && !scope.clauses.length) {
    $("scope-records").append(el("p","本次未核验到明确限定人员身份的相关条款。"));
  }
  $("citations").replaceChildren();
  for (const c of run.citations) {
    const source = el("div",undefined,"source");
    source.append(button(c.title + "　§ " + c.ordinal, () => showDocument(c.document_id)),
                  el("small",validity(c)),el("blockquote",c.text));
    $("citations").append(source);
  }
  if (!run.citations.length) $("citations").append(el("small","没有可引用的条款。"));
  $("trace").replaceChildren();
  for (const step of run.trace) {
    const li = el("li");
    li.append(el("b",labels[step.tool]+"　"),el("code",step.tool),el("div",step.observation+" · "+step.elapsed_ms+" ms"));
    $("trace").append(li);
  }
  if (run.status === "conflict" || run.status === "insufficient") {
    return refreshReview(run.id);
  }
}
$("clarify-role").addEventListener("click", () => {
  page("ask");
  $("applicant-role").focus();
  $("applicant-role").select();
});
async function replay(id, source = "history") {
  const run = await api("/api/runs/"+id);
  replaySource = source;
  page("ask");
  $("lookup-controls").hidden = true;
  $("library-preview").hidden = true;
  $("replay-heading").hidden = false;
  $("back-to-list").textContent = source === "reviews" ? "← 返回复核队列" : "← 返回运行记录";
  $("replay-title").textContent = source === "reviews" ? "复核单详情" : "查询详情";
  $("replay-question").textContent = run.question;
  document.querySelectorAll("nav button").forEach(b => b.classList.toggle("active", b.dataset.page === source));
  await renderRun(run);
}
function displayReview(id, review) {
  if (activeRun?.id !== id) return;
  $("review-panel").hidden = false;
  $("review-state").textContent = review ? reviewStates[review.state] : "未提交";
  $("open-review").hidden = Boolean(review);
  $("review-form").hidden = review?.state !== "pending";
  $("review-record").hidden = review?.state !== "resolved";
  if (review?.state === "pending") {
    $("review-opened").textContent = "提交于 " + new Date(review.opened_at).toLocaleString("zh-CN");
  }
  if (review?.state === "resolved") {
    $("review-outcome").textContent = decisions[review.decision];
    $("review-opinion").textContent = review.note;
    const time = new Date(review.resolved_at).toLocaleString("zh-CN");
    $("review-meta").textContent = "经办署名　" + review.reviewer + "　·　办结于 " + time;
  }
}
async function refreshReview(id) {
  const result = await api("/api/runs/" + id + "/review");
  displayReview(id, result.review);
}
async function saveReview(submit, suffix, data) {
  const id = activeRun.id;
  submit.disabled = true;
  $("review-feedback").hidden = true;
  error();
  try {
    const result = await api("/api/runs/" + id + "/review" + suffix, data);
    displayReview(id, result.review);
    await refreshHistory();
  } catch (e) {
    if (activeRun?.id === id) {
      $("review-feedback").textContent = e.message;
      $("review-feedback").hidden = false;
      // Another operator may have completed the review between opening and saving.
      try { await refreshReview(id); } catch { /* Keep the original failure visible. */ }
    }
  } finally {
    submit.disabled = false;
  }
}
$("open-review").addEventListener("click", e => saveReview(e.currentTarget, "", {}));
$("review-form").addEventListener("submit", e => {
  e.preventDefault();
  saveReview($("resolve-review"), "/resolve", {
    reviewer:$("reviewer").value, decision:$("review-decision").value, note:$("review-note").value
  });
});
$("back-to-list").addEventListener("click", () => page(replaySource));
async function refreshQueue() {
  const serial = ++queueRequest;
  const state = $("queue-state").value;
  const result = await api("/api/reviews?state=" + state + "&page=" + queuePage);
  if (serial !== queueRequest) return;
  if (queuePage > 1 && !result.items.length) {
    queuePage = Math.max(1, Math.ceil(result.total / result.page_size));
    return refreshQueue();
  }
  $("queue-count").textContent = reviewStates[state] + " " + result.total + " 单";
  $("queue-list").replaceChildren();
  for (const item of result.items) {
    const row = button("", () => replay(item.run_id, "reviews"), "history-row");
    const date = item.travel_date ? "出差 " + item.travel_date : "未指定出差日期";
    const disposition = item.state === "resolved" ? " · " + decisions[item.decision] : "";
    const opened = new Date(item.opened_at).toLocaleString("zh-CN");
    row.append(el("span",item.question), el("small",date + " · " + states[item.status] + disposition + " · 提交于 " + opened + "　→"));
    $("queue-list").append(row);
  }
  if (!result.total) $("queue-list").append(el("p","当前没有" + reviewStates[state] + "的复核单。","empty"));
  $("queue-pages").hidden = result.total <= result.page_size;
  $("queue-prev").disabled = queuePage === 1;
  $("queue-next").disabled = queuePage * result.page_size >= result.total;
}
$("queue-state").addEventListener("change", () => {queuePage = 1; refreshQueue().catch(e => error(e.message));});
for (const [id, delta] of [["queue-prev",-1],["queue-next",1]]) {
  $(id).addEventListener("click", () => {queuePage += delta; refreshQueue().catch(e => error(e.message));});
}
async function refreshHistory() {
  const runs = await api("/api/runs");
  $("recent").replaceChildren();
  $("history-list").replaceChildren();
  if (!runs.length) {
    $("recent").append(el("p","暂无记录"));
    $("history-list").append(el("p","完成一次检索后，可在这里查看。","empty"));
  }
  for (const r of runs.slice(0,5)) $("recent").append(button((r.travel_date ? r.travel_date + " · " : "") + r.question,() => replay(r.id)));
  for (const r of runs) {
    const row = button("",() => replay(r.id),"history-row");
    const trip = r.travel_date ? "出差 " + r.travel_date + " · " : "";
    const review = r.review_state ? " · 复核" + reviewStates[r.review_state] : "";
    const role = r.applicant_role ? r.applicant_role + " · " : "";
    row.append(el("span",r.question),el("small",trip + role + states[r.status]+ review +" · "+new Date(r.created).toLocaleString("zh-CN")));
    $("history-list").append(row);
  }
}
document.querySelectorAll("[data-page]").forEach(b => b.addEventListener("click",() => page(b.dataset.page)));
document.querySelectorAll(".examples button").forEach(b => b.addEventListener("click",() => {
  $("question").value = b.textContent;
  $("question").focus();
}));
$("ask-form").addEventListener("submit", async event => {
  event.preventDefault();
  $("run").disabled = true;
  $("run").textContent = "正在检索…";
  $("result").hidden = true;
  error();
  try {
    const result = await api("/api/runs",{question:$("question").value.trim(),mode:$("mode").value,
      travel_date:$("travel-date").value || null, applicant_role:$("applicant-role").value.trim() || null});
    await renderRun(result);
    await refreshHistory();
  } catch(e) {error(e.message);}
  finally {$("run").disabled = false; $("run").textContent = "检索制度 ↗";}
});
$("mode").addEventListener("change",() => {$("model-note").hidden = $("mode").value !== "model";});
$("file").addEventListener("change",async () => {
  error();
  const file = $("file").files[0];
  if (!file) return;
  if (file.size > 96000) {error("请选择 96 KB 以内的 UTF-8 文本文件。");return;}
  try {
    $("body").value = new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());
    if (!$("title").value) $("title").value = file.name.replace(/\.[^.]+$/,"");
  } catch {error("请将文本文件保存为 UTF-8 后重新导入。");}
});
$("import-form").addEventListener("submit",async event => {
  event.preventDefault();
  error();
  $("import-msg").textContent = "";
  try {
    const doc = await api("/api/documents",{title:$("title").value,body:$("body").value,
                                          valid_from:$("valid-from").value || null,valid_to:$("valid-to").value || null});
    $("import-msg").textContent = (doc.created ? "已保存" : "已存在相同版本")+"，共 "+doc.clause_count+" 条。";
    await refreshDocuments();
    event.target.reset();
  } catch(e) {error(e.message);}
});
Promise.all([refreshDocuments(),refreshHistory(),api("/api/config").then(c => {
  for (const role of c.applicant_roles || []) $("known-roles").append(new Option(role,role));
  if (c.model_enabled) $("mode").add(new Option("模型工具规划","model"));
})]).catch(e => error(e.message));

