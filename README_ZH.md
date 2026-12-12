# 支付对账、差旅审单与物流履约

[English](README.md) · 中文 · [量化结果与复测方法](parcel-warehouse/docs/三个项目量化指标.md) · [岗位调研](parcel-warehouse/docs/求职方向与演示.md)

三个独立的全栈项目，覆盖财务复核员、差旅经办人和物流运营班组每天会遇到的例外情况。每个项目都有浏览器界面、数据库与可重复导入的合成业务样本。

## 财务交班 · 衡账 Recon Desk

渠道结算单缺少银行回单时，经办人可在原跟催单上查询后来入账的批次。系统按商户、渠道、流水号和应付净额核对；同号来源有多份时列出明细供查证。找到唯一可用的回单后，经办人再实名关联并单独确认核销。[回单查找与财务交班](recon-desk/README.md)

![从原跟催单查找同商户、同渠道的到账凭证](verification/previews/recon-receipt-candidates.png)

## 差旅审单 · 政策证据台 Policy Atlas

住宿账单已交财务，业务部门又补来一份制度时，可以打开已签版本，让 Agent 按原入住日、人员身份和实付金额逐晚试算。页面并列显示原引用和新依据。限额冲突的晚数保留待核，经办人可据此决定是否登记更正。[已签账单与制度试算](policy-atlas/README.md)

![同一张已签账单逐晚对照补交制度后的核验结果](verification/previews/stay-policy-preview.png)

## 物流交接 · 物流履约数仓 Parcel Warehouse

站点收到迟到扫描时，可以先预览每行会被接收、去重还是隔离，再看哪些发运日的准点率会变。预览后若另一批数据改变了预计结果，确认时会提示重新核对。原始扫描、日报修订和班组待办仍可逐件追溯。[补录预览与网点运营](parcel-warehouse/README.md)

![补录文件的逐行处理结果及受影响发运日的指标对照](parcel-warehouse/verification/previews/scan-import-preview.png)

## 启动与团队试用

| 服务 | 在项目目录执行 | 默认浏览器入口 |
| --- | --- | --- |
| 衡账 | 安装 JDK 17+ 与 Maven 3.9，依次执行 `mvn package`、`java -jar target/recon-desk-1.0.0.jar` | [财务工作台](http://127.0.0.1:8311) |
| 政策证据台 | 安装 Python 3.9+，依次执行 `python -m pip install -r requirements.txt`、`python app.py --port 8762` | [差旅审单](http://127.0.0.1:8762) |
| 物流履约数仓 | 安装 Python 3.9+，依次执行 `python -m pip install -r requirements.txt`、`python app.py --port 8764` | [物流运营台](http://127.0.0.1:8764) |

Windows 下也可以从仓库根目录分别执行 `.\Start-Demo.ps1 recon`、`.\Start-Demo.ps1 policy` 或 `.\Start-Demo.ps1 parcel`。财务默认使用 H2，可切换到 MySQL 8.4；两个 Python 服务分别使用独立的 SQLite 数据库。通过团队域名访问时，网关负责 TLS 和人员准入，应用按配置验证域名及浏览器写入来源。[团队访问配置、数据目录与验收命令](docs/团队访问.md)

## 复现关键结果

可以检出两个历史版本单独运行。第一轮提供缺回单跟催、住宿逐晚预审和发运派单，第二轮补上回填到账、账单更正和凭证核销。[第一轮源码与实测](https://github.com/cloudwallker/backend-agent-portfolio/tree/7ae58b68e2967e1efdeaa230d55a2c16b02722ac) · [第二轮源码与实测](https://github.com/cloudwallker/backend-agent-portfolio/tree/20d822475d421ec7f30651fcaf64afa660de61f3)

**恢复后，下一班从哪里接着办？** 在全新 MySQL 实例恢复了 3 批日结及原单关联的晚到回单，三份交接表与备份前逐字节相同。在线备份的差旅库找回了原问答的 2 条引用和首轮补件的 3 条引用，也恢复了住宿账单更正前后的两个版本及逐晚依据。物流恢复库从游标 3 继续消费至 4，两次重放后仍只有 4 条唯一扫描。三个演练均核查了源库在备份之后发生的变动。[数据恢复步骤、命令与逐项结果](docs/数据恢复.md)

| 合成业务样本 | 实测结果 |
| --- | --- |
| 查找到账批次 | 3 份同号流水只显示 1 份时，仍有 0 个可选项。8 次并发查询前后，19 张 MySQL 表的校验和相同。[查找与误选拦截](verification/results/receipt_candidate_metrics.json) |
| 已签账单试算 | 同一账单的 3 晚分别出现依据未变、同额度增加依据、限额冲突待核。最后一晚未核清，整单试算金额留空。[逐晚结果](verification/results/stay_preview_metrics.json) |
| 补录预览 | 90 个发运日中补入 36 条迟到扫描，预览指出其中 3 天将变动。确认后逐日结果吻合，其他 87 天保持原值。[预览与入库对照](parcel-warehouse/verification/results/import_preview_scale.json) |
| 财务轮班 | 同一张跟催单同时转往 4 个不同接班人，只有 1 次成功。转交保留原截止日和理由，队列显示现负责人。[MySQL 交接记录](verification/results/watch_handoff_metrics.json) |
| 差旅交财务 | 3 晚实付 1,306.21 元，首次可报 1,290.20 元。后两次交接分别调减 5.01 元、变动 0 元，均可下载当时的明细。[逐晚金额与版本](verification/results/stay_handover_metrics.json) |
| 班组积压 | 同站同组有 31 单未结，原业务日距截止日至少 2 天的有 27 单。第一页末单办结后，沿原游标仍能查全第二页 6 单。[翻页与结案](parcel-warehouse/verification/results/shift_queue_metrics.json) |
| 晚到回单 | 两笔订单合计 500 元、扣费 10 元，最终在后续批次找到 490 元银行回单。少 1 分的回单被拦截；6 人并发关联只写入 1 条关联记录。[升级与核销结果](verification/results/late_receipt_metrics.json) |
| 水单更正与制度补交 | 修改一晚实付并补齐另一晚标准后，待核由 1 晚降至 0 晚，已核超额由 0.01 元变为 16 元。3 个账单版本重启后可逐份回放。[版本差异](verification/results/stay_recheck_metrics.json) |
| 发运工单核销 | 缺扫、异站和计划外 3 张示例工单分别以补扫或正式清单更正办结；6 人竞争核销同一单仅 1 次生效。过期快照和未消差异被拦截。[逐项核销依据](parcel-warehouse/verification/results/dispatch_resolution.json) |
| 缺回单交班 | 6 位经办人同时登记同一张结算单，1 人成功。相同经办记录重试 3 次，仍由原负责人跟进。[MySQL 实测](verification/results/receipt_watch_metrics.json) |
| 住宿账单预审 | 3 个入住夜中，2 晚有明确标准，合计已核超额 1 分。另 1 晚只有行程标准，继续待核。[逐晚实测](verification/results/stay_bill_metrics.json) |
| 发运差异派单 | 3 件差异生成 3 张工单，6 个并发请求得到同一批派单结果。下一份快照复用 2 张未结工单。[派单与重放](parcel-warehouse/verification/results/dispatch_intake.json) |
| 住宿限额口径 | 同一组 15 题逐项核对结论、金额和原文，旧版通过 9 题，新版通过 15 题。另测一张要求每晚标准的复核单，补入行程总额后继续待补件，收到每晚标准后办结。[逐题结果及两轮补件](verification/results/lodging_basis_metrics.json) |
| 渠道结算单 | 358 元及 142 元的订单分别列支 8 元、2 元手续费，净额 490 元可与一笔原银行回单核对。到账 489.99 元时保留少付的 1 分。[三方核对场景](verification/results/settlement_metrics.json) |
| 站点应发清单 | 6 件应发中，本站 4 件、异站 1 件、缺扫 1 件，另有计划外发运 1 件。补回缺扫件后，本站变为 5/6，首份快照仍为 4/6。[补扫前后明细计数](parcel-warehouse/verification/results/manifest_metrics.json) |
| 衡账，10,000 个对账组 | 9,000 组自动匹配，1,000 组转人工复核，其中 250 组等额拆分到账被净额比对漏掉。[计数结果](verification/results/recon_metrics.json) |
| 政策证据台，12 个审单情境 | 同一题集上，首条检索通过 4/12，上版离线 Agent 通过 11/12，本版通过 12/12。两种轮渡问法均能找全实名船票、支付回单及对应原文。[逐题结果](policy-atlas/metrics.json) |
| 物流数仓，90 个发运日 | 20,520 条扫描中补入 36 条历史签收，仅修订 3 个分区，10,800 件包裹事实与独立全量重建一致。[逐轮结果](parcel-warehouse/verification/results/warehouse_metrics.json) |
| 跨日到账核销 | 20 对唯一候选全部核销，46 个反例全部排除。8 人同时确认同一凭证，只有 1 份确认生效；10 批原日结的 154 条明细逐行一致。[MySQL 逐项计数](verification/results/cross_day_metrics.json) |
| 人员身份与出差日期 | 另一组 12 个固定问题中，上版离线 Agent 通过 5 个，新版通过 12 个。8 个应追问、提示冲突或依据不足的问题中，错误给出确定答案由 5 次降至 0 次。[两版逐题对照](verification/results/applicant_scope_metrics.json) |

| 验收 | 可观察结果 | 复现入口 |
| --- | --- | --- |
| 三项交班操作 | 8 人抢单仅 1 人受理。8 次并发提交同一有效制度只产生 1 次复查。第 8 件超时运单补回准点签收后移出新清单，原派单证据仍可回放。 | [独立 HTTP 场景](verification/measure_followups.py)、[实测记录](verification/results/followup_metrics.json) |
| 对账事务、身份与恢复 | 同一幂等键 8 路并发导入得到一个批次，8 路提交核账得到一个任务。提交进程退出后，新进程可拾取待办。8 位持独立令牌的复核员提交完全相同的意见，只有一人成功。胜出者重复提交返回 204，其他身份重复提交返回 409。重启后审批人和单条审计记录一致。 | [独立 HTTP 验收](verification/acceptance.py)、[独立 MySQL 8.4 验收](verification/mysql_acceptance.py) |
| 新旧数据库兼容 | 用旧版写入的转交调查可继续接单、结案，已批准的意见保留原有署名信息。旧政策单中的补件要求可接着办理，历史问答逐字段相同。 | 两个验收脚本支持传入上版对账 JAR，HTTP 脚本还支持传入上版政策源码目录。 |
| 政策查询对照实验 | 18 道固定题中，两种方法均命中 7 道可答题。对 10 道依据不足题，直接返回首条检索结果误答 9 次，离线条件核验误答 0 次；另 1 道冲突题保留两份引用。 | [评测脚本](policy-atlas/evaluate.py)、[完整题集](policy-atlas/evaluations.json) |
| 制度有效期 | 9 道额外的日期用例覆盖闰日、首尾日期、空档、重叠与缺日期。先按出差日期筛选，再对候选条款排序。同日有两种金额时列出两份出处。 | [日期题集](policy-atlas/date_evaluations.json)、[浏览器操作](verification/browser_policy.py) |
| 真实模型 | Ollama 0.40.19 加载 Qwen3 0.6B，通过原生结构化动作协议运行两轮。每轮均能引用 650 元的单一条款；增加 580 元条款后，每轮均提示冲突并引用两处原文。模型可选择改写检索后重读，再由服务端核验。 | [正常运行快照](verification/results/answered.json)、[冲突运行快照](verification/results/conflict.json)、[复测脚本](verification/model_smoke.py) |
| 浏览器操作 | 通过页面导入数据、处理差异或查询条款，检查刷新、历史记录和 390 像素宽度下的操作。 | [对账脚本](verification/browser_recon.py)、[政策脚本](verification/browser_policy.py) |

下面的命令在作品集根目录运行。HTTP 验收需要先构建对账 JAR，并将 `JAVA_HOME` 指向 JDK。Python 解释器需装有政策项目依赖。脚本使用临时数据库和随机回环端口。

```powershell
python verification/acceptance.py all
python verification/mysql_acceptance.py --mysql-bin "<MySQL 8.4 的 bin 目录>"
```

浏览器验收额外依赖 Python Playwright 和对应的 Chromium。从根目录运行以下命令会刷新上面的真实截图。

```powershell
python -m pip install playwright
python -m playwright install chromium
python verification/browser_recon.py
python verification/browser_policy.py
```

核账工具依据确定性规则处理金额与状态。政策项目既支持离线规则，也支持兼容工具调用协议的模型选择下一步动作。固定题集用于回归，对账并发样例用于检验一致性；这些结果的适用范围是上述输入与测试环境。

从已保存的对账基准计算只核金额策略的查准率、召回率和漏审数，并与现有工作清单的待审量对照。

```sh
python verification/review_yield.py verification/results/recon_metrics.json
```

物流仓库的 `/api/analytics` 和 `/api/analytics.csv` 支持在查询中添加 `?delivery=late` 筛选晚到包裹。还可选择 `on_time`（准时）或 `in_transit`（在途），并与站点、日期条件组合。

物流仓库 JSON 和 CSV 新增平均与最长逾期小时数 `mean_late_hours`、`max_late_hours`。仅统计超过承诺时间才送达的包裹，无晚到包裹时 JSON 返回 null，CSV 留空。

Policy Atlas 支持通过 `GET /api/documents?effective_on=2026-12-01` 查询出差当日有效的制度，包含开放起止日期的记录，起止日期当天均有效。

## 估算对账复核班次

`python verification/review_yield.py report.json --capacity 25` 按每班 25 个单位，分别将待查组数和实际开案数向上折算为班次。两类工作的单项耗时可能不同，仅用于估算。
