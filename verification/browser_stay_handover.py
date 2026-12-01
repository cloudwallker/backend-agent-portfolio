"""Verify finance handover, correction replay and downloadable CSV in Chromium."""
import csv
import io
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from measure_stay_bills import BILL, RULES, start
from runtime import ROOT, request


def change(page, amount, note):
    page.locator(".night-row [data-key=amount]").first.fill(amount)
    page.locator("#reviewer").fill("住宿复核岗")
    page.locator("#reason").fill(note)
    page.locator("#submit").click()


def handover(page, reviewer):
    page.locator("#handover-reviewer").fill(reviewer)
    page.locator("#handover-form button").click()
    expect(page.locator("#handover-view")).to_be_visible()


def main():
    with tempfile.TemporaryDirectory() as tmp, start(Path(tmp)/"browser.sqlite") as base, sync_playwright() as pw:
        for title, body, begin, end in RULES:
            request(base,"/api/documents",{"title":title,"body":body,"valid_from":begin,"valid_to":end})
        request(base,"/api/stays",BILL)
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width":1200,"height":960},device_scale_factor=1)
        errors = []
        page.on("pageerror",lambda exc: errors.append(str(exc)))
        page.goto(base)
        page.get_by_role("link",name="住宿账单预审").click()
        page.locator("#reference").fill(BILL["reference"])
        page.locator("#lookup").click()
        expect(page.locator("#handover-status")).to_contain_text("1 晚待核实")
        expect(page.locator("#handover-form")).to_be_hidden()
        request(base,"/api/documents",{"title":"黄石驻点住宿办法","body":"黄石住宿每晚限额为365元。"})
        change(page,"450.01","补齐黄石制度，复核原入住日期。")
        expect(page.locator("#handover-form")).to_be_visible()
        page.locator(".night-row [data-key=amount]").first.fill("441.00")
        page.locator("#handover-reviewer").fill("费用交接岗")
        page.locator("#handover-form button").click()
        expect(page.locator("#message")).to_contain_text("输入明细已变化")
        page.locator(".night-row [data-key=amount]").first.fill("450.01")
        handover(page,"费用交接岗")
        expect(page.locator("#handover-change")).to_contain_text("1290.20 元")
        change(page,"449.50","核对酒店第三联水单。")
        expect(page.locator("#result-title")).to_contain_text("第 3 版")
        change(page,"444.99","收到更正水单，按 444.99 元核算晋中首晚。")
        expect(page.locator("#result-title")).to_contain_text("第 4 版")
        handover(page,"晚班交接岗")
        expect(page.locator("#handover-status")).to_contain_text("更正交接")
        expect(page.locator("#handover-change")).to_contain_text("替代第 2 版交接")
        expect(page.locator("#handover-change")).to_contain_text("-5.01 元")
        expect(page.locator("#handover-rows article")).to_have_count(3)
        expect(page.locator("#handover-rows")).to_contain_text("黄石驻点住宿办法")
        with page.expect_download() as downloaded:
            page.locator("#handover-file").click()
        download = downloaded.value
        assert download.suggested_filename == "stay-TR-017-v4.csv"
        content = list(csv.DictReader(io.StringIO(Path(download.path()).read_text(encoding="utf-8-sig"))))
        assert content[-1]["本次可报变动（元）"]=="-5.01" and content[-1]["政策内可报（元）"]=="1285.19"
        page.locator("#handover-panel").screenshot(path=str(ROOT/"verification/previews/stay-finance-handover.png"),
                                                  animations="disabled")
        page.set_viewport_size({"width":390,"height":844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("#previous").click()
        expect(page.locator("#handover-status")).to_contain_text("此版未交接")
        page.locator("#previous").click()
        expect(page.locator("#handover-status")).to_contain_text("首次交接")
        expect(page.locator("#handover-change")).to_contain_text("1290.20 元")
        page.locator("#latest").click()
        expect(page.locator("#handover-change")).to_contain_text("-5.01 元")
        assert not errors,errors
        browser.close()
    print("PASS: pending, unsigned edits, first handover, superseding handover, exported delta, historical replay, 390px layout")


if __name__ == "__main__":
    main()
