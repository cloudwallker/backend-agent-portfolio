"""Exercise dispatch exception routing in the operator UI."""
from playwright.sync_api import expect, sync_playwright

from browser import PREVIEWS, service


def intake(page):
    page.get_by_role("button", name="载入交班样例").click()
    page.locator("#dispatch-open-cases").click()
    rows = page.locator("#dispatch-case-rows tr")
    expect(rows).to_have_count(3)
    expect(rows.filter(has_text="异站已扫")).to_contain_text("运输调度")
    page.locator("#dispatch-case-rows").get_by_role("button", name="F", exact=True).click()
    expect(page.locator("#dispatch-case-proof")).to_contain_text("原快照没有当日发运扫描")
    page.locator("#dispatch-case-close").click()
    page.locator("#dispatch-open-cases").click()
    expect(page.locator("#dispatch-work-message")).to_contain_text("3 张工单")
    page.locator("#dispatch-work").scroll_into_view_if_needed()
    page.screenshot(path=str(PREVIEWS / "dispatch-case-intake.png"), animations="disabled")
    page.reload()
    expect(rows).to_have_count(3)


def main():
    with service() as base, sync_playwright() as engine, engine.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": 1360, "height": 900}, locale="zh-CN")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(base + "#manifests")
        intake(page)
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
    print("PASS dispatch discrepancy intake, evidence, restart of page and narrow viewport")


if __name__ == "__main__":
    main()

