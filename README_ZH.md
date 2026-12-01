# 支付对账、差旅审单与物流履约

[English](README.md) · 中文 · [量化结果与复测方法](parcel-warehouse/docs/三个项目量化指标.md) · [岗位调研](parcel-warehouse/docs/求职方向与演示.md)

三个独立的全栈项目，覆盖财务复核员、差旅经办人和物流运营班组每天会遇到的例外情况。每个项目都有浏览器界面、数据库与可重复导入的合成业务样本。

## 财务交班 · 衡账 Recon Desk

财务先为缺银行回单的结算单登记负责人和约定日期。次日收到回单后，在原单选择实际到账批次，核对银行流水号、商户、渠道及净额，再由实名经办人确认。交班时可以查清回单最初在哪一批缺失、最终在哪一批到账。两张结算单争用同一张回单时，只有一张可以预留。 [跟催、回填与核销](recon-desk/README.md)

![晚到回单在原结算单上的核对依据](verification/previews/recon-late-receipt.png)

## 差旅审单 · 政策证据台 Policy Atlas

差旅经办人逐晚核对人民币住宿账单。酒店更正水单、或业务部门补来制度时，可以在原单登记原因并重新核验。两版并排展示哪些入住夜的实付、限额、超额及引用发生变化，旧结论仍可回放。 [逐晚预审与原单复核](policy-atlas/README.md)

![同一份住宿账单更正前后的金额和制度依据](verification/previews/stay-recheck.png)

## 物流交接 · 物流履约数仓 Parcel Warehouse

网点从发运快照向责任班组派单，下一班根据同站、同一业务日的最新证据逐件复核。补扫入库或上游更正正式清单后，操作员可以追到原始扫描行和清单版本再办结。补来更早的扫描、导致包裹改归其他日期或站点时，结案记录保留前后两条扫描。后续再次发生差异会另建工单。 [发运差异派单与凭证核销](parcel-warehouse/README.md)

![从最新快照核销发运异常并回看原单](parcel-warehouse/verification/previews/dispatch-case-resolution.png)

## 启动与团队试用

| 服务 | 在项目目录执行 | 默认浏览器入口 |
| --- | --- | --- |
| 衡账 | 安装 JDK 17+ 与 Maven 3.9，依次执行 `mvn package`、`java -jar target/recon-desk-1.0.0.jar` | [财务工作台](http://127.0.0.1:8311) |
| 政策证据台 | 安装 Python 3.9+，依次执行 `python -m pip install -r requirements.txt`、`python app.py --port 8762` | [差旅审单](http://127.0.0.1:8762) |
| 物流履约数仓 | 安装 Python 3.9+，依次执行 `python -m pip install -r requirements.txt`、`python app.py --port 8764` | [物流运营台](http://127.0.0.1:8764) |

Windows 下也可以从仓库根目录分别执行 `.\Start-Demo.ps1 recon`、`.\Start-Demo.ps1 policy` 或 `.\Start-Demo.ps1 parcel`。财务默认使用 H2，可切换到 MySQL 8.4；两个 Python 服务分别使用独立的 SQLite 数据库。通过团队域名访问时，网关负责 TLS 和人员准入，应用按配置验证域名及浏览器写入来源。[团队访问配置、数据目录与验收命令](docs/团队访问.md)

## 复现关键结果

第一轮可以单独运行缺回单跟催、住宿账单预审和发运差异派单。当前版本还可以回填银行回单、修订原账单和核销发运工单。[第一轮源码和实测记录](https://github.com/cloudwallker/backend-agent-portfolio/tree/7ae58b68e2967e1efdeaa230d55a2c16b02722ac)

**恢复后，下一班从哪里接着办？** 在全新 MySQL 实例恢复了 3 批日结及原单关联的晚到回单，三份交接表与备份前逐字节相同。在线备份的差旅库找回了原问答的 2 条引用和首轮补件的 3 条引用，也恢复了住宿账单更正前后的两个版本及逐晚依据。物流恢复库从游标 3 继续消费至 4，两次重放后仍只有 4 条唯一扫描。三个演练均核查了源库在备份之后发生的变动。[数据恢复步骤、命令与逐项结果](docs/数据恢复.md)

| 合成业务样本 | 实测结果 |
| --- | --- |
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
