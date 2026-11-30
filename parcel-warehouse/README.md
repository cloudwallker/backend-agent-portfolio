# Parcel Warehouse · 物流履约数仓

昨天发出的包裹，今天才补传签收记录。哪一天的日报应该改？那天的准点率从多少变成多少？这个全栈项目用一套可重放的包裹扫描数据回答这两个问题，并把诊断结论追溯到导入文件的具体记录。

Parcel Warehouse is a full-stack application for parcel fulfillment analytics. It accepts CSV batches and offset-tracked event streams, updates affected shipping-day cohorts, compares stations and preserves the evidence behind each diagnostic run. Operations teams can assign an exception to a shift, track updated delivery evidence, transfer ownership and close or reopen the case.

面向数仓开发、数据集成与 BI 实习。项目用 Python、Flask、SQLite、SQL 窗口函数与原生 JavaScript 实现文件导入、事件分段接入及站点分析。最初五份[岗位调研](docs/岗位调研.md)说明选题由来；新增六份[岗位样本与三项目面试导航](docs/求职方向与演示.md)给出按数据、测试、平台、后端与 Agent 岗位选择作品的方法。

![物流履约总览](verification/previews/overview.png)

## 启动与样例数据

在本目录用 Python 3.9 或更高版本运行。以下命令适用于 Windows PowerShell。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py --port 8764
```

打开[履约运营台](http://127.0.0.1:8764)。默认库位于 `var/parcels.sqlite`。首次启动会写入合成扫描，共 24 件包裹、4 个发运日。启动命令监听回环地址。要从空库开始，可在启动前将 `PARCEL_DB` 指向一个新文件，并把 `PARCEL_SEED` 设为 `0`。

1. 在「履约总览」选择 **2026-11-16**，运行诊断。这一批发出 6 件，5 件已签收，其中 3 件准点。展开有超时到站扫描的那一类，点击「批次 1 / 行 6」，即可核对来源文件 `demo-initial.csv` 与到站事件 `DEMO-1116-02-A`。
2. 点击「导入扫描事件」，选择「迟到样例」并提交。两条补传签收分别归入 11 月 16 日和 17 日的发运分区。16 日变为 6 件签收、4 件准点，准点率由 60.0% 变为 66.7%。18 日和 19 日的分区版本保持原值。
3. 在总览点开 16 日的分区版本，比较补录前后的签收数。再运行一次诊断，在「诊断记录」依次打开两次运行，检查历史记录引用的指标版本和证据。
4. 再次提交同一份迟到样例，会复用原批次。在「数据接入」展开初始批次的隔离记录，可以看到未知事件类型和缺少时区的原始输入。

[诊断页面实图](verification/previews/diagnosis.png)

## 从扫描异常交到负责班组

1. 在 11 月 16 日诊断中展开「已发运，尚无有效签收」，点击「交接 DEMO-1116-06」，选择「网点运营」建单。同一运单从不同诊断再次交接，会打开原工单。
2. 填写处理意见，转交「客户服务」。导入「迟到样例」后，重新进入「异常交接」可看到当前履约已变为准点签收，工单仍待处理。「查看来源诊断」可回看当时为何把它列作在途。
3. 核实回单后填写结论并结案。在「已结案」列表中可重开并补录原因。每次转交、结案或重开都追加时间、班组与意见。如果另一操作员已更新同一版本，页面会读取最新进度并提示重新处理。

![业务班组复核迟到签收回单与工单沿革](verification/previews/handoff.png)

## 按岗位查看实现

| 适合的方向 | 在页面上做什么 | 可以核对的结果 |
| --- | --- | --- |
| 数据分析、BI | 「导入扫描事件」选择「多站点样例」，切到「履约分析」，筛选 2026-11-23 至 11-25。用站点按钮下钻，再重置并下载 CSV。 | 三站分别准点 9/15、6/6、0/3，把分子分母相加得到 15/24，即 62.5%。30 件中另有 6 件在途。已签收包裹的中位耗时为 8.5 小时，P95 为 11 小时。[指标口径与分位数](docs/履约分析.md) |
| 数据平台、后端 | 在新库的「事件流」先提交「续段样例」，然后依次提交首段、续段、原首段。 | 首次收到 409 和期望偏移 0。随后进度从 0 到 2 再到 3。重传首段会找回原回执，消费进度保持 3。另有强制终止写入进程的测试，覆盖事务中断和重启。[分段协议与故障测试](docs/事件流接入.md) |
| 测试开发、Agent 工程 | 运行下方的固定题集，再选「两次晚到站取最近观察」逐一核对工具顺序和证据。 | 12 个手工标注场景覆盖准点、在途、超期签收、带晚到站扫描的超期签收。只比较发运和签收时间的基线分对 8 例，读取到站扫描的规则 Agent 分对 12 例。每例同时检查期望的事件集合、批次、物理行和工具路径。这组数字用于规则回归。[题集与评分代码](verification/diagnostic_eval.py) |
| 平台运维、可观测性 | 访问 [/readyz](http://127.0.0.1:8764/readyz) 和 [/metrics](http://127.0.0.1:8764/metrics)，比较提交、重放和重启前后的读数。 | 就绪探针检查已存在数据库的关键表列。监控接口提供六项 Prometheus 格式指标，分别统计批次、接纳、重复、隔离、来源、分段。重放同一分段时计数保持原值。[探针实现](operations.py) |

![按三个发运站对比准点率与签收时长](verification/previews/analytics.png)

### 从补录到分区修订与诊断回放

以 11 月 23 日珠海站的一件在途包裹为例。先在空库导入三站样例，再通过事件流补入到站与准点签收两条记录。只有 23 日日报修订，三天合计从 15/24 准点变成 16/25，即 **62.5% → 64.0%**。重启后再次提交同一段，监控仍记录 56 条已接纳扫描、2 个导入批次和 1 个流分段。旧诊断能回放当时的 2 件在途，新诊断显示 1 件。可以用下方的 `pipeline_acceptance.py` 一次复现全过程。

## 数据口径与实现

| 环节 | 具体行为 |
| --- | --- |
| 扫描事件 | CSV 字段依次为 `event_id,parcel_id,kind,occurred_at,promised_at,station`。支持发运、到站、签收三类事件。时间必须有时区，发运记录还需要承诺送达时间。单次上限为 5,000 行和 4 MiB HTTP 请求体。 |
| 导入事务 | 文件摘要识别重放，`event_id` 识别跨文件重复。相同编号、不同内容进入隔离表。坏行保留原值、原因和记录编号。文件结构错误等整批失败时回滚。 |
| 包裹事实 | 按事件时间选最早发运记录，再选发运时刻起最早一次有效签收。同一时刻用事件编号稳定排序。可以先收到签收，再补齐发运。 |
| 日报 | 用 UTC+8 发运业务日分组。准点率为准点签收数除以有效签收数，恰好在承诺时间签收也算准点。尚未签收单列，分母为零时显示「—」。受影响包裹事实重建后，按新旧归属日期更新日报并保留各版计数。 |
| 两种迟到 | 「迟到事件」表示新到仓的扫描，其事件时间早于本批导入前已有的最大扫描时间。「延迟签收」表示业务上的签收时间晚于承诺时间。一条晚入仓的扫描也可以证明包裹准点签收。 |
| 诊断 Agent | 规则驱动，读取分区指标，有异常时按在途、逾期且有超时到站扫描、其余逾期分类。每类保存总数及最多 5 件样本的原始扫描。查询使用只读 SQL，运行结束保存指标版本、证据与工具轨迹。它解释观测到的现象，承运责任仍需核实。 |

数据模型见 [schema.sql](schema.sql)，幂等与分区重算见 [warehouse.py](warehouse.py)，诊断选择与证据抽样见 [investigator.py](investigator.py)。样例由确定性生成器产生，规则诊断可离线运行。各表、HTTP 接口与边界用例见[后端说明](BACKEND.md)。

## 迟到补录的量化实测

如果同时准备后端、Agent 或数据开发岗位，可以直接对照[三个项目的简历表述与指标口径](docs/三个项目量化指标.md)。

**可用于简历的项目表述**　在覆盖 90 个发运日、10,800 件包裹、20,520 条合成扫描的受控验收中，补录 36 条历史签收仅修订 3 个分区，其余 87 个分区的版本保持原值。与独立空库倒序重建逐行核对，10,800 件包裹事实全部一致，90 天的日报均符合手算预期。

| 发运日 | 包裹 / 完整扫描数 | 补录签收 / 修订分区 | 补录耗时，中位数（最小–最大） | 空库导入全部扫描，中位数（最小–最大） |
| --- | ---: | ---: | ---: | ---: |
| 30 天 | 3,600 / 6,840 | 12 条 / 1 天 | 22.7 ms（13.8–37.7） | 364.9 ms（356.5–380.4） |
| 90 天 | 10,800 / 20,520 | 36 条 / 3 天 | 29.3 ms（25.1–37.9） | 1,089.0 ms（1,054.7–1,327.3） |

每个业务日发运 120 件，最终签收 108 件，其中 72 件准点。每隔 30 天选一个发运日扣留 12 条准点签收。补录后，受影响日期的准点率从 **60/96（62.50%）变为 72/108（66.67%）**。每轮都逐日检查发运、签收、有效签收、准点、超时、在途和准点率七个返回字段，并按主键逐行比较两个库的扫描内容与包裹事实。对补录文件换名重传，服务返回原批次，新增批次、事件和分区修订数均为 0。将同一批事件倒序重传，会新增 1 条批次记录并累计 12 或 36 条重复行，事件和分区修订仍各新增 0。

实测环境为 Windows、Core i7-12700H、Python 3.9.25、Flask 3.1.2、SQLite 3.51.0（WAL）。每档在独立临时库预热 1 轮，再正式运行 5 轮，交替两种操作的先后顺序。计时从回环 HTTP 请求发送开始，到收到持久化回执结束。补录提交一个小批次；全量对照在已建好表的空库中，每批最多 3,000 行，分别发 3 批或 7 批。样本生成、服务启动、已有数据预载、事后比对和重传验证均在计时区间外。两列耗时对应不同工作量，适合说明在已有仓库处理少量迟到数据的成本。各轮耗时、环境与源码指纹见[实测原始结果](verification/results/warehouse_metrics.json)。

在项目根目录运行以下命令可重新生成结果。指定 `--output` 可另存测量结果。

```powershell
.\.venv\Scripts\python.exe verification/bench_warehouse.py --rounds 5 --output verification/results/warehouse_metrics.json
```

## 可复现验收

在本目录继续使用刚才创建的虚拟环境。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe verification/acceptance.py
.\.venv\Scripts\python.exe verification/pipeline_acceptance.py
.\.venv\Scripts\python.exe verification/diagnostic_eval.py
```

独立 HTTP 验收在临时数据库上启动服务。用 **30 个业务日、360 个包裹、720 条扫描** 进行两次建仓。第一次扣留同一发运日的 6 条签收再补传，第二次从空库倒序一次导入全部事件。补传只修订 1 个分区，其准点率从 **3/6（50%）变为 9/12（75%）**。30 天的六项业务指标逐日与全量结果及按样本手算的期望值一致。脚本还检查了换名重传、换序重传、扫描证据反查，以及进程重启后两版诊断的逐字段回放。[HTTP 验收脚本](verification/acceptance.py)

浏览器验收覆盖页面导入、分区沿革、诊断回放和窄屏操作，并可重新生成截图。首次运行需安装浏览器测试依赖。

```powershell
.\.venv\Scripts\python.exe -m pip install playwright
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe verification/browser.py
.\.venv\Scripts\python.exe verification/browser_expansion.py
.\.venv\Scripts\python.exe verification/browser_handoffs.py
```
