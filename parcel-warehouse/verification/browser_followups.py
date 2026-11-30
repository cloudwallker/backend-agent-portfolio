"""Drive the full deadline queue through its second page, late receipt and case provenance."""
from playwright.sync_api import expect, sync_playwright

from browser import PREVIEWS, service


def main():
    with service() as base, sync_playwright() as engine, engine.chromium.launch() as browser:
        page=browser.new_page(viewport={"width":1440,"height":1000},locale="zh-CN")
        errors=[]
        page.on("pageerror",lambda error:errors.append(str(error)))
        page.goto(base+"#followups")
        expect(page.locator("#queue-stamp")).to_contain_text("查询时刻")
        page.get_by_role("button",name="导入催办样例").click()
        expect(page.locator("#queue-counts")).to_have_text("已超时 8 件　·　临期 2 件")
        expect(page.locator("#queue-rows tr")).to_have_count(5)
        expect(page.locator("#queue-range")).to_contain_text("1–5")
        page.get_by_role("button",name="下一页").click()
        expect(page.locator("#queue-range")).to_contain_text("6–10")
        expect(page.locator("#queue-rows")).to_contain_text("超时 60 分钟")
        expect(page.locator("#queue-rows")).to_contain_text("距到期 20 分钟")
        PREVIEWS.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(PREVIEWS/"followups.png"),full_page=True,animations="disabled")
        page.get_by_role("button",name="交接 QUEUE-008").click()
        page.get_by_label("负责班组",exact=True).select_option("网点运营")
        page.get_by_role("button",name="进入工单").click()
        detail=page.locator("#case-detail")
        expect(detail).to_contain_text("当前履约 · 在途")
        case_url=page.url
        page.get_by_role("link",name="查看来源诊断").click()
        report=page.locator("#report-body")
        expect(report).to_contain_text("催办取证")
        expect(report).to_contain_text("临期窗口 30 分钟")
        report.locator("summary").click()
        expect(report).to_contain_text("QUEUE-008-A")
        expect(report).to_contain_text("东城配送站")
        report.get_by_role("button",name="批次 2 / 行 17",exact=True).click()
        expect(page.locator("#batch-dialog")).to_contain_text("followup-scans.csv")
        page.locator("#batch-dialog").get_by_role("button",name="关闭").click()
        source_url=page.url

        page.set_viewport_size({"width":390,"height":844})
        page.get_by_role("link",name="签收催办",exact=True).click()
        page.get_by_role("button",name="补录样例回单").click()
        expect(page.locator("#queue-counts")).to_have_text("已超时 7 件　·　临期 2 件")
        page.get_by_role("button",name="下一页").click()
        expect(page.locator("#queue-range")).to_contain_text("6–9")
        expect(page.locator("#queue-rows")).not_to_contain_text("QUEUE-008")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.goto(case_url)
        expect(detail).to_contain_text("当前履约 · 准点签收")
        expect(detail).to_contain_text("待处理 · 网点运营")
        page.goto(source_url)
        expect(report).to_contain_text("超时未签收")
        assert not errors,errors
    print("PASS: fixed queue pages, eighth parcel, proof of delivery, case replay and narrow screen")


if __name__ == "__main__":
    main()
