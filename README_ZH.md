# 后端与 Agent 全栈作品集

[English](README.md) · 中文

三个可独立运行的全栈项目，分别处理订单与流水核对、差旅政策核证和物流履约分析。每个项目都附带浏览器界面、持久化数据库、合成样例和复测脚本。[三个项目的量化指标](parcel-warehouse/docs/三个项目量化指标.md) · [岗位调研与演示导航](parcel-warehouse/docs/求职方向与演示.md)

![对账工作台](verification/previews/recon-desk.png)

![政策证据台](verification/previews/policy-atlas.png)

![物流履约数仓的站点分析](parcel-warehouse/verification/previews/analytics.png)

| 方向 | 项目 | 可以现场验证的问题 |
| --- | --- | --- |
| Java 业务后端、平台开发 | [衡账 · Recon Desk](recon-desk/README.md) · Spring Boot、JDBC、MySQL 8.4、原生 JavaScript | 两名复核员对同一笔差异同时点确认，谁的审批生效？另一人重试能否改变署名？ |
| Python 全栈、Agent 应用开发 | [Policy Atlas · 政策证据台](policy-atlas/README.md) · Flask、SQLite、中文检索、工具调用、原生 JavaScript | 同城出差跨越制度换版日时，Agent 会引用哪一版？新增重叠条款后能否回放当时的原文？ |
| 数据开发、BI、数据平台 | [物流履约数仓](parcel-warehouse/README.md) · Flask、SQLite、SQL、原生 JavaScript | 一批签收延迟入仓，哪些历史分区需要修订？进程重启后重新提交该批，会产生几次入库？ |

## 在本机启动

在本目录选择一个项目运行。要同时演示多个项目，可分别打开 PowerShell 窗口，按 Ctrl+C 退出服务。

```powershell
.\Start-Demo.ps1 recon
```

```powershell
.\Start-Demo.ps1 policy
```

```powershell
.\Start-Demo.ps1 parcel
```

打开[对账工作台](http://127.0.0.1:8311)、[政策证据台](http://127.0.0.1:8762)或[物流履约运营台](http://127.0.0.1:8764)。可用 `-Port` 改端口。对账项目首次启动生成 H2 文件库，政策项目内置三份虚构制度，物流项目内置四天的包裹扫描记录。

如需在另一台电脑演示，对账项目需要 JDK 17+，从源码打包需要 Maven 3.9；政策项目需要 Python 3.9+ 和 Flask，依赖见子目录的 `requirements.txt`。MySQL 数据源与可选模型服务的环境变量见各自 README。

## 演示顺序

**对账。** 默认以「本机演示员」操作。要展示权限，可按项目说明用环境变量配置两位复核员。访客可以导入和核账，审批时须在页面输入个人令牌。浏览器样例的 6 笔订单和 6 条流水产生 3 张复核单，确认一笔后剩 2 张。退出审批身份，打开已办单仍可看到处理人和意见。[配置方法](recon-desk/README.md) · [实际页面](verification/previews/recon-desk.png)

**政策。** 在制度库分别导入两条苏州住宿限额。十月版为 480 元，有效期到 10 月 31 日；十一月版为 530 元，从 11 月 2 日生效。用同一问题查询 10 月 31 日、11 月 1 日、11 月 2 日，依次查看旧条款、依据不足、新条款。再导入有效期重叠且金额不同的制度，重查会提示冲突，历史记录仍保留首次查询的原文与工具轨迹。[实际页面](verification/previews/policy-atlas.png)

## 复现关键结果

| 合成业务样本 | 实测结果 |
| --- | --- |
| 衡账，10,000 个对账组 | 9,000 组自动匹配，1,000 组转人工复核，其中 250 组等额拆分到账被净额比对漏掉。[计数结果](verification/results/recon_metrics.json) |
| 政策证据台，12 个审单情境 | 同一套语料与日期过滤下，首条检索通过 4/12，离线 Agent 通过 10/12。报告保留两项失败及逐题证据。[审单评测](policy-atlas/metrics.json) |
| 物流数仓，90 个发运日 | 20,520 条扫描中补入 36 条历史签收，仅修订 3 个分区，10,800 件包裹事实与独立全量重建一致。[逐轮结果](parcel-warehouse/verification/results/warehouse_metrics.json) |

| 验收 | 可观察结果 | 复现入口 |
| --- | --- | --- |
| 对账事务、身份与恢复 | 同一幂等键 8 路并发导入得到一个批次，8 路提交核账得到一个任务。提交进程退出后，新进程可拾取待办。8 位持独立令牌的复核员提交完全相同的意见，只有一人成功。胜出者重复提交返回 204，其他身份重复提交返回 409。重启后审批人和单条审计记录一致。 | [独立 HTTP 验收](verification/acceptance.py)、[独立 MySQL 8.4 验收](verification/mysql_acceptance.py) |
| 新旧数据库兼容 | 用旧版写入 H2 和 MySQL 的已办意见，升级后可回读，审批身份标为未知。旧 SQLite 制度可按原 ID 读取，相同内容重新导入复用原 ID；历史问答快照逐字段相同。 | 两个验收脚本支持传入上版对账 JAR，HTTP 脚本还支持传入上版政策源码目录。 |
| 政策查询对照实验 | 18 道固定题中，两种方法均命中 7 道可答题。对 10 道依据不足题，直接返回首条检索结果误答 9 次，离线条件核验误答 0 次；另 1 道冲突题保留两份引用。 | [评测脚本](policy-atlas/evaluate.py)、[完整题集](policy-atlas/evaluations.json) |
| 制度有效期 | 9 道额外的日期用例覆盖闰日、首尾日期、空档、重叠与缺日期。先按出差日期筛选，再对候选条款排序。同日有两种金额时列出两份出处。 | [日期题集](policy-atlas/date_evaluations.json)、[浏览器操作](verification/browser_policy.py) |
| 真实模型 | 本机 Ollama 0.40.19 加载 Qwen3 0.6B，通过原生结构化动作协议运行两轮。每轮均能引用 650 元的单一条款；增加 580 元条款后，每轮均提示冲突并引用两处原文。模型可选择改写检索后重读，再由服务端核验。 | [正常运行快照](verification/results/answered.json)、[冲突运行快照](verification/results/conflict.json)、[复测脚本](verification/model_smoke.py) |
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
