"""Exercise analytics exports and resumable event streams using the actual browser UI."""

import csv
import io
import re
import tempfile
from pathlib import Path
from decimal import Decimal, ROUND_HALF_UP

from playwright.sync_api import expect, sync_playwright

from browser import PREVIEWS, service


def navigate(page, label):
    page.get_by_role("link", name=label, exact=True).click()
    expect(page.locator("#title")).to_have_text(label)


def filter_dates(page, start, end, station=""):
    form = page.locator("#analytics-filter")
    form.get_by_label("起始发运日").fill(start)
    form.get_by_label("结束发运日").fill(end)
    form.get_by_label("发运站", exact=True).fill(station)
    form.get_by_role("button", name="查询").click()


def rendered_metrics(row):
    """Format downloaded measures with the page's display precision."""
    def hours(field):
        if not row[field]:
            return "—"
        return f"{float(row[field]):,.3f}".rstrip("0").rstrip(".")

    rate = "—"
    if int(row["delivered"]):
        percent = Decimal(100 * int(row["on_time"])) / Decimal(row["delivered"])
        rate = f"{percent.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}%"
    return [row["key"], row["shipped"], row["delivered"], row["in_transit"],
            rate, hours("median_hours"), hours("p95_hours")]


def check_download(page):
    with page.expect_download() as event:
        page.get_by_role("link", name="下载分析 CSV").click()
    download = event.value
    assert download.suggested_filename == "parcel-analytics.csv"
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / download.suggested_filename
        download.save_as(path)
        data = path.read_bytes()
    assert data.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    total = rows[0]
    assert total["dimension"] == "total"
    expected = rendered_metrics(total)
    expect(page.locator("#bi-shipped")).to_have_text(expected[1])
    expect(page.locator("#bi-delivered")).to_have_text(f"已签收 {expected[2]} 件")
    for selector, value in zip(("#bi-rate", "#bi-median", "#bi-p95"), expected[4:]):
        expect(page.locator(selector)).to_have_text(value)
    for dim, selector in (("station", "#bi-stations"), ("day", "#bi-days")):
        expected_table = [rendered_metrics(row) for row in rows if row["dimension"] == dim]
        shown = page.locator(selector+" tr")
        expect(shown).to_have_count(len(expected_table))
        assert [row.locator("td").all_inner_texts() for row in shown.all()] == expected_table
    return rows


def analytics_workflow(page):
    page.get_by_role("button", name="导入扫描事件").click()
    dialog = page.locator("#import-dialog")
    dialog.get_by_role("button", name="多站点样例").click()
    expect(dialog.locator("#csv")).to_have_value(re.compile("东莞南城站"))
    dialog.get_by_role("button", name="预览导入影响").click()
    dialog.get_by_role("button", name="提交导入").click()
    expect(dialog).not_to_be_visible()
    expect(page.locator("#notice")).to_contain_text("写入 54 行")
    navigate(page, "履约分析")
    filter_dates(page, "2026-11-23", "2026-11-25")
    expect(page.locator("#bi-shipped")).to_have_text("30")
    expect(page.locator("#bi-rate")).to_have_text("62.5%")
    expect(page.locator("#bi-median")).to_have_text("8.5")
    expect(page.locator("#bi-p95")).to_have_text("11")
    rows = check_download(page)
    assert [(row["key"], float(row["on_time_rate"])) for row in rows if row["dimension"] == "station"] == [
        ("东莞南城站", 60.0), ("佛山禅城站", 100.0), ("珠海香洲站", 0.0)]
    PREVIEWS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(PREVIEWS / "analytics.png"), full_page=True, animations="disabled")

    page.get_by_role("button", name="佛山禅城站").click()
    expect(page.locator("#bi-shipped")).to_have_text("9")
    expect(page.locator("#bi-rate")).to_have_text("100.0%")
    rows = check_download(page)
    assert len([row for row in rows if row["dimension"] == "station"]) == 1
    filter_dates(page, "2026-11-25", "2026-11-25", "佛山禅城站")
    expect(page.locator("#bi-shipped")).to_have_text("3")
    expect(page.locator("#bi-days tr")).to_have_count(1)

    filter_dates(page, "2030-01-01", "2030-01-02")
    expect(page.locator("#bi-shipped")).to_have_text("0")
    expect(page.locator("#bi-median")).to_have_text("—")
    expect(page.locator("#bi-stations")).to_contain_text("没有发运记录")
    filter_dates(page, "2030-01-03", "2030-01-02")
    expect(page.locator("#analytics-error")).to_contain_text("开始日期不能晚于结束日期")
    expect(page.locator("#bi-shipped")).to_have_text("—")
    assert page.locator("#export-analytics").get_attribute("href") is None
    page.get_by_role("button", name="重置", exact=True).click()
    expect(page.locator("#analytics-error")).not_to_be_visible()
    expect(page.locator("#bi-shipped")).to_have_text("54")


def rounding_workflow(page):
    # Seed + the three-station import yielded 27/44 on time. Add 21/60, so both
    # the global KPI (48/104) and the 6/13 cohort exercise the same rounding edge.
    text = io.StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow(["event_id", "parcel_id", "kind", "occurred_at", "promised_at", "station"])
    for day, count, on_time in (("2026-12-01", 13, 6), ("2026-12-02", 47, 15)):
        for i in range(count):
            parcel = f"RATE-{day}-{i}"
            writer.writerow([parcel+"-S", parcel, "SHIPPED", day+"T08:00:00+08:00",
                             day+"T12:00:00+08:00", "精度校验站"])
            signed = "12:00" if i < on_time else "13:00"
            writer.writerow([parcel+"-D", parcel, "DELIVERED", f"{day}T{signed}:00+08:00", "", "收件站"])
    page.get_by_role("button", name="导入扫描事件").click()
    dialog = page.locator("#import-dialog")
    dialog.locator("#csv-file").set_input_files({
        "name":"rate-rounding.csv", "mimeType":"text/csv", "buffer":text.getvalue().encode("utf-8")})
    expect(dialog.locator("#csv")).to_have_value(re.compile("RATE-"))
    dialog.get_by_role("button", name="预览导入影响").click()
    dialog.get_by_role("button", name="提交导入").click()
    expect(dialog).not_to_be_visible()
    navigate(page, "履约总览")
    expect(page.locator("#rate-detail")).to_contain_text("准点 48 / 可核算签收 104")
    expect(page.locator("#rate")).to_have_text("46.2%")
    partition = page.locator("#partitions tr").filter(has_text="2026-12-01")
    expect(partition.locator("td").nth(5)).to_have_text("46.2%")
    page.locator("#day").select_option("2026-12-01")
    page.get_by_role("button", name="运行诊断").click()
    expect(page.locator("#report-body")).to_contain_text("准点率 46.2%")
    navigate(page, "履约分析")
    filter_dates(page, "2026-12-01", "2026-12-01", "精度校验站")
    expect(page.locator("#bi-shipped")).to_have_text("13")
    expect(page.locator("#bi-rate")).to_have_text("46.2%")
    rows = check_download(page)
    assert all((r["delivered"], r["on_time"], r["on_time_rate"]) == ("13", "6", "46.15") for r in rows)


def assert_checkpoint(page, source, next_offset, chunks):
    row = page.locator("#stream-sources tr").filter(has_text=source)
    expect(row).to_have_count(1)
    expect(row.locator("td").nth(1)).to_have_text(str(next_offset))
    expect(row.locator("td").nth(2)).to_have_text(str(chunks))
    expect(page.locator("#stream-chunks tr")).to_have_count(chunks)


def submit_sample(page, label):
    page.get_by_role("button", name=label, exact=True).click()
    page.get_by_role("button", name="提交分段", exact=True).click()


def streams_workflow(page):
    navigate(page, "事件流")
    expect(page.locator("#stream-sources")).to_contain_text("还没有已提交的数据源")
    submit_sample(page, "续段样例")
    expect(page.locator("#stream-error")).to_contain_text("当前需要偏移 0")
    expect(page.locator("#stream-sources")).to_contain_text("还没有已提交的数据源")
    submit_sample(page, "首段样例")
    expect(page.locator("#stream-result")).to_contain_text("分段已提交，本段结束偏移 2")
    source = page.locator("#stream-submit [name=source]").input_value()
    assert_checkpoint(page, source, 2, 1)
    submit_sample(page, "首段样例")
    expect(page.locator("#stream-result")).to_contain_text("已重放原分段，本段结束偏移 2")
    assert_checkpoint(page, source, 2, 1)

    navigate(page, "数据接入")
    navigate(page, "事件流")
    assert_checkpoint(page, source, 2, 1)
    submit_sample(page, "续段样例")
    expect(page.locator("#stream-result")).to_contain_text("分段已提交，本段结束偏移 3")
    assert_checkpoint(page, source, 3, 2)
    submit_sample(page, "首段样例")
    expect(page.locator("#stream-result")).to_contain_text("已重放原分段，本段结束偏移 2")
    assert_checkpoint(page, source, 3, 2)

    page.reload()
    expect(page.locator("#title")).to_have_text("事件流")
    assert_checkpoint(page, source, 3, 2)
    return source


def concurrent_view_workflow(browser):
    # Both tabs start before the other producer commits. Neither observer check
    # uses a page reload, which would hide stale data held by the previous view.
    with service() as base:
        observer = browser.new_page(locale="zh-CN")
        producer = browser.new_page(locale="zh-CN")
        observer.goto(base)
        producer.goto(base)
        expect(observer.locator("#shipped")).to_have_text("24")
        navigate(observer, "事件流")
        expect(observer.locator("#stream-sources")).to_contain_text("还没有已提交的数据源")
        navigate(producer, "事件流")
        submit_sample(producer, "首段样例")
        expect(producer.locator("#stream-result")).to_contain_text("分段已提交，本段结束偏移 2")
        source = producer.locator("#stream-submit [name=source]").input_value()

        observer.get_by_role("button", name="续段样例").click()
        observer.locator("#stream-submit [name=offset]").fill("5")
        with observer.expect_response(lambda r: r.url.endswith("/chunks") and r.request.method == "POST") as conflict:
            observer.get_by_role("button", name="提交分段").click()
        assert conflict.value.status == 409
        assert_checkpoint(observer, source, 2, 1)
        expect(observer.locator("#stream-error")).to_contain_text("当前需要偏移 2")

        navigate(observer, "履约分析")
        expect(observer.locator("#bi-shipped")).to_have_text("25")
        navigate(observer, "履约总览")
        expect(observer.locator("#shipped")).to_have_text("25")

        submit_sample(producer, "续段样例")
        expect(producer.locator("#stream-result")).to_contain_text("分段已提交，本段结束偏移 3")
        navigate(observer, "数据接入")
        expect(observer.locator("#batches")).to_contain_text(f"stream-{source}-2.csv")
        navigate(observer, "履约总览")
        expect(observer.locator("#shipped")).to_have_text("26")
        observer.close()
        producer.close()


def main():
    with service() as base, sync_playwright() as engine, engine.chromium.launch() as browser:
        page = browser.new_page(viewport={"width":1440, "height":1000}, locale="zh-CN", accept_downloads=True)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base)
        expect(page.locator("#shipped")).to_have_text("24")
        analytics_workflow(page)
        rounding_workflow(page)
        source = streams_workflow(page)
        page.set_viewport_size({"width":390, "height":844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        submit_sample(page, "续段样例")
        expect(page.locator("#stream-result")).to_contain_text("已重放原分段，本段结束偏移 3")
        assert_checkpoint(page, source, 3, 2)
        navigate(page, "履约分析")
        filter_dates(page, "2026-11-23", "2026-11-23", "珠海香洲站")
        expect(page.locator("#bi-shipped")).to_have_text("2")
        expect(page.locator("#bi-rate")).to_have_text("0.0%")
        check_download(page)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        concurrent_view_workflow(browser)
    print("PASS: analytics drill-down, CSV parity, empty and invalid dates, stream gap / replay / "
          "resume and persisted offsets, 390px interaction and download, concurrent producer views")


if __name__ == "__main__":
    main()

