"""Use the real settlement screen and an isolated H2 file to verify a multi-order payout."""

import json
import secrets
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from acceptance import completed_batch
from browser_recon import check_mobile_layout
from runtime import ROOT, free_port, java_binary, running


def main():
    jar=ROOT/"recon-desk"/"target"/"recon-desk-1.0.0.jar"
    preview=ROOT/"verification"/"previews"/"recon-settlement.png"
    token=secrets.token_urlsafe(32)
    env={"RECON_REVIEWERS_JSON":json.dumps({"渠道清算岗":token})}
    with tempfile.TemporaryDirectory(prefix="statement-ui-") as tmp, sync_playwright() as p, p.chromium.launch() as browser:
        port=free_port()
        db=(Path(tmp)/"recon").as_posix()
        cmd=[java_binary(),"-jar",str(jar),f"--server.port={port}",f"--spring.datasource.url=jdbc:h2:file:{db};WRITE_DELAY=0",
             "--recon.sample=false","--recon.delay=50"]
        page=browser.new_page(viewport={"width":1320,"height":1000},locale="zh-CN",device_scale_factor=1)
        errors=[]
        page.on("pageerror",lambda err:errors.append(str(err)))
        with running(cmd,tmp,port,"/api/batches",env) as base:
            page.goto(base)
            page.get_by_role("link",name="渠道结算单").click()
            page.get_by_role("button",name="载入示例批次").click()
            expect(page.locator("#statusMsg")).to_contain_text("示例订单与银行流水已导入")
            batch_id=page.locator("#batch").input_value()
            completed_batch(base,"/api/batches/"+batch_id)
            def upload(number, lines=None):
                page.get_by_role("button",name="导入结算单",exact=True).click()
                page.get_by_role("button",name="填入示例单据").click()
                page.get_by_label("渠道结算单号").fill(number)
                if lines is not None:
                    page.locator("#inputLines").fill(lines)
                page.get_by_role("button",name="保存并核对").click()
                expect(page.locator("#statementNo")).to_have_text(number)
            upload("ST-QH-CHECK","QH-101,35800,800,\nQH-102,14200,200,FEE-630-B")
            expect(page.locator("#state")).to_have_text("待核实")
            expect(page.locator("#reasons")).to_contain_text("非零手续费缺少费用凭证号")
            upload("ST-QH-0630")
            expect(page.locator("#state")).to_have_text("可核销")
            for element,text in (("gross","¥500.00"),("fees","¥10.00"),("net","¥490.00"),("actual","¥490.00"),("delta","¥0.00")):
                expect(page.locator("#"+element)).to_have_text(text)
            expect(page.locator("#lines tr")).to_have_count(2)
            expect(page.locator("#approve")).to_be_hidden()
            page.get_by_role("button",name="启用审批身份").click()
            page.get_by_label("个人审批令牌").fill(token)
            page.get_by_role("button",name="验证身份").click()
            page.get_by_label("核对依据").fill("已核对 2 笔订单、手续费凭证和合并回单。")
            page.get_by_role("button",name="确认三方核销").click()
            expect(page.locator("#state")).to_have_text("渠道已核销")
            expect(page.locator("#signed")).to_contain_text("渠道清算岗")
            page.get_by_role("button",name="退出身份").click()
            expect(page.locator("#identity")).to_contain_text("访客")
            page.reload()
            expect(page.locator("#signed")).to_contain_text("渠道清算岗")
            page.screenshot(path=str(preview),animations="disabled")
            check_mobile_layout(page)
            expect(page.locator("#actual")).to_be_visible()
            page.get_by_role("link",name="对账工作台",exact=False).click()
            expect(page.locator("#channelCount")).to_have_text("3")
            expect(page.locator("#followupCount")).to_have_text("0")
            expect(page.locator("#rows tr").first).to_contain_text("渠道已核销")
            page.goto("about:blank")
        with running(cmd,tmp,port,"/api/batches",env) as base:
            page.goto(base+"/settlements.html#"+batch_id)
            expect(page.locator("#state")).to_have_text("渠道已核销")
            expect(page.locator("#signed")).to_contain_text("已核对 2 笔订单")
        if errors:
            raise AssertionError(errors)
    print("PASS settlement UI: original evidence, fees and receivable, missing voucher, named approval, handoff, restart, 390px")


if __name__=="__main__":
    main()
