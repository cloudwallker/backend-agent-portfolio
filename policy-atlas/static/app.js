"use strict";
const $ = id => document.getElementById(id);
const states = {answered:"已有依据", conflict:"条款待核", insufficient:"依据不足", failed:"运行失败"};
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
  for (const id of ["ask","library","history"]) $(id).hidden = id !== name;
  document.querySelectorAll("nav button").forEach(button => button.classList.toggle("active", button.dataset.page === name));
  error();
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
  $("result").hidden = false;
  $("question").value = run.question;
  $("travel-date").value = run.travel_date || "";
  $("verdict").textContent = states[run.status];
  $("verdict").dataset.status = run.status;
  $("answer").textContent = run.answer;
  let mode = run.mode === "model" ? "模型规划" : "离线规则规划";
  if (run.planner) mode += " · " + run.planner.model + " / " + run.planner.protocol;
  const trip = run.travel_date ? "出差日期 " + run.travel_date : "未指定出差日期";
  $("run-meta").textContent = [trip,mode,run.elapsed_ms+" ms",new Date(run.created).toLocaleString("zh-CN")].join("　·　");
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
}
async function replay(id) {
  const run = await api("/api/runs/"+id);
  page("ask");
  renderRun(run);
  $("result").scrollIntoView({block:"start"});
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
    row.append(el("span",r.question),el("small",trip + states[r.status]+" · "+new Date(r.created).toLocaleString("zh-CN")));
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
    const result = await api("/api/runs",{question:$("question").value.trim(),mode:$("mode").value,travel_date:$("travel-date").value || null});
    renderRun(result);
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
  if (c.model_enabled) $("mode").add(new Option("模型工具规划","model"));
})]).catch(e => error(e.message));

