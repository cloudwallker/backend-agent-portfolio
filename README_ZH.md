# 支付对账、差旅审单与物流履约

[English](README.md) · 中文 · [量化结果与复测方法](parcel-warehouse/docs/三个项目量化指标.md) · [岗位调研](parcel-warehouse/docs/求职方向与演示.md)

三个独立的全栈项目，覆盖财务复核员、差旅经办人和物流运营班组每天会遇到的例外情况。每个项目都有浏览器界面、数据库与可重复导入的合成业务样本。

## 财务交班 · 衡账 Recon Desk

周一关账时，门店有笔 580 元订单尚未收款。周二来款后，财务可从任一天的批次核对原单、关联流水。如果差额还需调查，下一班可以接单，查明原因后填入结案凭证号和意见。详细交接表把最初的转交意见、实际经办人和结案依据放在同一行。[核销条件与交班操作](recon-desk/README.md)

![财务工作台中的转交意见、调查经办人与结案凭证](verification/previews/recon-investigation.png)

## 差旅审单 · 政策证据台 Policy Atlas

桂林住宿制度写明，580 元标准适用于项目负责人，实习生除外。Agent 先核对出差日期和人员身份。遇到缺少制度的报销单，经办人可以在原单要求补件，收到文件后选择相应版本，按原问题、日期和身份重新核验。每轮结论都有独立引用，下一位经办人可以查清第一次为何退回、后来凭哪份制度办结。[制度导入与原单复查](policy-atlas/README.md)

![差旅复核单的初次意见、补件记录和复查引用](verification/previews/policy-supplement.png)

## 物流交接 · 物流履约数仓 Parcel Warehouse

值班调度员可以按承诺送达时间翻查所有已超时或即将到期的未签收件，从任一页派给处理班组。网点补传准点签收后，刷新清单会移除该件。原工单仍保留派单时的扫描和来源行，下一班也能看到最新签收事实。指定参考时刻时，系统按查询时已经入仓的数据判断。[催办、补录与交接操作](parcel-warehouse/README.md)

![未签收件催办清单、承诺时刻和工单入口](parcel-warehouse/verification/previews/followups.png)

## 启动与团队试用

| 服务 | 在项目目录执行 | 默认浏览器入口 |
| --- | --- | --- |
| 衡账 | 安装 JDK 17+ 与 Maven 3.9，依次执行 `mvn package`、`java -jar target/recon-desk-1.0.0.jar` | [财务工作台](http://127.0.0.1:8311) |
| 政策证据台 | 安装 Python 3.9+，依次执行 `python -m pip install -r requirements.txt`、`python app.py --port 8762` | [差旅审单](http://127.0.0.1:8762) |
| 物流履约数仓 | 安装 Python 3.9+，依次执行 `python -m pip install -r requirements.txt`、`python app.py --port 8764` | [物流运营台](http://127.0.0.1:8764) |

Windows 下也可以从仓库根目录分别执行 `.\Start-Demo.ps1 recon`、`.\Start-Demo.ps1 policy` 或 `.\Start-Demo.ps1 parcel`。财务默认使用 H2，可切换到 MySQL 8.4；两个 Python 服务分别使用独立的 SQLite 数据库。通过团队域名访问时，网关负责 TLS 和人员准入，应用按配置验证域名及浏览器写入来源。[团队访问配置、数据目录与验收命令](docs/团队访问.md)

## 复现关键结果

**恢复后，下一班从哪里接着办？** 在全新 MySQL 实例恢复了 2 批日结和 17 条审计，两份交接表与备份前逐字节相同。在线备份的差旅库找回了原问答的 2 条引用和首轮补件的 3 条引用。物流恢复库从游标 3 继续消费至 4，两次重放后仍只有 4 条唯一扫描。三个演练均核查了源库在备份之后发生的变动。[数据恢复步骤、命令与逐项结果](docs/数据恢复.md)

| 合成业务样本 | 实测结果 |
| --- | --- |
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
