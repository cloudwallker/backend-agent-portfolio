"use strict";
const $ = id => document.getElementById(id);
const yuan = cents => (cents / 100).toFixed(2) + " 元";
function node(tag, text) {
  const n = document.createElement(tag);
  n.textContent = text;
  return n;
}
function addNight(night = {}) {
  const row = document.createElement("div");
  row.className = "night-row";
  for (const [key, title, type, value] of [
    ["date", "入住日期", "date", night.date], ["city", "城市", "text", night.city],
    ["amount", "实际支付（元）", "text", night.cents === undefined ? "" : (night.cents / 100).toFixed(2)]
  ]) {
    const label = node("label", title);
    const input = document.createElement("input");
    input.type = type;
    input.dataset.key = key;
    input.required = true;
    input.value = value || "";
    if (key === "amount") input.inputMode = "decimal";
    label.append(input);
    row.append(label);
  }
  const remove = node("button", "移除");
  remove.type = "button";
  remove.onclick = () => row.remove();
  row.append(remove);
  $("nights").append(row);
}
function entries() {
  return Array.from($("nights").children, row => {
    const [date, city, amount] = Array.from(row.querySelectorAll("input"), input => input.value.trim());
    if (!/^[0-9]{1,7}(?:\.[0-9]{1,2})?$/.test(amount)) throw Error("实付金额须精确至人民币分。");
    const [whole, decimals = ""] = amount.split(".");
    return {date, city, cents: Number(whole) * 100 + Number(decimals.padEnd(2, "0"))};
  });
}
function fill(bill) {
  $("reference").value = bill.reference;
  $("role").value = bill.role || "";
  $("nights").replaceChildren();
  bill.nights.forEach(addNight);
}
function show(bill) {
  $("result").hidden = false;
  $("result-title").textContent = bill.reference + " · 第 " + bill.revision + " 版";
  $("summary").textContent = "实付 " + yuan(bill.paid_cents) + " · 已核实超额 " +
    yuan(bill.known_excess_cents) + " · 待核实 " + bill.pending_nights + " 晚";
  $("lines").replaceChildren();
  for (const night of bill.nights) {
    const line = document.createElement("article");
    line.append(node("h3", night.date + " · " + night.city), node("p", "实付 " + yuan(night.cents)));
    if (night.cap_cents === null) line.append(node("p", "待核实 · " + night.reason));
    else line.append(node("p", "每晚上限 " + yuan(night.cap_cents) + " · 超额 " + yuan(night.excess_cents)));
    for (const c of night.citations) line.append(node("blockquote", c.title + " §" + c.ordinal + "　" + c.text));
    $("lines").append(line);
  }
}
async function api(path, form) {
  const response = await fetch(path, form ? {method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify(form)} : {});
  const data = await response.json();
  if (!response.ok) throw Error(data.error || "操作失败");
  return data;
}
async function action(fn) {
  const controls = Array.from(document.querySelectorAll(".stay-desk button"));
  controls.forEach(b => b.disabled = true);
  $("message").textContent = "";
  try { await fn(); } catch (e) { $("message").textContent = e.message; }
  finally { controls.forEach(b => b.disabled = false); }
}
$("stay-form").onsubmit = event => {
  event.preventDefault();
  action(async () => {
    const result = await api("/api/stays", {reference:$("reference").value.trim(),role:$("role").value.trim(),nights:entries()});
    fill(result);
    show(result);
  });
};
$("lookup").onclick = () => action(async () => {
  const result = await api("/api/stays/" + encodeURIComponent($("reference").value.trim()));
  fill(result);
  show(result);
});
$("add").onclick = () => addNight();
$("sample").onclick = () => {
  $("result").hidden = true;
  $("message").textContent = "";
  fill({reference:"TR-SAMPLE-01", nights:[
    {date:"2026-11-03",city:"北京",cents:65001},{date:"2026-11-04",city:"上海",cents:58640},
    {date:"2026-11-05",city:"榆林",cents:39500}
  ]});
};
addNight();

