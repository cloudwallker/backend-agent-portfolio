# Parcel Warehouse · 物流履约数仓

昨天发出的包裹，今天才补传签收记录。哪一天的日报应该改？那天的准点率从多少变成多少？这个全栈项目用一套可重放的包裹扫描数据回答这两个问题，并把诊断结论追溯到导入文件的具体记录。

Parcel Warehouse is a full-stack application for parcel fulfillment analytics. It accepts CSV batches and offset-tracked event streams, updates affected shipping-day cohorts, compares stations and preserves the evidence behind each diagnostic run. Shift teams can reconcile an independent dispatch manifest against shipment scans, revisit a prior handover, assign an exception and close or reopen the case.

A dispatch supervisor can route all discrepancies from one saved station-day check. Missing and unplanned parcels go to station operations, while departures from another station go to transport dispatch. Each order retains the plan version, parcel and source scan available at opening.

The next shift can close a dispatch order against a fresh check. The receipt records the reviewer, reason, original discrepancy and the source of the matched local shipment or revised upstream plan.

Incoming shifts can find open dispatch work across operating days by station, receiving team and age. The backlog links to the original check and can run a fresh comparison against the latest plan for each parcel's station and day.

Before submitting a scan correction, operators can inspect the expected outcome of each CSV row and compare shipping-day metrics before and after the import. Confirmation checks the same file and partition revisions against the live warehouse.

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
2. 点击「导入扫描事件」，选择「迟到样例」，再点「预览导入影响」。两条补传签收分别归入 11 月 16 日和 17 日的发运分区。核对 16 日的签收从 5 件增至 6 件、准点签收从 3 件增至 4 件，准点率从 60.00% 升至 66.67%，再点「提交导入」。
3. 在总览点开 16 日的分区版本，比较补录前后的签收数。再运行一次诊断，在「诊断记录」依次打开两次运行，检查历史记录引用的指标版本和证据。
4. 再次提交同一份迟到样例，会复用原批次。在「数据接入」展开初始批次的隔离记录，可以看到未知事件类型和缺少时区的原始输入。

[诊断页面实图](verification/previews/diagnosis.png)

## 补传前核对哪些日报会变

收班时收到一份补录文件，里面既有首次上报的扫描，也有重传行或错行。运营人员读入 CSV 后，可以按物理行号检查预计新增、重复和隔离原因。若补到更早的首发扫描，预览会同时列出原发运日和新发运日，展示两边的发运、签收、准点签收、准点率与分区版本。关闭窗口即可取消，返回修改文件后可再次预览。

一份 8 行合成补录在两个发运日上产生 **3 条新增、2 条重复、3 条隔离**。六个客户端同时预览后，业务库全表内容一致。六次并发确认只生成一个批次，其余五次取得同一回执。另一通道先更新同一分区时，旧凭证收到 409，重读预览后才可入仓。实测也覆盖 5,000 行上限和跨行 CSV 的行号。[HTTP 实测结果](verification/results/import_preview_metrics.json) · [接口及复制成本](BACKEND.md#补录预览与确认)

![扫描补录预览中的发运日指标和逐行隔离原因](verification/previews/scan-import-preview.png)

## 值班人员怎样找到第八件超时运单？

进入「签收催办」。默认按服务器当前时刻查所有已发运、仍无有效签收、已经超时或即将在窗口内到期的运单。队列按承诺时刻从早到晚排列。每行显示最近一次已知扫描的站点和时间，可以直接交给负责班组。

点击「导入催办样例」，会写入 10 件包裹的 20 条合成扫描，并将判断时刻切换到 2026-11-05 10:00（UTC+8）。其中 8 件承诺 09:00 签收，已超时 60 分钟；另 2 件承诺 10:20 签收，进入 30 分钟临期窗口。翻到第二页，从 **QUEUE-008** 建单，再点「查看来源诊断」核对发运和最近到站证据。返回队列点「补录样例回单」，该运单的实际签收时间为 08:55。刷新后剩 7 件超时、2 件临期，已建工单保留首次证据，当前状态变为准点签收。

指定时刻以查询时已入仓的事实重新判断承诺时限。已经补传的签收会影响此时生成的结果，因此回看某次交接应打开它保存的取证记录。翻页使用同一次查询的固定清单。接口边界与保留时间见[后端说明](BACKEND.md)。

![催办队列第二页的超时和临期运单](verification/previews/followups.png)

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

### 在线备份后从消费游标续传

从 `parcel-warehouse` 目录运行下面的命令。`python` 应指向安装了本项目依赖的解释器，也可以使用前文创建的 `.\.venv\Scripts\python.exe`。演练启动两个真实 HTTP 服务，使用脚本自动创建和清理的临时库。

```powershell
python -X utf8 verification/recover_warehouse.py --output verification/results/warehouse_recovery.json
```

首段包含两件合成包裹的三条扫描。第一件承诺 09:00 签收，10:15 查队列时仍缺回单，网点据发运和到站两条扫描建单。脚本保持源服务在线并固定一个较早的 WAL 读取事务，此时备份已经提交的游标 **3**、未结工单、两条取证及其原始批次行号。随后源库收到实际 08:55 签收的回单，游标推进到 **4**，网点关闭工单。

恢复工具先核验归档 SHA-256，再将快照写入新路径。恢复服务读到游标 **3** 和仍待处理的工单，重放首段后从该游标提交签收，再重放续段。两次重放都返回原回执，最终恰有 2 个分段、4 条扫描和 2 个日报版本。恢复库将工单独立转交客户服务，源库仍保留结单记录。报告保留业务计数、两边的工单动作与脚本指纹。[演练脚本](verification/recover_warehouse.py) · [实测报告](verification/results/warehouse_recovery.json)

快照中还有一份 V1 应发清单：2 件应发中 1 件有本站凭证、1 件缺扫，另有 1 件计划外。恢复后逐字段比对清单原始行及两条发运扫描的批次、行号。重传清单并再次核对，仍只保留 1 份清单、1 份交接快照。

## 站点收班时核对应发与实发

进入[发运交班](http://127.0.0.1:8764/#manifests)，点击「载入交班样例」。南城集货站在 11 月 7 日计划发运 A 至 F 共 6 件。已入仓的扫描里，A–D 在本站发运，E 在松山湖发运，F 缺少当日发运扫描。本站还扫到了计划外的 X。值班员可找松山湖核实 E，找始发仓追 F 的扫描和 X 的清单归属。「仅差异」保留这 3 件，点击「清单行」查看应发依据，点击「批次 / 行」查看发运扫描的站点、事件、文件和行号。

点击「补录 F 的发运」。此时仓库已收到次日的到站事件，F 的补传扫描仍归入 7 日。计划内在本站扫到的运单由 **4/6 变为 5/6**，历史快照继续显示原来的缺扫 F。「导入应发清单」支持 UTF-8 文件或粘贴单列 `parcel_id` CSV，选择整站名称与 UTC+8 发运日，提交完整计划以建立或更正版本。清单版本和交接时点分别保存，交接员可选择旧版本，再打开当班凭证。

核对按运单的规范发运记录归属站点与日期。每票取最早的 `SHIPPED`，同时刻按事件号定序。计划内的运单分入本站、异站和当日缺扫三项。计划外只计当天在本站实际发运的其他运单。单纯到站、签收、其他日期的发运均不能替代当日本站发运。整站日计划应来自独立上游，清单表头后可以没有运单，表示该日应发零件；样例使用合成清单和扫描。

实测中，6 个并发请求提交同一版本只建立 1 份清单，6 个并发查核只生成 1 份快照。两人用 V1 编写不同更正时，一份升为 V2，另一份收到 409。流分段重传、同一事件重复、同一运单另一个编号的发运扫描均未增加本站件数。重启服务后，补传前后的两份快照逐字段回读一致。[清单接口与版本规则](BACKEND.md#站点日清单与交接快照) · [HTTP 实测计数](verification/results/manifest_metrics.json)

![南城集货站收班时的三项差异及来源凭证](verification/previews/dispatch-manifest.png)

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
| 30 天 | 3,600 / 6,840 | 12 条 / 1 天 | 39.1 ms（16.9–40.6） | 398.8 ms（365.6–416.5） |
| 90 天 | 10,800 / 20,520 | 36 条 / 3 天 | 45.3 ms（26.6–52.3） | 1,181.6 ms（1,059.4–1,239.1） |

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
.\.venv\Scripts\python.exe verification/manifest_acceptance.py --output verification/results/manifest_metrics.json
.\.venv\Scripts\python.exe verification/import_preview_acceptance.py --output verification/results/import_preview_metrics.json
```

独立 HTTP 验收在临时数据库上启动服务。用 **30 个业务日、360 个包裹、720 条扫描** 进行两次建仓。第一次扣留同一发运日的 6 条签收再补传，第二次从空库倒序一次导入全部事件。补传只修订 1 个分区，其准点率从 **3/6（50%）变为 9/12（75%）**。30 天的六项业务指标逐日与全量结果及按样本手算的期望值一致。脚本还检查了换名重传、换序重传、扫描证据反查，以及进程重启后两版诊断的逐字段回放。[HTTP 验收脚本](verification/acceptance.py)

浏览器验收覆盖页面导入、分区沿革、诊断回放和窄屏操作，并可重新生成截图。首次运行需安装浏览器测试依赖。

```powershell
.\.venv\Scripts\python.exe -m pip install playwright
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe verification/browser.py
.\.venv\Scripts\python.exe verification/browser_expansion.py
.\.venv\Scripts\python.exe verification/browser_handoffs.py
.\.venv\Scripts\python.exe verification/browser_followups.py
.\.venv\Scripts\python.exe verification/browser_manifests.py
.\.venv\Scripts\python.exe verification/browser_import_preview.py
```

### 交班时把差异派给班组

在「发运交班」载入交班样例，点击「派发本快照差异」。异站发运的 E 由运输调度跟进，缺扫的 F 和计划外的 X 由网点运营跟进。点击运单可查建单时的站点、日期、原快照、清单行和扫描来源。更新清单或补传扫描后，先保存新的交班快照，再派发新差异。同站同日同件在已有工单未结时复用原单。

在六件应发样例中，6 名客户端同时派发同一份快照，最终形成 3 张差异工单。F 补扫后，下一份快照仍有 E 和 X 两项，两项都关联原有工单。原始快照和 3 份建单证据在服务重启后保持一致。可以运行 `python -X utf8 verification/dispatch_case_intake.py` 重现。[逐项结果](verification/results/dispatch_intake.json)

![按站点日查看缺扫、异站、计划外工单和负责班组](verification/previews/dispatch-case-intake.png)

### 下一班凭依据办结

值班员可以直接进入[班组待办](http://127.0.0.1:8764/#shifts)，选择本站、受理班组和截止业务日。页面列出查询时仍待核对的工单，按发运业务日从早到晚排序；同日按工单号排序。滞留天数是原业务日到所选截止日相隔的自然日数，发运当天为 0。用「至少滞留天数」可优先处理积压件。

点击「快照」可回看建单当班的清单和原始扫描。「按最新清单复核」会查该件原站点日的最新版应发清单，使用当前首发扫描保存或复用交接快照。经办人仍需核验凭证、填写署名和理由才能办结。每页最多 25 张，后续页沿用首次查询时的工单范围；期间结案会从当前未结集合退出，刷新后可看到新派及复发单。

接口调用从 `GET /api/dispatch-case-scopes` 获取站点、班组及 UTC+8 业务日。查询 `GET /api/dispatch-case-backlog` 时传入 `station`、`team`、`as_of`，可选 `min_days`（默认 0）。下一页继续使用相同筛选，并将返回的 `next_cursor` 作为 `cursor` 传入。`POST /api/dispatch-cases/<id>/checks` 用原工单范围生成当前核对依据，办结继续调用原有复核接口。

一组跨 3 个发运日的合成工单中，指定站点班组筛出 31 张，按 25、6 张分两页返回，其中 27 张已滞留至少 2 天。翻页期间第一页末张办结，下一页仍完整返回余下 6 张。可运行 `python -X utf8 verification/shift_queue_acceptance.py` 复现。SQLite 在线恢复演练找回 2 张原单，恢复库在更正清单后办结其中 1 张，原库仍有 2 张待办。[跨班验收](verification/results/shift_queue_metrics.json) · [恢复结果](verification/results/warehouse_recovery.json)

![按发运站、受理班组和截止日查看跨班待办并查回原始快照](verification/previews/team-backlog.png)

### 核对补传和上游更正版

1. 在上述样例派单后，点击「补录 F 的发运」。工作台用新快照显示本站计划内实发 5/6。在「站点日差异工单」打开 F，填写复核署名和说明，选择「核验快照并办结」。可在「已办结」查看建单时的缺扫、补传批次的文件和行号。
2. 上游核实 E 已调往异站、X 是本站漏列的件，可在「导入应发清单」提交同一站点日的完整更正版（样例 V2 逐行填 A、B、C、D、F、X）。保存新快照后逐单复核。X 有清单行和原本站发运扫描；E 的结案依据是整站更正版已移除该件，且本站当日没有该件发运。两类结案分别登记。
3. 计划外的 X 也可能有更早的实际首发。补传后首发归属上一业务日或另一站点时，在本站当日重新核对。若 X 已从整站差异中消失，系统从该运单当前的首发事实回查原始扫描，保存新旧事件、站点、日期、来源文件与行号，登记为「首发归属更正」。仅有清单中找不到 X 的结果时，工单继续待核实。
4. 下一班根据选定快照查看实际差异。工单表保留建单时的差异和受理班组，缺扫后来变为异站发运时仍由原班组负责交接。登记时填写的署名供班组交接，身份认证由部署环境负责。

独立 HTTP 验收中，6 个不同复核人争办同一张工单，只有一次办结，胜方重试 6 次取回相同结果；重启后 3 份完整结案记录逐项一致。运行 `python -X utf8 verification/dispatch_case_resolution.py` 可复现。[逐项结果](verification/results/dispatch_resolution.json)

另用两套独立运单验证了计划外首发归属更正。旧扫描位于源文件第 2 行，补传的实际首发位于另一文件第 3 行。本站前一日、异站同日分别核销；两次抽走派生首发事实的演练均保留待核实。之后再次补传更早事件并重启，先前结案的原文凭证仍可回放。

![原缺扫依据及补传扫描核销记录](verification/previews/dispatch-case-resolution.png)
