"""Exercise the lodging bill desk on desktop and narrow screens."""
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright
from measure_stay_bills import ROOT, start


def exercise():
    with tempfile.TemporaryDirectory() as temp, start(Path(temp) / "stays.db") as base, sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width":1200,"height":950}, device_scale_factor=1)
        page.goto(base)
        page.get_by_role("link", name="住宿账单预审").click()
        page.locator("#sample").click()
        page.locator("#submit").click()
        expect(page.locator("#summary")).to_contain_text("已核实超额 0.01 元")
        expect(page.locator("#summary")).to_contain_text("待核实 1 晚")
        expect(page.locator("#lines article")).to_have_count(3)
        page.reload()
        page.locator("#reference").fill("TR-SAMPLE-01")
        page.locator("#lookup").click()
        expect(page.locator("#result-title")).to_contain_text("第 1 版")
        page.locator("#result").scroll_into_view_if_needed()
        page.screenshot(path=str(ROOT / "verification/previews/stay-bill.png"), animations="disabled")
        page.set_viewport_size({"width":390, "height":844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator(".night-row").first.locator("[data-key=amount]").fill("628.50")
        page.locator("#reviewer").fill("费用复核岗")
        page.locator("#reason").fill("酒店出具更正水单，核对北京首晚实付。")
        page.locator("#submit").click()
        expect(page.locator("#result-title")).to_contain_text("第 2 版")
        expect(page.locator("#differences")).to_contain_text("650.01 元")
        expect(page.locator("#differences")).to_contain_text("628.50 元")
        expect(page.locator("#summary")).to_contain_text("已核实超额 0.00 元")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.set_viewport_size({"width":1200, "height":950})
        page.locator("#result-title").evaluate("e => e.scrollIntoView({block:'start'})")
        page.locator("#result").screenshot(path=str(ROOT / "verification/previews/stay-recheck.png"), animations="disabled")
        page.locator("#previous").click()
        expect(page.locator("#summary")).to_contain_text("已核实超额 0.01 元")
        page.locator("#latest").click()
        expect(page.locator("#result-title")).to_contain_text("第 2 版")
        browser.close()
    print("PASS browser: nightly bill submission, lookup, replay and narrow layout")


if __name__ == "__main__":
    exercise()

