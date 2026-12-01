"""Verify the incoming shift can find, inspect and close work without knowing a snapshot ID."""
from playwright.sync_api import expect, sync_playwright

from acceptance import upload
from browser import PREVIEWS, service
from shift_queue_acceptance import CUTOFF, FIRST, OTHER, STATION, TEAM, build_plan, fixture


def main():
    with service() as base, sync_playwright() as engine, engine.chromium.launch() as browser:
        fixture(base, oldest_count=3)
        build_plan(base, "临江分拨站", FIRST, [f"LJ-{n:03}" for n in range(30)])
        page = browser.new_page(viewport={"width": 1440, "height": 920}, locale="zh-CN")
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base+"#shifts")
        page.locator("#shift-station").select_option(STATION)
        page.locator("#shift-day").fill(CUTOFF)
        page.locator("#shift-team").select_option(TEAM)
        page.get_by_role("button",name="查询待办").click()
        rows = page.locator("#shift-rows tr")
        expect(rows).to_have_count(7)
        expect(rows.first).to_contain_text("2 天")
        expect(rows.last).to_contain_text("0 天")
        page.screenshot(path=str(PREVIEWS / "team-backlog.png"), animations="disabled")
        page.locator("#shift-min").fill("2")
        page.get_by_role("button",name="查询待办").click()
        expect(rows).to_have_count(3)
        row = rows.filter(has=page.get_by_role("cell",name="QB-001",exact=True))
        row.get_by_role("link").click()
        expect(page.locator("#manifest-stamp")).to_contain_text("班组交接清单.csv")
        expect(page.locator("#manifest-pick option:checked")).to_contain_text(FIRST)
        page.go_back()
        expect(page.locator("#shift-min")).to_have_value("2")
        expect(page.locator("#shift-day")).to_have_value(CUTOFF)
        row.get_by_role("button").click()
        expect(page.locator("#dispatch-review-source")).to_contain_text("当日缺扫")
        page.locator("#dispatch-case-close").click()
        upload(base,[("QB-SIGNED","QB-001","SHIPPED",FIRST+"T13:00:00+08:00",CUTOFF+"T18:00:00+08:00",STATION)],
               "青桥迟到扫描.csv")
        row.get_by_role("button").click()
        expect(page.locator("#dispatch-review-source")).to_contain_text("本站已扫")
        page.locator("#dispatch-reviewer").fill("早班复核岗")
        page.locator("#dispatch-review-note").fill("晚到发运记录已与前班应发清单逐行核对。")
        page.get_by_role("button",name="核验快照并办结").click()
        expect(page.locator("#dispatch-receipt")).to_contain_text("青桥迟到扫描.csv")
        page.locator("#dispatch-case-close").click()
        expect(rows).to_have_count(2)
        expect(row).to_have_count(0)
        page.locator("#shift-team").select_option("运输调度")
        expect(rows).to_have_count(1)
        expect(rows.first).to_contain_text("QB-R")
        page.locator("#shift-team").select_option(TEAM)
        page.locator("#shift-station").select_option(OTHER)
        expect(rows.first).to_contain_text("NG-1")
        page.locator("#shift-station").select_option("临江分拨站")
        expect(rows).to_have_count(25)
        page.locator("#shift-next").click()
        expect(rows).to_have_count(5)
        expect(rows.first).to_contain_text("LJ-025")
        page.locator("#shift-prev").click()
        expect(rows).to_have_count(25)
        page.set_viewport_size({"width":390,"height":844})
        expect(page.locator("#shift-station")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
    print("PASS cross-day filters, source deep link, current check, completed queue removal, paging and mobile width")


if __name__ == "__main__":
    main()

