"""Check the dispatch operator journey in Chromium, including both evidence sources and old versions."""
from playwright.sync_api import expect, sync_playwright

from browser import PREVIEWS, service


def main():
    with service() as base, sync_playwright() as engine, engine.chromium.launch() as browser:
        page = browser.new_page(viewport={"width":1440,"height":1000}, locale="zh-CN")
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base + "#manifests")
        page.get_by_role("button", name="载入交班样例").click()
        summary = page.locator("#manifest-summary")
        expect(summary).to_contain_text("4 / 6")
        rows = page.locator("#manifest-rows tr")
        expect(rows).to_have_count(7)
        page.locator("#manifest-filter").select_option("issues")
        expect(rows).to_have_count(3)
        e = rows.filter(has=page.get_by_role("cell",name="E",exact=True))
        f = rows.filter(has=page.get_by_role("cell",name="F",exact=True))
        x = rows.filter(has=page.get_by_role("cell",name="X",exact=True))
        expect(e).to_contain_text("松山湖集货站")
        expect(f).to_contain_text("无当日发运扫描")
        expect(x).to_contain_text("计划外")
        PREVIEWS.mkdir(exist_ok=True)
        page.screenshot(path=str(PREVIEWS/"dispatch-manifest.png"),animations="disabled",full_page=True)
        f.get_by_role("button",name="清单行 7").click()
        expect(page.locator("#manifest-line")).to_contain_text("南城发运计划.csv")
        expect(page.locator("#manifest-line code")).to_have_text("F")
        page.locator("#manifest-line-close").click()
        for row, shipment in [(e,"DISPATCH-E"),(x,"DISPATCH-X")]:
            row.get_by_role("button",name="批次",exact=False).click()
            expect(page.locator("#batch-dialog")).to_contain_text("dispatch-scans.csv")
            expect(page.locator("#batch-dialog")).to_contain_text(shipment)
            page.locator("#close-batch").click()
        page.get_by_role("button",name="补录 F 的发运").click()
        expect(summary).to_contain_text("5 / 6")
        expect(rows).to_have_count(2)
        history = page.locator("#manifest-history button")
        expect(history).to_have_count(2)
        history.last.click()
        expect(summary).to_contain_text("4 / 6")
        page.set_viewport_size({"width":390,"height":844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("button",name="导入应发清单").click()
        expect(page.locator("#manifest-base")).to_contain_text("当前为 V1")
        page.locator("#manifest-file").set_input_files({"name":"shift-v2.csv","mimeType":"text/csv",
            "buffer":b"parcel_id\nA\nB\nC\nD\nE\nF\nG\n"})
        expect(page.locator("#manifest-csv")).to_have_value("parcel_id\nA\nB\nC\nD\nE\nF\nG\n")
        page.get_by_role("button",name="保存清单版本").click()
        expect(page.locator("#manifest-dialog")).not_to_be_visible()
        page.get_by_role("button",name="核对并保存快照").click()
        expect(summary).to_contain_text("5 / 7")
        page.get_by_role("button",name="载入交班样例").click()
        expect(page.locator("#manifest-freeze")).to_be_enabled()
        expect(page.locator("#manifest-example")).to_be_enabled()
        expect(summary).to_contain_text("5 / 7")
        page.reload()
        expect(summary).to_contain_text("5 / 7")
        pick = page.locator("#manifest-pick")
        expect(pick.locator("option")).to_have_count(2)
        pick.select_option(label="南城集货站 · 2026-11-07 · V1")
        expect(summary).to_contain_text("5 / 6")
        expect(page.get_by_role("button",name="核对并保存快照")).to_be_disabled()
        history.last.click()
        expect(summary).to_contain_text("4 / 6")
        expect(page.locator("#manifest-error")).not_to_be_visible()
        assert not errors, errors
    print("PASS: sample, late scan, plan and scan citations, V2 file import, V1 history, 390px viewport")


if __name__ == "__main__":
    main()
