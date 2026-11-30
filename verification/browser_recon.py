"""Run the reconciliation UI against an isolated file database using Chromium."""

import csv
import json
from datetime import datetime, timedelta
import secrets
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from runtime import ROOT, free_port, java_binary, running


PREVIEW = ROOT / "verification" / "previews" / "recon-desk.png"
REVIEWER = "夜班复核席A"
HANDLER = "渠道清算岗"


def check_mobile_layout(page):
    page.set_viewport_size({"width": 390, "height": 844})
    widths = page.evaluate("""() => ({
        content: document.documentElement.scrollWidth, viewport: innerWidth
    })""")
    assert widths["content"] <= widths["viewport"] + 1, widths


def verify_handoff(page, batch_name, note, investigation):
    with page.expect_download() as pending:
        page.get_by_role("link", name="导出交接单", exact=False).click()
    download = pending.value
    batch_id = page.locator("#batchList").input_value()
    assert download.suggested_filename == f"recon-handoff-{batch_id}.csv"
    with Path(download.path()).open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        assert reader.fieldnames == ["批次编号", "批次名称", "订单编号", "差异类型", "应收分", "实收分", "净差额分",
                                     "流水笔数", "处理进度", "复核身份", "复核人", "审批时间（UTC）", "处理意见",
                                     "调查经办人", "受理时间（UTC）", "结案凭证号", "结案时间（UTC）", "结案意见"]
        rows = list(reader)
    assert [r["订单编号"] for r in rows] == ["SO-8304", "SO-8305", "SO-8302"]
    expected = [
        ("缺少流水", 42000, 0, -42000, 0, "待复核", "", "", ""),
        ("多笔入账", 93000, 93000, 0, 2, "已转交", "个人令牌", REVIEWER, investigation),
        ("金额不符", 35800, 35000, -800, 1, "已确认", "个人令牌", REVIEWER, note),
    ]
    for row, values in zip(rows, expected):
        assert row["批次编号"] == batch_id and row["批次名称"] == batch_name
        assert (row["差异类型"], *(int(row[k]) for k in ("应收分", "实收分", "净差额分", "流水笔数")),
                row["处理进度"], row["复核身份"], row["复核人"], row["处理意见"]) == values
        assert all(not row[k] for k in ("调查经办人", "受理时间（UTC）", "结案凭证号", "结案时间（UTC）", "结案意见"))
        stamp = row["审批时间（UTC）"]
        if row["处理进度"] == "待复核":
            assert not stamp
        else:
            assert datetime.fromisoformat(stamp.replace("Z", "+00:00")).utcoffset() == timedelta(0)


def exercise(page, token):
    batch_name = "澄江门店 · 晚班收款交接"
    investigation = "两笔入账合计等于应收，请渠道核对拆分凭证。"
    note = "已与渠道结算单核实，差额为本期手续费。"
    orders = ["SO-8301,128000", "SO-8302,35800", "SO-8303,88000", "SO-8304,42000",
              "SO-8305,93000", "SO-8306,16000"]
    receipts = ["BK-991,SO-8301,128000", "BK-992,SO-8302,35000", "BK-993,SO-8303,88000",
                "BK-994,SO-8305,46500", "BK-995,SO-8305,46500", "BK-996,SO-8306,16000"]

    page.locator("#importBtn").click()
    form = page.locator("#importDialog")
    form.get_by_label("批次名称").fill(batch_name)
    form.get_by_label("订单清单", exact=False).fill("\n".join(orders))
    form.get_by_label("银行流水", exact=False).fill("\n".join(receipts))
    form.get_by_role("button", name="提交批次").click()
    expect(form).not_to_be_visible()
    expect(page.locator("#batchList option:checked")).to_contain_text(batch_name)
    expect(page.locator("#handoff")).to_be_hidden()
    page.get_by_role("button", name="开始核账").click()
    row = page.get_by_role("row").filter(has_text="SO-8302")
    review = row.get_by_role("button", name="复核", exact=True)
    expect(review).to_be_visible(timeout=20000)
    expect(page.locator("#open")).to_have_text("3")
    expect(page.locator("#expected")).to_have_text("¥4,028.00")
    expect(page.locator("#received")).to_have_text("¥3,600.00")
    expect(page.locator("#difference")).to_have_text("¥-428.00")
    review.click()
    dialog = page.locator("#reviewDialog")
    expect(dialog).to_contain_text("BK-992")
    expect(dialog.locator("#reviewForm")).to_be_hidden()
    dialog.get_by_role("button", name="关闭").click()

    identity = page.locator("#identityBtn")
    identity.click()
    page.locator("#tokenInput").fill(token)
    page.locator("#authSubmit").click()
    expect(page.locator("#identityStatus")).to_contain_text(REVIEWER)
    review.click()
    dialog.get_by_label("处理意见").fill(note)
    dialog.get_by_role("button", name="确认差异").click()
    expect(dialog).not_to_be_visible()
    expect(page.locator("#open")).to_have_text("2")
    split = page.get_by_role("row").filter(has_text="SO-8305")
    split.get_by_role("button", name="复核", exact=True).click()
    expect(dialog).to_contain_text("BK-994")
    expect(dialog).to_contain_text("BK-995")
    dialog.get_by_label("处理意见").fill(investigation)
    dialog.get_by_role("button", name="转交调查").click()
    expect(dialog).not_to_be_visible()
    expect(page.locator("#open")).to_have_text("1")
    identity.click()
    expect(identity).to_have_text("启用审批身份")
    expect(page.locator("#identityStatus")).not_to_contain_text(REVIEWER)

    pending = page.get_by_role("row").filter(has_text="SO-8304")
    pending.get_by_role("button", name="复核", exact=True).click()
    expect(dialog).to_be_visible()
    expect(dialog.locator("#reviewForm")).to_be_hidden()
    dialog.get_by_role("button", name="关闭").click()

    page.reload()
    expect(page.locator("#batchList option:checked")).to_have_text(batch_name)
    expect(page.locator("#open")).to_have_text("1")
    for state in ("Open", "Escalated", "Approved"):
        expect(page.locator("#handoff" + state)).to_have_text("1")
    expect(page.locator("#trace")).to_contain_text(note)
    expect(page.locator("#trace")).to_contain_text(REVIEWER)
    expect(page.locator("#rows tr")).to_have_count(6)
    page.get_by_role("button", name="交班待跟进", exact=True).click()
    expect(page.locator("#rows tr")).to_have_count(2)
    expect(split).to_be_visible()
    expect(pending).to_be_visible()
    verify_handoff(page, batch_name, note, investigation)
    page.get_by_role("button", name="全部", exact=True).click()
    expect(page.locator("#rows tr")).to_have_count(6)
    PREVIEW.parent.mkdir(exist_ok=True)
    page.screenshot(path=str(PREVIEW), animations="disabled")

    check_mobile_layout(page)
    page.get_by_role("button", name="已处理", exact=True).click()
    expect(page.locator("#rows tr")).to_have_count(2)
    expect(row).to_be_visible()
    details = row.get_by_role("button")
    details.scroll_into_view_if_needed()
    details.click()
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text(note)
    expect(dialog).to_contain_text(REVIEWER)
    dialog.get_by_role("button", name="关闭").click()
    page.get_by_role("button", name="待复核", exact=True).click()
    expect(page.locator("#rows tr")).to_have_count(1)
    check_mobile_layout(page)


def login(page, name, token):
    page.locator("#identityBtn").click()
    page.get_by_label("个人审批令牌").fill(token)
    page.locator("#authSubmit").click()
    expect(page.locator("#identityStatus")).to_contain_text(name)


def investigate(page, token, handler_token):
    page.set_viewport_size({"width": 1100, "height": 830})
    page.get_by_role("button", name="全部", exact=True).click()
    page.locator("#importBtn").click()
    form = page.locator("#importDialog")
    form.get_by_label("批次名称").fill("澄江直营 · 渠道拆款调查")
    form.get_by_label("订单清单", exact=False).fill("SO-6704,58000")
    form.get_by_label("银行流水", exact=False).fill("BN-20401,SO-6704,29000\nBN-20402,SO-6704,29000")
    form.get_by_role("button", name="提交批次").click()
    expect(form).not_to_be_visible()
    batch_id = page.locator("#batchList").input_value()
    page.get_by_role("button", name="开始核账").click()
    row = page.get_by_role("row").filter(has_text="SO-6704")
    review = page.locator("#reviewDialog")
    expect(row.get_by_role("button", name="复核", exact=True)).to_be_visible(timeout=20000)
    login(page, REVIEWER, token)
    row.get_by_role("button", name="复核", exact=True).click()
    reason = "渠道分两次入账，请核验拆款清单。"
    review.get_by_label("处理意见").fill(reason)
    review.get_by_role("button", name="转交调查").click()
    expect(review).not_to_be_visible()
    expect(page.locator("#followupCount")).to_have_text("1")
    page.locator("#identityBtn").click()
    login(page, HANDLER, handler_token)
    row.get_by_role("button", name="调查记录").click()
    review.get_by_role("button", name="受理调查").click()
    expect(review.locator("#investigationState")).to_have_text("调查中")
    expect(review.locator("#investigationOwner")).to_contain_text(HANDLER)
    expect(page.locator("#followupCount")).to_have_text("1")
    close_note = "渠道清单核实两笔各 290 元，合计 580 元，与订单一致。"
    review.get_by_label("结案凭证号").fill("CLR-5521")
    review.get_by_label("结案意见", exact=True).fill(close_note)
    review.get_by_role("button", name="提交结案").click()
    expect(review.locator("#investigationState")).to_have_text("已结案")
    expect(review).to_contain_text(REVIEWER)
    expect(review).to_contain_text(reason)
    expect(review).to_contain_text(HANDLER)
    expect(review.locator("#closedRef")).to_have_text("CLR-5521")
    expect(review.locator("#closedNote")).to_have_text(close_note)
    expect(page.locator("#followupCount")).to_have_text("0")
    page.screenshot(path=str(PREVIEW.with_name("recon-investigation.png")), animations="disabled")
    review.get_by_role("button", name="关闭").click()
    page.locator("#identityBtn").click()
    page.get_by_role("button", name="交班待跟进", exact=True).click()
    expect(page.locator("#rows tr")).to_have_count(0)
    with page.expect_download() as download:
        page.locator("#exportHandoff").click()
    with Path(download.value.path()).open(encoding="utf-8-sig", newline="") as source:
        exported, = csv.DictReader(source)
    assert exported["处理进度"] == "调查已结案"
    assert exported["复核人"] == REVIEWER and exported["处理意见"] == reason
    assert exported["调查经办人"] == HANDLER and exported["结案凭证号"] == "CLR-5521"
    assert exported["结案意见"] == close_note and exported["结案时间（UTC）"].endswith("Z")
    return batch_id


def cross_day(page, token):
    page.set_viewport_size({"width": 1440, "height": 1080})
    page.get_by_role("button", name="全部", exact=True).click()
    batch_ids = {}
    for choice in ("orders", "payments"):
        page.locator("#importBtn").click()
        form = page.locator("#importDialog")
        form.get_by_label("示例数据").select_option(choice)
        form.get_by_role("button", name="载入示例").click()
        expect(form.get_by_label("商户编号")).to_have_value("CJ-STORE")
        expect(form.get_by_label("渠道编号")).to_have_value("BANK-CNY")
        form.get_by_role("button", name="提交批次").click()
        expect(form).not_to_be_visible()
        page.get_by_role("button", name="开始核账").click()
        expect(page.locator("#stage")).to_have_text("核账完成", timeout=20000)
        batch_ids[choice] = page.locator("#batchList").input_value()
    day = page.locator("#crossDay")
    row = day.locator(".cross-row").filter(has_text="SO-N401")
    expect(day.locator(".cross-row")).to_have_count(2)
    row.get_by_role("button", name="查看凭证").click()
    dialog = page.locator("#crossDialog")
    expect(dialog).to_contain_text("BK-1201-A")
    expect(dialog).to_contain_text("2026-11-30")
    expect(dialog).to_contain_text("2026-12-01")
    expect(dialog.locator("#crossForm")).to_be_hidden()
    dialog.get_by_role("button", name="关闭").click()
    page.locator("#identityBtn").click()
    page.locator("#tokenInput").fill(token)
    page.locator("#authSubmit").click()
    expect(page.locator("#identityStatus")).to_contain_text(REVIEWER)
    row.get_by_role("button", name="查看凭证").click()
    reason = "核对次日银行回单，订单与到账金额均为580元。"
    dialog.get_by_label("核销依据").fill(reason)
    dialog.get_by_role("button", name="确认跨日核销").click()
    expect(dialog).not_to_be_visible()
    expect(row).to_contain_text("已核销")
    expect(page.locator("#open")).to_have_text("1")
    page.locator("#batchList").select_option(batch_ids["orders"])
    page.reload()
    expect(row).to_contain_text("已核销")
    expect(day.locator(".cross-row").filter(has_text="SO-N402")).to_contain_text("待核销")
    expect(page.locator("#received")).to_have_text("¥0.00")
    expect(page.locator("#expected")).to_have_text("¥866.00")
    expect(page.locator("#open")).to_have_text("1")
    expect(page.locator("#rows tr").filter(has_text="SO-N401")).to_contain_text("缺少流水")
    expect(page.locator("#rows tr").filter(has_text="SO-N401")).to_contain_text("跨日已核销")
    row.get_by_role("button", name="查看核销").click()
    expect(dialog).to_contain_text(reason)
    expect(dialog).to_contain_text(REVIEWER)
    dialog.get_by_role("button", name="关闭").click()
    with page.expect_download() as pending:
        page.locator("#exportHandoff").click()
    with Path(pending.value.path()).open(encoding="utf-8-sig", newline="") as source:
        exported = list(csv.DictReader(source))
    assert [(r["订单编号"], r["处理进度"]) for r in exported] == [("SO-N402", "待复核"), ("SO-N401", "跨日已核销")]
    assert exported[1]["复核人"] == REVIEWER and "BK-1201-A" in exported[1]["处理意见"]
    page.evaluate("window.scrollTo(0,0)")
    page.screenshot(path=str(PREVIEW.with_name("recon-cross-day.png")), animations="disabled")
    check_mobile_layout(page)
    page.get_by_role("button", name="交班待跟进", exact=True).click()
    expect(page.locator("#rows tr")).to_have_count(1)
    expect(page.locator("#rows tr")).to_contain_text("SO-N402")


def main():
    project = ROOT / "recon-desk"
    jars = list((project / "target").glob("*.jar"))
    if len(jars) != 1:
        raise RuntimeError("请先在 recon-desk 目录运行 mvn package。")
    with tempfile.TemporaryDirectory(prefix="recon-browser-") as temporary:
        port = free_port()
        data = (Path(temporary) / "ledger").as_posix()
        command = [java_binary(), "-jar", str(jars[0]), f"--server.port={port}",
                   f"--spring.datasource.url=jdbc:h2:file:{data};WRITE_DELAY=0"]
        token = secrets.token_urlsafe(32)
        handler_token = secrets.token_urlsafe(32)
        env = {"RECON_REVIEWERS_JSON": json.dumps({REVIEWER: token, HANDLER: handler_token}, ensure_ascii=False)}
        with sync_playwright() as p, p.chromium.launch() as browser:
            page = browser.new_page(viewport={"width": 1440, "height": 980}, locale="zh-CN", device_scale_factor=1)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            with running(command, project, port, "/api/batches", env) as base:
                page.goto(base)
                exercise(page, token)
                case_batch = investigate(page, token, handler_token)
                cross_day(page, token)
                page.goto("about:blank")
            with running(command, project, port, "/api/batches", env) as base:
                page.goto(base + "/#" + case_batch)
                expect(page.locator("#batchList")).to_have_value(case_batch)
                expect(page.locator("#followupCount")).to_have_text("0")
                page.get_by_role("button", name="调查记录").click()
                expect(page.locator("#closedRef")).to_have_text("CLR-5521")
                expect(page.locator("#investigationOwner")).to_contain_text(HANDLER)
                expect(page.locator("#reviewIdentity")).to_contain_text(REVIEWER)
                check_mobile_layout(page)
            assert not errors, errors
    print("PASS recon-desk: handoff, 18-column CSV, named investigation, service restart, cross-day receipts and mobile layout")


if __name__ == "__main__":
    main()
