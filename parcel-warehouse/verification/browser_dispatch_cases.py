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
        queue = page.locator("#dispatch-case-rows")
        queue.get_by_role("button", name="F", exact=True).click()
        page.locator("#dispatch-reviewer").fill("网点复核岗")
        page.locator("#dispatch-review-note").fill("对照本站当日发运来源与上游清单。")
        page.get_by_role("button", name="核验快照并办结").click()
        expect(page.locator("#dispatch-review-error")).to_contain_text("建单之后")
        page.locator("#dispatch-case-close").click()
        page.locator("#manifest-late").click()
        expect(page.locator("#manifest-summary")).to_contain_text("5 / 6")
        queue.get_by_role("button", name="F", exact=True).click()
        page.locator("#dispatch-reviewer").fill("网点复核岗")
        page.locator("#dispatch-review-note").fill("补传批次中 F 的始发扫描与原清单第 7 行相符。")
        page.get_by_role("button", name="核验快照并办结").click()
        expect(page.locator("#dispatch-receipt")).to_contain_text("DISPATCH-F")
        expect(page.locator("#dispatch-case-proof")).to_contain_text("原快照没有当日发运扫描")
        page.screenshot(path=str(PREVIEWS / "dispatch-case-resolution.png"), animations="disabled")
        page.locator("#dispatch-case-close").click()
        expect(queue.locator("tr")).to_have_count(2)
        page.reload()
        page.locator("#dispatch-case-state").select_option("closed")
        queue.get_by_role("button", name="F", exact=True).click()
        expect(page.locator("#dispatch-receipt")).to_contain_text("网点复核岗")
        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.locator("#dispatch-receipt")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("#dispatch-case-close").click()
        page.set_viewport_size({"width": 1360, "height": 900})
        page.locator("#open-import").click()
        page.locator("#filename").fill("西城首发补传.csv")
        page.locator("#csv").fill("event_id,parcel_id,kind,occurred_at,promised_at,station\n"
                                  "WEST-X,X,SHIPPED,2026-11-07T07:30:00+08:00,2026-11-07T23:00:00+08:00,西城集货站\n")
        page.get_by_role("button", name="预览导入影响").click()
        page.get_by_role("button", name="提交导入").click()
        expect(page.locator("#import-dialog")).not_to_be_visible()
        page.goto(base + "#manifests")
        page.locator("#manifest-freeze").click()
        expect(page.locator("#manifest-rows tr").filter(has=page.get_by_role("cell",name="X",exact=True))).to_have_count(0)
        page.locator("#dispatch-case-state").select_option("open")
        queue.get_by_role("button", name="X", exact=True).click()
        page.locator("#dispatch-reviewer").fill("运输复核岗")
        page.locator("#dispatch-review-note").fill("已核实西城的首发补传与原计划外运单为同件。")
        page.get_by_role("button", name="核验快照并办结").click()
        expect(page.locator("#dispatch-receipt")).to_contain_text("首发归属更正")
        expect(page.locator("#dispatch-case-proof")).to_contain_text("DISPATCH-X")
        expect(page.locator("#dispatch-receipt")).to_contain_text("西城首发补传.csv 第 2 行 · WEST-X")
        assert not errors, errors
    print("PASS exception intake, stale check refusal, evidence-backed closure and narrow-screen replay")


if __name__ == "__main__":
    main()

