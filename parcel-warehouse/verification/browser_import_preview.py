"""Exercise preview, cancel, edit, stale confirmation and accepted delivery from a real browser."""

import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from acceptance import FIELDS, request, server
from browser import PREVIEWS
from import_preview_acceptance import DAY, IMPORT, fixture, scan


def main():
    initial, late = fixture()
    with tempfile.TemporaryDirectory() as directory, server(Path(directory) / "browser.sqlite") as base, \
            sync_playwright() as engine, engine.chromium.launch() as browser:
        request(base, IMPORT, initial)
        page = browser.new_page(viewport={"width": 1440, "height": 1140}, locale="zh-CN")
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(base + "#ingest")
        page.locator("#open-import").click()
        page.locator("#csv-file").set_input_files({"name": late["filename"], "mimeType": "text/csv", "buffer": late["csv"].encode()})
        page.get_by_role("button", name="预览导入影响").click()
        expect(page.locator("#import-days tr")).to_have_count(2)
        expect(page.locator("#import-days")).to_contain_text("100.00% → 100.00%")
        assert page.locator("#import-counts strong").all_text_contents() == ["3", "3", "2", "3"]
        page.locator("#import-line-count").click()
        expect(page.locator("#import-rows tr")).to_have_count(8)
        expect(page.locator("#import-rows")).to_contain_text("同一 event_id 已有不同内容")
        PREVIEWS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(PREVIEWS / "scan-import-preview.png"), animations="disabled")
        page.keyboard.press("Escape")
        expect(page.locator("#import-dialog")).not_to_be_visible()
        assert len(request(base, "/api/dashboard")[1]["batches"]) == 1
        page.locator("#open-import").click()
        held = []
        page.route("**/api/import-previews", lambda route: held.append(route), times=1)
        with page.expect_request("**/api/import-previews"):
            page.get_by_role("button", name="预览导入影响").click()
        page.keyboard.press("Escape")
        page.locator("#open-import").click()
        with page.expect_response("**/api/import-previews"):
            held[0].fulfill(response=held[0].fetch())
        expect(page.locator("#import-review")).not_to_be_visible()
        page.get_by_role("button", name="预览导入影响").click()
        page.get_by_role("button", name="返回修改").click()
        page.locator("#filename").fill("班次修订.csv")
        expect(page.get_by_role("button", name="提交导入")).to_have_count(0)
        page.get_by_role("button", name="预览导入影响").click()
        expect(page.locator("#import-source")).to_contain_text("班次修订.csv")
        newer = dict(zip(FIELDS, scan("B-NEW", "B", "ARRIVED", DAY + "T16:00")))
        request(base, "/api/streams/review-ui/chunks", {"offset": 0, "events": [newer]})
        page.get_by_role("button", name="提交导入").click()
        expect(page.locator("#import-error")).to_contain_text("重新预览")
        expect(page.locator("#filename")).to_have_value("班次修订.csv")
        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_role("button", name="预览导入影响").click()
        expect(page.locator("#import-days")).to_contain_text("v2 → v3")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert page.locator("#import-dialog").evaluate("e => e.scrollWidth <= e.clientWidth")
        page.get_by_role("button", name="提交导入").click()
        expect(page.locator("#notice")).to_contain_text("写入 3 行，重复 2 行，隔离 3 行")
        expect(page.locator("#batches tr")).to_have_count(3)
        assert not errors, errors
    print("Browser passed: live preview, physical row evidence, cancel, edit, conflict, mobile confirmation.")


if __name__ == "__main__":
    main()
