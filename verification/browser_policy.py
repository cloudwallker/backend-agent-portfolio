"""Exercise dated retrieval, manual review and immutable evidence in Chromium."""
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


def ask(page, day, question=QUESTION, role=""):
    page.locator("nav [data-page=ask]").click()
    page.locator("#question").fill(question)
    page.locator("#travel-date").fill(day)
    page.locator("#applicant-role").fill(role)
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
        conflict_answer = page.locator("#answer").inner_text()
        conflict_sources = page.locator("#citations").inner_text()
        conflict_trace = page.locator("#trace").inner_text()
        page.get_by_role("button", name="提交人工复核").click()
        expect(page.locator("#review-state")).to_have_text("待处理")
        page.locator("nav [data-page=reviews]").click()
        expect(page.locator("#queue-count")).to_have_text("待处理 1 单")
        page.locator("#queue-list button").filter(has_text=QUESTION).click()
        expect(page.locator("#replay-title")).to_have_text("复核单详情")
        expect(page.locator("#review-form")).to_be_visible()
        page.locator("#reviewer").fill("差旅复核岗")
        page.locator("#review-decision").select_option("request_documents")
        opinion = "两份制度在出差当天同时有效。请补充发布部门对适用范围的书面说明，再核定住宿金额。"
        page.locator("#review-note").fill(opinion)
        page.get_by_role("button", name="保存意见并办结").click()
        expect(page.locator("#review-state")).to_have_text("已办结")
        page.locator("#back-to-list").click()
        expect(page.locator("#queue-count")).to_have_text("待处理 0 单")
        page.locator("#queue-state").select_option("resolved")
        expect(page.locator("#queue-count")).to_have_text("已办结 1 单")
        page.locator("#queue-list button").filter(has_text=QUESTION).click()
        expect(page.locator("#review-outcome")).to_have_text("要求补充材料")
        expect(page.locator("#review-meta")).to_contain_text("差旅复核岗")
        expect(page.locator("#review-opinion")).to_have_text(opinion)
        assert page.locator("#answer").inner_text() == conflict_answer
        assert page.locator("#citations").inner_text() == conflict_sources
        assert page.locator("#trace").inner_text() == conflict_trace
        page.locator("#result summary").click()
        page.evaluate("window.scrollTo(0,0)")
        previews = Path(__file__).resolve().parent / "previews"
        previews.mkdir(exist_ok=True)
        page.screenshot(path=str(previews / "policy-atlas.png"), animations="disabled")

        page.reload()
        page.locator("nav [data-page=history]").click()
        page.locator("#history-list button").filter(has_text="复核已办结").click()
        expect(page.locator("#review-opinion")).to_have_text(opinion)
        expect(page.locator("#review-form")).to_be_hidden()
        expect(page.locator("#verdict")).to_have_text("条款待核")
        page.set_viewport_size({"width": 390, "height": 844})
        ask(page, new_start, "宠物寄养每天可以报销多少钱？")
        expect_abstention(page)
        page.locator("#open-review").click()
        expect(page.locator("#review-form")).to_be_visible()
        page.locator("nav [data-page=reviews]").click()
        expect(page.locator("#queue-list")).to_contain_text("宠物寄养")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.set_viewport_size({"width": 1376, "height": 1040})
        role_question = "宁波出差住宿每晚限额是多少？"
        lead_rule = "宁波出差住宿每晚限额为560元，仅适用于项目负责人，实习生除外。"
        staff_rule = "宁波出差住宿每晚限额为420元，仅适用于正式员工。"
        import_version(page, "宁波项目差旅细则", lead_rule, old_start, old_end)
        import_version(page, "宁波员工住宿标准", staff_rule, old_start, old_end)
        ask(page, old_end, role_question)
        expect_abstention(page)
        expect(page.locator("#answer")).to_contain_text("请补充或确认")
        expect(page.locator("#scope-records")).to_contain_text("排除：实习生")
        page.locator("nav [data-page=history]").click()
        page.locator("#history-list button").filter(has_text=role_question).click()
        expect(page.locator("#clarify-role")).to_be_visible()
        if page.locator("#result details").get_attribute("open") is not None:
            page.locator("#result summary").click()
        page.evaluate("window.scrollTo(0,0)")
        page.screenshot(path=str(previews / "policy-audience.png"), animations="disabled")
        page.locator("#clarify-role").click()
        expect(page.locator("#applicant-role")).to_be_focused()
        expect(page.locator("#question")).to_have_value(role_question)
        expect(page.locator("#travel-date")).to_have_value(old_end)
        page.locator("#applicant-role").fill("项目负责人")
        page.locator("#run").click()
        expect(page.locator("#scope-role")).to_have_text("项目负责人")
        expect(page.locator("#verdict")).to_have_text("已有依据")
        expect(page.locator("#citations blockquote")).to_have_text([lead_rule])
        ask(page, old_end, role_question, "实习生")
        expect_abstention(page)
        expect(page.locator("#scope-records")).to_contain_text("原文排除此身份")
        expect(page.locator("#clarify-role")).to_be_hidden()
        page.reload()
        page.locator("nav [data-page=history]").click()
        page.locator("#history-list button").filter(has_text=role_question).filter(has_text="项目负责人").click()
        expect(page.locator("#scope-role")).to_have_text("项目负责人")
        expect(page.locator("#citations blockquote")).to_have_text([lead_rule])
        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.locator("#scope-records")).to_contain_text("项目负责人")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        assert not errors, errors
        browser.close()
    print("PASS policy-atlas: dated imports, inclusive bounds, coverage gaps, citations, "
          "immutable replay, manual disposition, identity clarification, role-scoped evidence and mobile intake")


if __name__ == "__main__":
    main()
