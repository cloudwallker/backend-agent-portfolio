"""Run the reconciliation UI against an isolated file database using Chromium."""

import json
import secrets
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from runtime import ROOT, free_port, java_binary, running


PREVIEW = ROOT / "verification" / "previews" / "recon-desk.png"
REVIEWER = "月结复核员"


def check_mobile_layout(page):
    page.set_viewport_size({"width": 390, "height": 844})
    widths = page.evaluate("""() => ({
        content: document.documentElement.scrollWidth, viewport: innerWidth
    })""")
    assert widths["content"] <= widths["viewport"] + 1, widths


def exercise(page, token):
    batch_name = "华东直营网点 · 月末清算"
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
    expect(page.locator("#open")).to_have_text("2")
    expect(page.locator("#trace")).to_contain_text(note)
    expect(page.locator("#trace")).to_contain_text(REVIEWER)
    expect(page.locator("#rows tr")).to_have_count(6)
    PREVIEW.parent.mkdir(exist_ok=True)
    page.screenshot(path=str(PREVIEW), animations="disabled")

    check_mobile_layout(page)
    page.get_by_role("button", name="已处理", exact=True).click()
    expect(page.locator("#rows tr")).to_have_count(1)
    expect(row).to_be_visible()
    details = row.get_by_role("button")
    details.scroll_into_view_if_needed()
    details.click()
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text(note)
    expect(dialog).to_contain_text(REVIEWER)
    dialog.get_by_role("button", name="关闭").click()
    page.get_by_role("button", name="待复核", exact=True).click()
    expect(page.locator("#rows tr")).to_have_count(2)
    check_mobile_layout(page)


def main():
    project = ROOT / "recon-desk"
    jars = list((project / "target").glob("*.jar"))
    if len(jars) != 1:
        raise RuntimeError("请先在 recon-desk 目录运行 mvn package。")
    with tempfile.TemporaryDirectory(prefix="recon-browser-") as temporary:
        port = free_port()
        data = (Path(temporary) / "ledger").as_posix()
        command = [java_binary(), "-jar", str(jars[0]), f"--server.port={port}",
                   f"--spring.datasource.url=jdbc:h2:file:{data}"]
        token = secrets.token_urlsafe(32)
        env = {"RECON_REVIEWERS_JSON": json.dumps({REVIEWER: token}, ensure_ascii=False)}
        with running(command, project, port, "/api/batches", env) as base, sync_playwright() as p:
            with p.chromium.launch() as browser:
                page = browser.new_page(viewport={"width": 1440, "height": 980},
                                        locale="zh-CN", device_scale_factor=1)
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(base)
                exercise(page, token)
                assert not errors, errors
    print("PASS recon-desk: import, reconciliation, reviewer sign-in/out, attribution, replay and mobile layout")


if __name__ == "__main__":
    main()
