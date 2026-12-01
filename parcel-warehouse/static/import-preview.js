"use strict";
(() => {
  const dialog = $("import-dialog");
  const form = $("import-form");
  const submit = $("import-submit");
  let revision = 0;
  let preview = null;
  let page = 0;
  let confirming = false;
  const pageSize = 20;

  function edit() {
    revision++;
    preview = null;
    $("import-title").textContent = "导入扫描事件";
    $("import-editor").hidden = false;
    $("import-review").hidden = true;
    $("import-edit").hidden = true;
    message("import-error", "");
    submit.disabled = false;
    submit.textContent = "预览导入影响";
    return revision;
  }
  function rows() {
    const total = preview.rows.length;
    const start = page * pageSize;
    const lines = preview.rows.slice(start, start + pageSize).map(line => {
      const status = line.status === "rejected" ? "隔离 · " + line.reason :
        line.status === "duplicate" ? "重复，跳过" : line.late ? "新增 · 迟到补录" : "新增";
      return [line.row_number, line.event_id || "—", status];
    });
    drawTable("import-rows", lines, "此文件将复用已有批次。");
    $("import-position").textContent = total ? (start + 1) + "–" + Math.min(start + pageSize, total) + " / " + total : "";
    $("import-prev").disabled = page === 0;
    $("import-next").disabled = start + pageSize >= total;
  }
  function review(result) {
    preview = result;
    page = 0;
    $("import-title").textContent = "扫描补录影响预览";
    $("import-source").textContent = result.filename + (result.existing_batch_id ?
      " · 内容已入仓，确认后返回原批次 " + result.existing_batch_id + "。" : " · 待提交");
    const labels = [["预计新增", result.accepted], ["其中迟到", result.late_events], ["重复跳过", result.duplicates], ["质量隔离", result.rejected]];
    $("import-counts").replaceChildren(...labels.map(([label, value]) => {
      const card = node("div");
      card.append(node("span", label), node("strong", fmt(value)));
      return card;
    }));
    function diff(partition, field) {
      function format(value) {
        if (value == null) return "—";
        if (field === "on_time_rate") return value.toFixed(2) + "%";
        return field === "revision" ? "v" + value : fmt(value);
      }
      return format(partition.before[field]) + " → " + format(partition.after[field]);
    }
    drawTable("import-days", result.partitions.map(p => [p.day, ...["shipped", "delivered", "on_time", "on_time_rate", "revision"].map(key => diff(p, key))]), "本次没有发运日需要修订。");
    $("import-lines").open = false;
    $("import-lines").hidden = !result.rows.length;
    $("import-line-count").textContent = "逐行核对（" + fmt(result.rows.length) + " 条）";
    rows();
    $("import-editor").hidden = true;
    $("import-review").hidden = false;
    $("import-edit").hidden = false;
    submit.textContent = "提交导入";
    dialog.scrollTop = 0;
  }
  $("import-prev").onclick = () => { page--; rows(); };
  $("import-next").onclick = () => { page++; rows(); };
  $("import-edit").onclick = () => { edit(); $("filename").focus(); };
  $("open-import").onclick = () => { edit(); dialog.showModal(); };
  $("close-import").onclick = () => dialog.close();
  dialog.addEventListener("cancel", event => { if (confirming) event.preventDefault(); });
  dialog.addEventListener("close", edit);
  $("csv").oninput = $("filename").oninput = edit;
  for (const type of ["initial", "late", "stations"]) {
    $("sample-" + type).onclick = async () => {
      const current = edit();
      submit.disabled = true;
      try {
        const values = await api("samples");
        if (current !== revision) return;
        $("filename").value = type + "-scans.csv";
        $("csv").value = values[type + "_csv"];
      } catch (err) { if (current === revision) message("import-error", err.message); }
      finally { if (current === revision) submit.disabled = false; }
    };
  }
  $("csv-file").onchange = async event => {
    const file = event.target.files[0];
    if (!file) return;
    const current = edit();
    submit.disabled = true;
    $("filename").value = file.name;
    $("csv").value = "";
    try {
      if (file.size > 4*1024*1024) throw Error("CSV 文件超过接口的 4 MiB 请求上限。");
      const csv = new TextDecoder("utf-8", {fatal:true}).decode(await file.arrayBuffer());
      if (current === revision) $("csv").value = csv;
    } catch (err) { if (current === revision) message("import-error", err.message); }
    finally { if (current === revision) submit.disabled = false; }
  };
  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled) return;
    const current = revision;
    const input = {filename: $("filename").value, csv: $("csv").value};
    message("import-error", "");
    submit.disabled = true;
    try {
      if (!preview) {
        const result = await api("import-previews", input);
        if (current === revision) review(result);
        return;
      }
      confirming = true;
      $("close-import").disabled = $("import-edit").disabled = true;
      const batch = await api("imports", {...input, preview_id: preview.preview_id});
      message("notice", (batch.replayed ? "已载入原批次结果。" : "导入完成。") +
        "写入 " + batch.accepted + " 行，重复 " + batch.duplicates + " 行，隔离 " + batch.rejected +
        " 行。涉及分区：" + (batch.affected_days.join("、") || "无") + "。");
      form.reset();
      dialog.close();
      if (location.hash === "#ingest") await navigate();
      else location.hash = "ingest";
    } catch (err) {
      if (current !== revision) return;
      if (err.status === 409) edit();
      message("import-error", err.message);
    } finally {
      confirming = false;
      $("close-import").disabled = $("import-edit").disabled = false;
      if (current === revision) submit.disabled = false;
    }
  };
})();
