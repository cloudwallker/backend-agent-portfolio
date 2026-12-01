"""Exercise a policy update and replay a selected signed version in Chromium."""
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from measure_stay_bills import start
from measure_stay_preview import BILL, REFERENCE, conflict, correct, same_cap, seed
from runtime import ROOT, request


def main():
    with tempfile.TemporaryDirectory() as tmp, start(Path(tmp) / "desk.db") as base, sync_playwright() as pw:
        signed = seed(base)
        correct(base)
        request(base, "/api/stays", {**BILL, "reference": "UNSIGNED"}, expected=(201,))
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1250, "height": 1000}, device_scale_factor=1)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(base)
        page.get_by_role("link", name="住宿账单预审").click()
        page.locator("#reference").fill("UNSIGNED")
        page.locator("#lookup").click()
        expect(page.locator("#handover-form")).to_be_visible()
        expect(page.locator("#preview")).to_be_hidden()
        page.locator("#reference").fill(REFERENCE)
        page.locator("#lookup").click()
        page.get_by_role("button", name="按现行资料试算").click()
        expect(page.locator("#preview-context")).to_contain_text("第 2 版")
        expect(page.locator("#preview-summary")).to_contain_text("1306.24 元")
        page.locator("#previous").click()
        expect(page.locator("#policy-preview")).to_be_hidden()
        page.locator("#preview").click()
        expect(page.locator("#preview-context")).to_contain_text("第 1 版")
        expect(page.locator("#preview-summary")).to_contain_text("差额 0.00 元")
        expect(page.locator(".preview-label.unchanged")).to_have_count(3)
        same_cap(base)
        page.locator("#preview").click()
        expect(page.locator(".preview-label.evidence_changed")).to_have_count(2)
        expect(page.locator("#preview-summary")).to_contain_text("试算可报 1350.00 元")
        conflict(base)
        page.locator("#preview").click()
        expect(page.locator(".preview-label.needs_review")).to_have_count(1)
        expect(page.locator("#preview-summary")).to_contain_text("现行可报合计及差额待核实（1 晚）")
        expect(page.locator("#preview-next")).to_contain_text("补齐依据")
        sides = page.locator("#preview-nights article").last.locator(".revision-pair > div")
        expect(sides.nth(1)).to_contain_text("条款冲突")
        expect(sides.nth(1).locator("blockquote")).to_have_count(3)
        expect(sides.nth(0)).to_contain_text("可报 430.00 元")
        expect(sides.nth(0).get_by_role("link")).to_have_attribute("href", "/api/runs/" + signed["nights"][-1]["run_id"])
        with page.expect_popup() as original:
            sides.nth(0).get_by_role("link").click()
        original.value.wait_for_load_state()
        expect(original.value.locator("body")).to_contain_text(signed["nights"][-1]["run_id"])
        original.value.close()
        page.locator("#policy-preview").screenshot(path=str(ROOT / "verification/previews/stay-policy-preview.png"),
                                                  animations="disabled")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("#latest").click()
        expect(page.locator("#policy-preview")).to_be_hidden()
        page.locator("#reviewer").fill("驻点复核岗")
        page.locator("#reason").fill("财务回查当前通知，在最新版登记第三晚条款冲突。")
        page.locator("#submit").click()
        expect(page.locator("#result-title")).to_contain_text("第 3 版")
        expect(page.locator("#handover-status")).to_contain_text("1 晚待核实")
        expect(page.locator("#preview")).to_be_hidden()
        assert not errors, errors
        browser.close()
    print("PASS: unsigned bill, selected archived revision, three policy states, evidence replay, explicit recheck, mobile viewport")


if __name__ == "__main__":
    main()
