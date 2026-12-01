"""Run the seeded warehouse in a temporary database and exercise it through Chromium."""
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PREVIEWS = ROOT / "verification" / "previews"


@contextmanager
def service():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    http = build_opener(ProxyHandler({}))
    with tempfile.TemporaryDirectory(prefix="parcel-browser-") as tmp:
        env = {**os.environ, "PARCEL_DB": str(Path(tmp) / "scans.sqlite"), "PARCEL_SEED": "1"}
        process = subprocess.Popen([sys.executable, "app.py", "--port", str(port)], env=env, cwd=ROOT)
        try:
            until = time.monotonic() + 25
            while time.monotonic() < until:
                if process.poll() is not None:
                    raise RuntimeError("物流数据服务启动失败。")
                try:
                    with http.open(base + "/api/dashboard", timeout=2):
                        break
                except (URLError, TimeoutError):
                    time.sleep(0.15)
            else:
                raise RuntimeError("等待应用服务超时。")
            yield base
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def main():
    with service() as base, sync_playwright() as engine, engine.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base)
        expect(page.locator("#shipped")).to_have_text("24")
        expect(page.locator("#delivered")).to_have_text("20")
        expect(page.locator("#rate")).to_have_text("60.0%")
        expect(page.locator("#late")).to_have_text("8")
        page.locator("#day").select_option("2026-11-16")
        page.get_by_role("button", name="运行诊断", exact=False).click()
        body = page.locator("#report-body")
        expect(body).to_contain_text("分区 v1")
        expect(body).to_contain_text("尚未签收 1 件")
        expect(body.locator("ol li")).to_have_count(4)
        first_run = page.url
        evidence = body.locator("details").filter(has_text="承诺时限后仍有到站扫描")
        evidence.locator("summary").click()
        expect(evidence).to_contain_text("DEMO-1116-02-A")
        expect(evidence).to_contain_text("批次 1 / 行")
        evidence.get_by_role("button", name="批次 1 / 行 6", exact=True).click()
        batch_detail = page.locator("#batch-dialog")
        expect(batch_detail).to_be_visible()
        expect(batch_detail).to_contain_text("demo-initial.csv")
        expect(batch_detail).to_contain_text("引用记录 · 第 6 行")
        expect(batch_detail).to_contain_text("DEMO-1116-02-A")
        expect(batch_detail).to_contain_text("本批质量隔离（2）")
        batch_detail.get_by_role("button", name="关闭").click()
        PREVIEWS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(PREVIEWS / "diagnosis.png"), animations="disabled")

        dialog = page.locator("#import-dialog")
        for is_replay in (False, True):
            page.get_by_role("button", name="导入扫描事件", exact=True).click()
            dialog.get_by_role("button", name="迟到样例").click()
            expect(dialog.locator("#csv")).to_have_value(re.compile("DEMO-1116-06-D"))
            dialog.get_by_role("button", name="预览导入影响").click()
            dialog.get_by_role("button", name="提交导入").click()
            expect(dialog).not_to_be_visible()
            expect(page.locator("#notice")).to_contain_text("已载入原批次结果" if is_replay else "导入完成")
            expect(page.locator("#batches tr")).to_have_count(2)
            expect(page.locator("#notice")).to_contain_text("2026-11-16、2026-11-17")
        page.get_by_role("link", name="履约总览", exact=True).click()
        expect(page.locator("#delivered")).to_have_text("22")
        expect(page.locator("#rate")).to_have_text("63.6%")
        expect(page.locator("#partitions tr").filter(has_text="2026-11-18")).to_contain_text("v1")
        page.get_by_role("button", name="查看 2026-11-16 分区版本").click()
        version = page.locator("#lineage-dialog")
        expect(version).to_contain_text("v2 · 批次 2")
        expect(version).to_contain_text("v1 · 批次 1")
        version.get_by_role("button", name="关闭").click()
        page.goto(base)
        expect(page.locator("#delivered")).to_have_text("22")
        page.screenshot(path=str(PREVIEWS / "overview.png"), animations="disabled")

        page.goto(first_run)
        expect(body).to_contain_text("分区 v1")
        expect(body).to_contain_text("尚未签收 1 件")
        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_role("link", name="数据接入").click()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        invalid = page.locator("#quarantine details").filter(has_text="未知事件类型")
        invalid.locator("summary").click()
        expect(invalid.locator("pre")).to_contain_text("SCANNED")
        page.get_by_role("button", name="导入扫描事件", exact=True).click()
        csv = "event_id,parcel_id,kind,occurred_at,promised_at,station\n" + "".join(
            f"E-QA-{i:03d},P-QA,WRONG,2026-11-22T10:00:00+08:00,,测试站\n" for i in range(105)
        )
        dialog.locator("#csv-file").set_input_files({"name": "回归样例.csv", "mimeType": "text/csv",
                                                    "buffer": csv.encode("utf-8")})
        expect(dialog.locator("#filename")).to_have_value("回归样例.csv")
        dialog.get_by_role("button", name="预览导入影响").click()
        dialog.get_by_role("button", name="提交导入").click()
        expect(dialog).not_to_be_visible()
        expect(page.locator("#notice")).to_contain_text("写入 0 行，重复 0 行，隔离 105 行")
        expect(page.locator("#batches")).to_contain_text("回归样例.csv")
        expect(page.locator("#quarantine details")).to_have_count(100)
        page.get_by_role("button", name="批次 3", exact=True).click()
        expect(batch_detail).to_contain_text("回归样例.csv")
        expect(batch_detail.locator("details")).to_have_count(105)
        first_bad_row = batch_detail.locator("details").filter(has_text="第 2 行")
        first_bad_row.locator("summary").click()
        expect(first_bad_row.locator("pre")).to_contain_text("E-QA-000")
        batch_detail.get_by_role("button", name="关闭").click()
        page.get_by_role("link", name="履约总览", exact=True).click()
        page.locator("#day").select_option("2026-11-16")
        page.get_by_role("button", name="运行诊断", exact=False).click()
        expect(body).to_contain_text("分区 v2")
        expect(body).to_contain_text("尚未签收 0 件")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
    print("PASS: KPIs, scanned evidence, isolated row, replay-safe import, partition revisions, "
          "immutable diagnoses, desktop and mobile layout")


if __name__ == "__main__":
    main()
