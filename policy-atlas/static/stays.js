"use strict";
const $ = id => document.getElementById(id);
const yuan = cents => (cents / 100).toFixed(2) + " 元";
let loaded = null;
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
  loaded = bill;
  $("review-fields").hidden = false;
  $("reviewer").required = true;
  $("reason").required = true;
  $("reason").value = "";
  $("submit").textContent = "登记复核并保存新版";
  $("previous").hidden = bill.revision < 2;
  $("result").hidden = false;
  $("result-title").textContent = bill.reference + " · 第 " + bill.revision + " 版";
  loadHandover(bill);
  $("summary").textContent = "实付 " + yuan(bill.paid_cents) + " · 已核实超额 " +
    yuan(bill.known_excess_cents) + " · 待核实 " + bill.pending_nights + " 晚";
  $("lines").replaceChildren();
  const diff = $("differences");
  diff.hidden = !bill.recheck;
  diff.replaceChildren();
  if (bill.recheck) {
    const review = bill.recheck;
    diff.append(node("h3", "与第 " + review.previous_revision + " 版比较"),
      node("p", review.reviewer + " · " + review.note),
      node("p", "已核实超额 " + yuan(review.previous_known_excess_cents) + " → " + yuan(bill.known_excess_cents) +
        "；待核实 " + review.previous_pending_nights + " 晚 → " + bill.pending_nights + " 晚"));
    if (review.previous_role !== bill.role) diff.append(node("p", "人员身份 " +
      (review.previous_role || "未填写") + " → " + (bill.role || "未填写")));
    for (const change of review.changes) {
      const row = node("article", "");
      row.append(node("h4", change.date));
      const pair = node("div", "");
      pair.className = "revision-pair";
      for (const [label, n] of [["原记录",change.before],["本版",change.after]]) {
        const side = node("div", "");
        side.append(node("strong", label));
        pair.append(side);
        if (!n) { side.append(node("p", "无此入住夜")); continue; }
        side.append(node("p", n.city + " · 实付 " + yuan(n.cents) + " · " +
          (n.cap_cents === null ? "待核实 · " + n.reason :
            "上限 " + yuan(n.cap_cents) + " · 超额 " + yuan(n.excess_cents))));
        for (const c of n.citations) side.append(node("blockquote", c.title + " §" + c.ordinal + "　" + c.text));
      }
      row.append(pair);
      diff.append(row);
    }
    if (!review.changes.length) diff.append(node("p", "逐晚金额、引用及核验结论均与上版一致。"));
  }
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
function handoverPath(bill) {
  return "/api/stays/" + encodeURIComponent(bill.reference) + "/versions/" + bill.revision + "/handover";
}
function printHandover(saved) {
  const url = handoverPath(saved);
  $("handover-form").hidden = true;
  $("handover-view").hidden = false;
  $("handover-status").textContent = saved.reference + " · 第 " + saved.revision + " 版 · " +
    (saved.handover_kind === "initial" ? "首次交接" : "更正交接") + " · " + saved.reviewer +
    " · " + new Date(saved.created).toLocaleString("zh-CN");
  $("handover-change").textContent = saved.replaces_revision === null
    ? "本次首次列入可报金额 " + yuan(saved.delta_eligible_cents)
    : "替代第 " + saved.replaces_revision + " 版交接，上次可报 " + yuan(saved.previous_eligible_cents) +
      "，本次可报变动 " + (saved.delta_eligible_cents > 0 ? "+" : "") + yuan(saved.delta_eligible_cents);
  $("handover-totals").textContent = "实付合计 " + yuan(saved.paid_cents) + "　政策内可报 " +
    yuan(saved.eligible_cents) + "　超额 " + yuan(saved.excess_cents);
  $("handover-rows").replaceChildren();
  for (const night of saved.nights) {
    const row = document.createElement("article");
    row.append(node("h4",night.date + " · " + night.city), node("p",
      "实付 " + yuan(night.paid_cents) + "　上限 " + yuan(night.cap_cents) + "　可报 " +
      yuan(night.eligible_cents) + "　超额 " + yuan(night.excess_cents)));
    for (const c of night.citations) row.append(node("blockquote",c.title + " §" + c.ordinal + "　" + c.text));
    $("handover-rows").append(row);
  }
  $("handover-file").href = url + ".csv";
  $("handover-json").href = url;
}
const changeLabels = {unchanged:"一致", evidence_changed:"依据更新", amount_changed:"金额变化", needs_review:"待核实"};
const previewActions = {
  retain_handover:"逐晚金额与依据均一致，可沿用该交接记录。",
  review_changes:"请核对变化的金额或引用。需要更正时，查阅最新版，填写经办署名和依据，再登记复核。",
  resolve_evidence:"请核对待核实夜晚的制度范围与有效期。补齐依据后可再次试算，需要更正时从最新版登记复核。"
};
function previewSide(title, night, signed) {
  const side = node("div", "");
  side.append(node("strong", title));
  if (night.eligible_cents === null) {
    side.append(node("p", (night.status === "conflict" ? "条款冲突" : "依据待核实") + " · " + night.reason));
  } else {
    side.append(node("p", "上限 " + yuan(night.cap_cents) + "　可报 " + yuan(night.eligible_cents) +
      "　超额 " + yuan(night.excess_cents)));
  }
  for (const c of night.citations) {
    const cite = node("blockquote", c.title + " §" + c.ordinal + "　" + c.text);
    if (c.valid_from || c.valid_to) cite.append(node("small", "效期 " + (c.valid_from || "未设起日") +
      " 至 " + (c.valid_to || "长期")));
    side.append(cite);
  }
  if (signed) {
    const link = node("a", "回查该晚原始核证");
    link.href = "/api/runs/" + encodeURIComponent(night.run_id);
    link.target = "_blank";
    link.rel = "noopener";
    side.append(link);
  }
  return side;
}
function showPreview(data) {
  const saved = data.handover;
  $("preview-context").textContent = saved.reference + " · 原交接第 " + saved.revision + " 版 · " +
    (saved.role || "原单未填身份") + " · 按原入住日试算";
  $("preview-summary").textContent = "原交接可报 " + yuan(saved.eligible_cents) + "　" + (data.pending_nights
    ? "现行可报合计及差额待核实（" + data.pending_nights + " 晚）"
    : "试算可报 " + yuan(data.eligible_cents) + "　差额 " + (data.delta_eligible_cents > 0 ? "+" : "") +
      yuan(data.delta_eligible_cents));
  $("preview-next").textContent = previewActions[data.next_action];
  $("preview-nights").replaceChildren();
  for (const row of data.nights) {
    const line = node("article", "");
    const label = node("span", changeLabels[row.change]);
    label.className = "preview-label " + row.change;
    const heading = node("h4", row.date + " · " + row.city + " · 实付 " + yuan(row.paid_cents) + "　");
    heading.append(label);
    const pair = node("div", "");
    pair.className = "revision-pair";
    pair.append(previewSide("原交接依据", row.signed, true), previewSide("现行资料试算", row.current, false));
    line.append(heading, pair);
    $("preview-nights").append(line);
  }
  $("policy-preview").hidden = false;
}
$("preview").onclick = () => action(async () => {
  const bill = loaded;
  $("policy-preview").hidden = true;
  const result = await api(handoverPath(bill) + "/preview");
  if (loaded === bill) showPreview(result);
});
async function loadHandover(bill) {
  $("policy-preview").hidden = true;
  $("handover-form").hidden = true;
  $("handover-view").hidden = true;
  $("handover-reviewer").value = "";
  $("handover-status").textContent = "正在读取该版本的交接状态…";
  try {
    const response = await fetch(handoverPath(bill));
    if (response.ok) {
      const saved = await response.json();
      if (loaded === bill) printHandover(saved);
      return;
    }
    if (response.status !== 404) throw Error("交接状态读取失败，请重新查询账单。");
    const latest = await api("/api/stays/" + encodeURIComponent(bill.reference));
    if (loaded !== bill) return;
    if (latest.revision !== bill.revision) {
      $("handover-status").textContent = "此版未交接。请查阅最新版后再交接。";
    } else if (bill.pending_nights) {
      $("handover-status").textContent = "有 " + bill.pending_nights + " 晚待核实，请补齐依据并保存复核新版。";
    } else {
      $("handover-status").textContent = bill.reference + " · 第 " + bill.revision + " 版已核清全部入住夜，可生成财务明细。";
      $("handover-form").hidden = false;
    }
  } catch (error) {
    if (loaded === bill) $("handover-status").textContent = error.message;
  }
}
$("handover-form").onsubmit = event => {
  event.preventDefault();
  action(async () => {
    const bill = loaded;
    const current = entries().sort((a,b) => a.date.localeCompare(b.date));
    if (!bill || $("reference").value.trim() !== bill.reference || $("role").value.trim() !== bill.role ||
        current.length !== bill.nights.length || current.some((n,i) => ["date","city","cents"].some(k => n[k] !== bill.nights[i][k]))) {
      throw Error("输入明细已变化，请先保存复核新版或重新读取已存账单。");
    }
    try {
      const saved = await api(handoverPath(bill), {reviewer:$("handover-reviewer").value.trim()});
      if (loaded === bill) printHandover(saved);
    } catch (error) {
      await loadHandover(bill);
      throw error;
    }
  });
};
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
    const reference = $("reference").value.trim();
    if (loaded && reference !== loaded.reference) throw Error("请先按该账单号查询，或点击新账单。");
    const form = {reference,role:$("role").value.trim(),nights:entries()};
    let path = "/api/stays";
    if (loaded) {
      path += "/" + encodeURIComponent(reference) + "/rechecks";
      Object.assign(form, {expected_revision:loaded.revision,reviewer:$("reviewer").value.trim(),note:$("reason").value.trim()});
    }
    const result = await api(path, form);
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
function resetDesk() {
  loaded = null;
  $("review-fields").hidden = true;
  $("reviewer").required = false;
  $("reason").required = false;
  $("reviewer").value = "";
  $("reason").value = "";
  $("submit").textContent = "提交预审";
  $("result").hidden = true;
  $("message").textContent = "";
}
$("previous").onclick = () => action(async () => {
  const version = await api("/api/stays/" + encodeURIComponent(loaded.reference) + "/versions/" + (loaded.revision-1));
  fill(version);
  show(version);
});
$("latest").onclick = () => action(async () => {
  const version = await api("/api/stays/" + encodeURIComponent(loaded.reference));
  fill(version);
  show(version);
});
$("fresh").onclick = () => { resetDesk(); fill({reference:"",nights:[{}]}); };
$("sample").onclick = () => {
  resetDesk();
  fill({reference:"TR-SAMPLE-01", nights:[
    {date:"2026-11-03",city:"北京",cents:65001},{date:"2026-11-04",city:"上海",cents:58640},
    {date:"2026-11-05",city:"榆林",cents:39500}
  ]});
};
addNight();

