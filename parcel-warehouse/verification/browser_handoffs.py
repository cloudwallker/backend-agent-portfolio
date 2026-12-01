"""Verify a shift handoff, a stale operator, and a late proof of delivery in Chromium."""
from playwright.sync_api import expect, sync_playwright

from browser import PREVIEWS, service


def main():
    with service() as base, sync_playwright() as engine, engine.chromium.launch() as browser:
        page = browser.new_page(viewport={"width":1440,"height":1000},locale="zh-CN")
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(base)
        page.locator("#day").select_option("2026-11-16")
        page.get_by_role("button",name="运行诊断").click()
        for title, team in (("缺少超时到站扫描","运输调度"),("尚无有效签收","网点运营")):
            group = page.locator("#report-body details").filter(has_text=title)
            group.locator("summary").click()
            group.get_by_role("button",name="交接 ").first.click()
            page.get_by_label("负责班组",exact=True).select_option(team)
            page.get_by_role("button",name="进入工单").click()
            expect(page.locator("#case-detail")).to_contain_text(team)
            if team == "运输调度":
                page.get_by_role("link",name="查看来源诊断").click()
        detail = page.locator("#case-detail")
        expect(detail).to_contain_text("DEMO-1116-06")
        expect(detail).to_contain_text("当前履约 · 在途")
        permalink = page.url
        stale = browser.new_page(locale="zh-CN")
        stale.goto(permalink)
        expect(stale.locator("#case-detail")).to_contain_text("网点运营")
        page.get_by_label("处理意见").fill("网点已回传签收回单，请客户服务复核时效。")
        page.get_by_label("转入班组").select_option("客户服务")
        page.get_by_role("button",name="转交",exact=True).click()
        expect(detail).to_contain_text("转交 · 客户服务")
        stale.get_by_label("处理意见").fill("读取旧版本的操作")
        stale.get_by_role("button",name="结案",exact=True).click()
        expect(stale.locator("#error")).to_contain_text("工单已更新")
        expect(stale.locator("#case-detail")).to_contain_text("转交 · 客户服务")
        stale.close()

        page.get_by_role("button",name="导入扫描事件").click()
        dialog = page.locator("#import-dialog")
        dialog.get_by_role("button",name="迟到样例").click()
        expect(dialog.locator("#filename")).to_have_value("late-scans.csv")
        dialog.get_by_role("button",name="预览导入影响").click()
        dialog.get_by_role("button",name="提交导入").click()
        expect(dialog).not_to_be_visible()
        page.goto(permalink)
        expect(detail).to_contain_text("当前履约 · 准点签收")
        expect(detail).to_contain_text("待处理 · 客户服务")
        PREVIEWS.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(PREVIEWS/"handoff.png"),full_page=True,animations="disabled")

        page.set_viewport_size({"width":390,"height":844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_label("处理意见").fill("回单与承诺时限核对一致，完成跟进。")
        page.get_by_role("button",name="结案",exact=True).click()
        expect(detail).to_contain_text("已结案 · 客户服务")
        expect(page.get_by_label("工单状态", exact=True)).to_have_value("closed")
        page.reload()
        expect(detail).to_contain_text("完成跟进")
        page.get_by_role("link",name="查看来源诊断").click()
        expect(page.locator("#report-body")).to_contain_text("尚未签收 1 件")
        page.goto(permalink)
        page.get_by_label("处理意见").fill("补充复核记录")
        page.get_by_role("button",name="重新打开",exact=True).click()
        expect(detail).to_contain_text("重新打开 · 客户服务")
        expect(detail.locator(".case-history li")).to_have_count(4)
        assert not errors,errors
    print("PASS: parcel handoff, stale version, latest proof of delivery, audit and mobile reopen")


if __name__ == "__main__":
    main()
