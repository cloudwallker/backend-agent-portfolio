"""Check date-sensitive policy retrieval and immutable run evidence in Chromium."""
import os
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from runtime import ROOT, free_port, running


QUESTION = "在苏州住酒店，每晚住宿限额是多少？"
OLD_CLAUSE = "苏州酒店住宿每晚限额为480元。"
NEW_CLAUSE = "苏州酒店住宿每晚限额为530元。"


def import_version(page, title, clause, valid_from, valid_to):
    page.locator("nav [data-page=library]").click()
    page.locator("#title").fill(title)
    page.locator("#valid-from").fill(valid_from)
    page.locator("#valid-to").fill(valid_to)
    page.locator("#body").fill(clause)
    page.get_by_role("button", name="保存制度").click()
    expect(page.locator("#library-docs")).to_contain_text(title)
    expect(page.locator("#title")).to_have_value("")


def ask(page, day, question=QUESTION):
    page.locator("nav [data-page=ask]").click()
    page.locator("#question").fill(question)
    page.locator("#travel-date").fill(day)
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/runs")) as pending:
        page.locator("#run").click()
    assert pending.value.ok, pending.value.status
    expect(page.locator("#run")).to_be_enabled()
    expect(page.locator("#result")).to_be_visible()


def expect_evidence(page, clause, start, end):
    expect(page.locator("#verdict")).to_have_text("已有依据")
    expect(page.locator("#citations blockquote")).to_have_text([clause])
    expect(page.locator("#citations")).to_contain_text(start)
    expect(page.locator("#citations")).to_contain_text(end)
    expect(page.locator("#trace li")).to_have_count(4)


def expect_abstention(page):
    expect(page.locator("#verdict")).to_have_text("依据不足")
    expect(page.locator("#citations blockquote")).to_have_count(0)
    expect(page.locator("#citations")).to_contain_text("没有可引用的条款")


def main():
    port = free_port()
    with tempfile.TemporaryDirectory() as tmp, running(
        [os.environ.get("POLICY_PYTHON", sys.executable), "app.py", "--port", str(port)],
        ROOT / "policy-atlas", port, "/api/documents", {"POLICY_ATLAS_DB": str(Path(tmp) / "browser.db")}
    ) as base, sync_playwright() as automation:
        browser = automation.chromium.launch()
        page = browser.new_page(viewport={"width": 1376, "height": 1000}, device_scale_factor=1)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base)
        old_start, old_end = "2026-10-01", "2026-10-31"
        new_start, new_end = "2026-11-02", "2026-11-30"
        old_title = "苏州分公司差旅标准 · 十月版"
        new_title = "苏州分公司差旅标准 · 十一月版"
        import_version(page, old_title, OLD_CLAUSE, old_start, old_end)
        import_version(page, new_title, NEW_CLAUSE, new_start, new_end)

        for day in (old_start, old_end):
            ask(page, day)
            expect_evidence(page, OLD_CLAUSE, old_start, old_end)
            expect(page.locator("#answer")).to_contain_text("480元")
        old_answer = page.locator("#answer").inner_text()
        old_trace = page.locator("#trace").inner_text()
        for day in ("2026-09-30", "2026-11-01", "2026-12-01", ""):
            ask(page, day)
            expect_abstention(page)
        expect(page.locator("#answer")).to_contain_text("请补充出差日期")
        for day in (new_start, new_end):
            ask(page, day)
            expect_evidence(page, NEW_CLAUSE, new_start, new_end)
            expect(page.locator("#answer")).to_contain_text("530元")
            expect(page.locator("#run-meta")).to_contain_text(day)
        previews = Path(__file__).resolve().parent / "previews"
        previews.mkdir(exist_ok=True)
        page.screenshot(path=str(previews / "policy-atlas.png"), animations="disabled")
        page.locator("#citations button").click()
        expect(page.locator("#doc-detail")).to_contain_text(new_title)
        expect(page.locator("#doc-detail")).to_contain_text(NEW_CLAUSE)

        # A later conflicting import must not rewrite an earlier run snapshot.
        import_version(page, "苏州补充标准", "苏州酒店住宿每晚限额为510元。", old_start, old_end)
        page.reload()
        page.locator("nav [data-page=history]").click()
        page.locator("#history-list button").filter(has_text=QUESTION).filter(has_text=old_end).click()
        expect(page.locator("#travel-date")).to_have_value(old_end)
        expect(page.locator("#run-meta")).to_contain_text(old_end)
        expect_evidence(page, OLD_CLAUSE, old_start, old_end)
        assert page.locator("#answer").inner_text() == old_answer
        assert page.locator("#trace").inner_text() == old_trace
        ask(page, old_end)
        expect(page.locator("#verdict")).to_have_text("条款待核")
        expect(page.locator("#citations")).to_contain_text("510元")
        expect(page.locator("#citations")).to_contain_text(OLD_CLAUSE)
        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.locator("#question")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        ask(page, new_start, "宠物寄养每天可以报销多少钱？")
        expect_abstention(page)
        assert not errors, errors
        browser.close()
    print("PASS policy-atlas: dated imports, inclusive bounds, coverage gaps, citations, "
          "immutable replay, overlapping conflict and mobile query")


if __name__ == "__main__":
    main()
