# Policy Atlas · 政策证据台

员工按出差日期、人员身份和住宿计费口径查报销标准，财务核对条款原文。遇到条款冲突或依据不足，可以在原复核单上要求补件、关联制度版本并复查。原问答、经办意见、每轮补件和复查引用都可回放。内置制度和截图数据均为虚构示例。

A travel-expense policy workbench for employees and finance teams. A bounded agent checks the trip date, traveller’s role and whether a lodging limit applies per night or per trip. Finance can request supporting policies, attach specific versions to the original case and recheck the original question. Each round preserves the initial evidence, the reviewer’s note and the new decision. The planner supports offline rules and an optional tool-calling model.

## 启动

### 已交财务的住宿账单遇到新制度

财务收到一份补充通知时，可以先查看它影响了哪些已报入住夜。在「住宿账单预审」查询账单，必要时用「查看上一版」选中当时已交财务的版本，点击「按现行资料试算」。离线 Agent 根据该版存档的身份、城市、每个入住日和实付金额，逐晚检索有效条款，再比较当初和现在的上限、可报、超额及引用。原核证和签档仍可回查。需要正式更正时，请先查阅最新版，填写复核经办人及依据，按原流程保存并交接。

合成样例中，洛阳三晚的原交接可报合计为 1,350.00 元。后来收到的确认函只对 7 月 1 日至 2 日有效，增加了两晚的引用，差额为 0.00 元。另有一份 7 月 2 日的通知把上限写为 500 元，与仍然有效的 460 元规定冲突。该晚实付虽为 430.00 元，仍须财务核实适用规定；试算列出三条当日依据，并将整张单据的试算合计和差额留待核定。6 个并发试算返回完全相同的结果，前后逐行对照 9 张业务表，变动为 0。[HTTP 验收结果](../verification/results/stay_preview_metrics.json)

Finance can preview any signed revision against the current policy library using its original traveller, stay dates and nightly payments. One read transaction keeps all nights on the same policy snapshot. A conflicting or conditional rate leaves the current amount and whole-bill difference pending. The original handover, CSV and nightly evidence remain available. An actual correction requires a separate review of the latest bill.

![洛阳三晚按签档试算，逐夜比较原依据、确认函及冲突通知](../verification/previews/stay-policy-preview.png)

在作品集根目录运行以下命令。HTTP 验收使用 `9871db6` 版服务生成签档和水单更正后再升级，源码归档可用 `--baseline-repo` 指向包含该提交的 Git 仓库。浏览器验收需安装 Playwright 与 Chromium。

```powershell
python -B -X utf8 verification/measure_stay_preview.py --output stay-preview-check.json
python -B -X utf8 verification/browser_stay_preview.py
```

### 核清后交给财务

在首页打开「住宿账单预审」，按账单号查到指定版本。全部入住夜都有适用限额与制度引用后，在「财务交接明细」填写交接人署名。每一晚分别取实付与政策上限的较低值作为政策内可报金额，多出的部分记为超额。其他入住夜尚未用完的额度不参与抵扣。

首次交接的三晚样例实付 1,306.21 元，可报 1,290.20 元，超额 16.01 元。随后收到更正水单，新的可报总额为 1,285.19 元。财务登记本次调减 5.01 元；明细中记录前次已交接的版本及金额。中间保存的草稿复核版本可以跳过。只更新依据且金额相同时，交接变动显示 0.00 元。

从「查看上一版」可回读原交接；「下载财务 CSV」导出该版的逐晚金额和制度原文，末行列出合计及本次可报变动。待核实的入住夜需要先补件，过期且尚未交接的版本需要回到最新版。交接人由经办人自行署名，报销审批及支付由财务处理。[查看逐项验收](../verification/results/stay_handover_metrics.json)

The finance handover records the exact claim revision, nightly payments, eligible amounts, excess and cited clauses. A correction names the last revision actually handed over and reports the change against it. Saved CSV files remain available for finance to reconcile later.

![住宿账单更正交接记录列示三晚依据、前次金额和本次调减 5.01 元](../verification/previews/stay-finance-handover.png)

在作品集根目录运行以下命令可重建上一公开版本的 SQLite 账单，再切换到当前服务验收。命令需要包含提交 `20d8224` 的 Git 历史；从源码压缩包运行时，可加 `--baseline-repo` 指定对应的 Git 仓库目录。

```powershell
python -B -X utf8 verification/measure_stay_handover.py --output stay-handover-check.json
```

### 一张住宿账单跨了两版制度

员工从首页进入「住宿账单预审」，填写账单号、出差人员身份、每晚的入住日期、城市和实际支付金额。每晚可以是一座不同的城市。系统针对该晚运行离线政策核证，分别保存引用、人民币分和待核实原因。该页处理个人人民币住宿费。多人分摊、外币费用、仅按房间计价的上限和附有特殊条件的条款由经办人核定。页面上的超额合计仅涵盖已经核实的夜晚。

例：6 月 30 日和 7 月 1 日住晋中，适用的每晚上限从 450 元变为 480 元，实际支付 450.01 元和 475.20 元，已核实超额为 0.01 元。第三晚黄石仅有行程总限额，该晚保持待核实。保存后可按原账单号查阅快照。相同原始明细重复提交会取回同一份结果。

The nightly bill desk checks the actual amount paid against the policy in effect for each stay date. It reports confirmed excess separately from nights requiring review. [逐晚验收数据](../verification/results/stay_bill_metrics.json)

![逐晚住宿账单的已核实超额、待核实金额与制度原文](../verification/previews/stay-bill.png)

### 水单更正或制度补齐后再核

在「住宿账单预审」输入原账单号，点「查已存账单」。按更正水单修改日期、城市或实付金额；只补制度时，先在制度库导入文件，再用原明细登记复核。填写经办署名及依据后保存新版。差异区按入住日列出更正前后的金额、上限和引用，并记录新增或撤回的入住夜。「查看上一版」可连续回放至原账单。

实测中，晋中水单由 450.01 元更正为 445 元，该晚超额降为 0。黄石补齐每晚 365 元的制度后，381 元实付可核出超额 16 元。另一晚的金额及依据保持一致。6 名经办人从同一版提交复核，1 份成功，其他 5 份收到版本冲突。经办署名由受信任的填写人提供；凭据真实性与付款审批由业务人员核验。

An amended hotel receipt or a newly supplied policy can be reviewed against the original stay dates. Each saved version records the operator, rationale, changed dates and cited clauses. [复核量化结果](../verification/results/stay_recheck_metrics.json)

![原账单与更正水单的逐晚差异](../verification/previews/stay-recheck.png)

需要 Python 3.9 或更高版本。已在 Windows、Python 3.9.25、Flask 3.1.2、SQLite 3.51.0 实测。在本目录执行以下 PowerShell 命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python app.py --port 8762
```

已有 Flask 环境可直接执行 `python app.py --port 8762`，在浏览器访问工作台。首次启动会导入 3 份示例制度、9 条原文。SQLite 数据默认保存在 `var/atlas.sqlite3`，可用 `POLICY_ATLAS_DB` 指定持久化路径。[打开政策证据台](http://127.0.0.1:8762)

开发服务默认监听 `127.0.0.1`。WSGI 入口为 `app:create_app()`。通过反向代理使用时，设置 `POLICY_TRUSTED_HOSTS` 为逗号分隔的确切主机名或 IPv4 地址，例如 `policy.example.org,127.0.0.1`；此配置替换默认的 `localhost,127.0.0.1`。代理须保留原始 Host，并为 WSGI 提供客户端访问的协议，使浏览器提交的 Origin 与对外地址一致。应用只信任配置的主机，并拒绝跨源浏览器写入。

## 三分钟演示

### 员工问一晚可以报多少

在「制度库」新建《佛山驻点住宿办法》，将以下两条示例制度逐行粘贴并保存。

```text
佛山出差住宿每人每晚报销上限为420元。
佛山出差住宿每次行程报销上限为3000元。
```

在「制度检索」问“佛山出差住宿每晚能报销多少钱？”。答复引用第一条，核对明细列出两条原文采用的计费口径。点击第二条的条号可查看整趟行程标准。改问“佛山出差住宿每次行程限额是多少？”会引用第二条。若只问“佛山出差住宿限额是多少？”，系统会请员工说明想查哪一种。每次答复都可从「运行记录」回放。

系统按制度原文分别核对每晚和每次行程限额。明确问每人或每间房时，也会检查制度使用的分母。仅有押金、推荐价或难以把金额对应到口径的条款时，经办人可从原问题提交复核。一趟旅行有多少晚、账单实际支出多少，仍由经办人结合单据核实。[合成案例与逐题结果](../verification/results/lodging_basis_metrics.json)

同一组 15 个合成问题按答复状态、金额和引用原文逐题核对，上版通过 9 题，本版通过 15 题。另有一张榆林复核单，员工问每晚上限。先补一份写着每次行程 980 元的制度，原单继续待补件；再补一份写着每晚 425 元的制度，才引用该条办结。

在包含 Git 历史的作品集根目录执行以下命令。脚本从提交 `9440730` 取出旧版，与当前工作树分别启动 HTTP 服务，使用相同的问题、出差日期、身份和文件。若使用源码压缩包，可加 `--baseline-repo` 指向含该提交的仓库目录。

```powershell
python -B -X utf8 verification/measure_lodging_basis.py --output lodging-run.json
```

![同一份制度中每晚与每次行程两条标准的引用依据](../verification/previews/policy-lodging-basis.png)

### 制度冲突和缺件怎么办

1. 在「制度检索」提交“北京出差住宿每晚能报销多少钱？”。展开证据原文，可看到 650 元的原始条款和四步运行轨迹。点击引用打开制度全文。
2. 到「制度库」添加《北京出差执行细则》，正文填写“北京出差住宿每人每晚报销上限为580元。”。也可读取 UTF-8 TXT 再保存，每个非空行单独编号。
3. 再次提出同一问题。工作台提示“条款待核”，展示 580 元与 650 元两份依据。到「运行记录」打开第一次查询，仍能看到当时的 650 元依据。
4. 点击「提交人工复核」，到「复核队列」打开待处理单。填写经办署名，选择「给出执行意见」并记录如何处理争议。在「已办结」和「运行记录」中都能找到这条意见和原有两份冲突证据。
5. 问“北京出差酒店可以带宠物吗？”。资料缺少宠物条款时返回“依据不足”，同样可以提交复核。补充资料后可导入制度、重新发起查询，新查询保存独立的运行记录。

![同一出差日期命中两条住宿标准，复核岗记录执行意见](../verification/previews/policy-atlas.png)

### 复核的处置与身份

每次原始查询最多建一张复核单。「给出执行意见」直接办结，「要求补充材料」进入待补件队列。首次经办署名、意见和时间单独保存。两位经办人同时提交不同意见时，首个成功事务保留意见，后续提交返回冲突。原始 Agent 的结论、引用和轨迹始终从当次运行快照回放。

### 在原单补充制度并复查

1. 选择出差日期、人员身份“实习生”，查询“南通出差住宿每晚限额是多少？”。当制度库中尚无依据时，提交复核并要求补充该日期适用于实习生的标准。
2. 从「复核队列 → 待补件」打开原单。选已有制度版本，或点「导入新的制度版本」，填写“南通出差住宿每晚限额为390元，仅适用于实习生。”，设置覆盖出差日期的有效期。导入完成会回到原单，并选中新版本。
3. 填写本轮署名、补件说明，点击「按原问题、日期和身份复查」。原单可并排核对原答复、各轮补件及复查结论。进入子运行可读引用和工具轨迹，也可返回原单。

![复核岗在原单补入有效制度后，以原日期和实习生身份查到390元依据](../verification/previews/policy-supplement.png)

复查使用离线规则检索届时已入库的制度，沿用原问题、出差日期及填写的身份。每轮登记 1 至 12 个具体制度版本。只有复查得到确定答复，且至少一个本轮关联版本实际提供引用，原单才办结。补入无关、失效或仍有冲突的制度时可继续下一轮。库中其他版本单独支持答案时，原单仍等候能支持结论的补件。初次模型查询的补件也走服务端离线复查，模型服务不会接收补件说明。

旧版已经保存“要求补充材料”的复核单自动出现在「待补件」队列，原意见时间仍可查阅。每轮使用上次读取的版本号，同版同内容重试返回同一子运行，不同内容争用该轮返回 HTTP 409。离线核查、子运行写入和原单关联在同一 SQLite 事务内完成。复查失败未提交事务时，以原版本号重试即可。

经办署名由填表人提供。此版本面向受信任的操作人员，应用自身没有账户登录、角色授权或身份核验，复核意见也不会触发报销审批或付款。多人使用时，访问权限由部署环境控制。

### 备份并恢复待补件的复核单

服务运行时，可对 `POLICY_ATLAS_DB` 指向的制度库执行在线备份。下面的 PowerShell 命令从本目录运行，使用默认库路径。备份和恢复各需一个尚未占用的目标文件名。妥善保存备份返回的 SHA-256，恢复时用它校验归档。

```powershell
$archiveSha = python ../verification/sqlite_backup.py backup ./var/atlas.sqlite3 ./atlas-backup.sqlite3
python ../verification/sqlite_backup.py restore ./atlas-backup.sqlite3 ./atlas-restored.sqlite3 --sha256 $archiveSha
```

在另一个终端将 `POLICY_ATLAS_DB` 设为恢复文件的绝对路径，执行 `python app.py --port 8763`。到「运行记录」回放原问答，再到「复核队列 → 待补件」核对经办意见、已补制度和各轮引用。归档包含制度正文和经办记录，应由有权读取原库的人员保管。

合成演练用两个独立的服务进程检验这个过程。源服务在线提交冲突问答与首轮补件，测试持有更早的 WAL 读事务。恢复后，原问答的 2 条引用和首轮复查的 3 条引用连同出差日期、人员身份及工具轨迹均逐字段相同。快照后源库新增两份制度和一条子运行。北京同一已交接账单在恢复库按每晚 650.00 元试算，在源库因新增通知与原标准冲突而待核。恢复库继续提交第二轮，旧轮与新轮各重试一次，只有一次新建子运行。两库各自记录了不同的第二轮材料，仍有冲突的原单留在待补件队列。重启恢复服务后再次核对全部历史。[演练结果](../verification/results/policy_recovery.json)

从本目录运行 `python -X utf8 ../verification/recover_policy.py` 可在临时库中复现。附加 `--output <文件名>` 可保存合成指标。

### 按出差日期核验

在「制度库」另存两份《苏州差旅标准》。第一份写“苏州酒店住宿每晚限额为460元。”，截止日期设为 2026-06-30。第二份写“苏州酒店住宿每晚限额为520元。”，生效日期设为 2026-07-02。查询“苏州住宿每晚限额是多少？”时，可以核对以下四种结果。

| 出差日期 | 工作台行为 |
| --- | --- |
| 2026-06-30 | 引用截止当天仍有效的 460 元条款。 |
| 2026-07-01 | 两个版本之间存在空档，提示依据不足。 |
| 2026-07-02 | 引用当天生效的 520 元条款。 |
| 留空 | 命中有时间限制的相关制度，提示补充出差日期。 |

生效、截止都含当天，留空的一端表示该方向没有日期限制。两个有效版本重叠且金额不同会触发冲突核查。每次查询按结构化的「出差日期」字段筛选，系统不从问题正文猜测日期。历史页可按显示的出差日期识别同一问题的不同运行，回放保存的原始结论和引用。

既有 SQLite 库会在启动时自动添加可空日期列。既有制度视作无日期限制，文档 ID、条款 ID、旧版摘要和历史快照保持兼容。相同标题、相同条款、相同起止日期重复导入时复用同一版本；变更任一日期可创建独立版本。没有相关限期条款时，原有提问方式继续适用。

## 从浏览器到证据

### 人员身份影响住宿限额时

导入“宁波出差住宿每晚限额为560元，仅适用于项目负责人，实习生除外。”，再问“宁波出差住宿每晚限额是多少？”。

| 操作 | 可以核对的结果 |
| --- | --- |
| 身份留空 | 提示补充身份。页面显示适用、排除人群及对应条款，金额引用为空。点击「补充身份再查」会回到原问题和日期。 |
| 填写“项目负责人” | 新查询给出 560 元及原文。也可直接问“项目负责人的宁波出差住宿限额是多少？”。 |
| 填写“实习生” | 可看到原文排除了该身份，答复提示补充适用制度。仅凭此条无法判断实习生是否可报销。 |
| 另有无身份限制的标准 | 以确实适用于该身份的条款核验。若同一身份同时适用两份不同金额标准，返回冲突并列出两份原文。 |

![制度按人群区分时，查询详情展示适用条件和补充身份入口](../verification/previews/policy-audience.png)

身份由使用者填写或由问句中的明确身份词识别，属于此次查询的条件。服务端用限定词和角色名解析每行原文，包括“仅适用于”“不适用于”“除外”和并列名单。内置角色及常见别名见 `audience.py`，界面从 `/api/config` 读取可选身份。系统不推断组织层级，也不把经办人署名作为出差人员身份。并列提到不同身份或填写无法识别的身份时，需要使用者核对问题与输入。明确限定但名单解析不全时，系统提示核实条款，可提交人工复核。遇到同一条款写有多种身份和不同金额时，建议按适用人群整理成独立条款并核实原文。

每个新快照保留填写值、识别出的身份、限定名单、原文和核验结果。`citations` 只含可以支撑业务结论的原文，另可在「人员适用范围」查看某条为何被排除。已有数据库仅需给运行表添加可空的身份列，条款原文在核验时解析，已有制度无须重新导入。旧快照逐字回放。

| 模块 | 实现与取舍 |
| --- | --- |
| 客户端 | HTML、CSS、JavaScript。检索、TXT 导入、引用跳转、状态反馈、历史回放及窄屏布局。所有用户文本均以文本节点展示。 |
| 数据层 | Flask JSON API、SQLite WAL。文档、按行条款、倒排索引在同一事务提交。唯一摘要包含标题、条款和有效期，并发重复导入只产生一个版本。 |
| 检索 | 中文词组归一化和字符二元组。SQL 在排序和候选上限之前按出差日期过滤，其后按索引重合度召回候选。核证器用原问题的主题、地点、数值和剩余限定词筛选原文。 |
| Agent | 离线规则规划按检索、读取、核验、提交执行。模型读取条文摘录后，可选择核验，或改写关键词补检一次。补检会优先排列新检索的命中项，并要求再次读取。每次检索均覆盖原问题，整个流程最多 6 步。 |
| 核验 | 结论引用逐字原文。金额、天数不同或识别到相反报销许可时提示人工核对。条件不足或候选数超过 96 时拒答。 |
| 审计 | 每次运行保存问题、模式、状态、用时、工具参数、观察结果和引用快照。模型调用出错也留存失败记录。历史页显示最近 50 次，可按 ID 回放更早查询。 |
| 复核 | `reviews` 保存初次意见，`review_supplements` 按原单与轮次记录关联版本及独立子运行，`review_cases` 提供当前状态。队列按待处理、待补件、已办结筛选，每页 20 单。 |

词法核验最适合一次询问单个费用项目或流程。未覆盖的同义表达可能拒答。生效日期以导入时填写的字段为准。职级优先级、条款效力等需要人工判断。演示样例与固定评测覆盖的领域是中文国内差旅。

## 接入模型规划

默认 `tools` 协议适用于支持 Chat Completions 形式的 `tools`、`tool_choice: required` 和结构化 `tool_calls` 的模型服务。在 PowerShell 设置服务地址和已加载模型名称，再启动应用。

```powershell
$env:POLICY_MODEL_PROTOCOL = 'tools'
$env:POLICY_MODEL_BASE = 'http://127.0.0.1:8000/v1'
$env:POLICY_MODEL_NAME = '<已加载模型名称>'
python app.py --port 8762
```

Ollama 支持原生结构化动作协议。将模型名称替换为 `ollama list` 列出的标签。

```powershell
$env:POLICY_MODEL_PROTOCOL = 'ollama'
$env:POLICY_MODEL_BASE = 'http://127.0.0.1:11434'
$env:POLICY_MODEL_NAME = 'qwen3:0.6b'
$env:POLICY_MODEL_NO_THINK = '1'
python app.py --port 8762
```

此模式向服务根地址下的 `/api/chat` 发送非流式请求，温度设为零，使用 JSON Schema 约束当步的合法动作。检索动作必须给出关键词，其他动作的关键词必须为空。服务端解析模型的 `message.content`，通过与 tools 协议相同的校验后执行。每次模型任务快照中的 planner 字段记录实际协议和模型名称，协议错误会出现在失败轨迹中。[Ollama Chat API](https://docs.ollama.com/api/chat)

如果服务要求鉴权，在进程环境中提供 `POLICY_MODEL_KEY`。可按模型服务的响应速度设置以下参数，重启工作台后生效。

| 环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| POLICY_MODEL_TIMEOUT | 60 | 每次模型 HTTP 操作的网络等待超时，支持 1–300 的整数秒。 |
| POLICY_MODEL_MAX_TOKENS | 256 | 每次模型生成的 token 预算，tools 协议通过 max_tokens 发送，Ollama 通过 num_predict 发送，支持 64–1024 的整数。 |
| POLICY_MODEL_NO_THINK | 0 | 设为 1 时在系统提示中加入 /no_think。Ollama 同时发送 think=false。 |

例如，Qwen3 首轮加载较慢时，可设置 `$env:POLICY_MODEL_TIMEOUT = '120'` 和 `$env:POLICY_MODEL_NO_THINK = '1'`。模型是否执行软开关取决于具体模型和模板。[Qwen3 官方说明](https://qwenlm.github.io/zh/blog/qwen3/)

在界面显式切换「模型工具规划」后，后端向该服务发送问题、出差日期、填写的人员身份、工具运行摘要和最近一次读取的候选摘录，每次请求最多包含 3 条摘录，每条为原文前 120 字并附条款 ID 和制度有效期。补查后重新读取期间清空上一批摘录。离线规划是默认选项。模型请求失败会在轨迹中显示并结束。模型规划只读工具动作，服务端按原问题与输入身份完成核验。人工复核记录独立存放，模型请求不包含经办署名或意见。两种协议与真实模型各自的验证范围见下节，新增的身份边界使用受控 HTTP 替身实测。

### Ollama 模型实测

加入有效期字段前，在 Ollama 0.40.19 与 `qwen3:0.6b` 上，用相同的北京住宿问题验证两轮正常与冲突场景。每轮均通过状态与原文引用断言。模型可在首次读取后直接核验，也可改写补检并重读，因此实际轨迹为 4 或 6 步。日期过滤新增的模型请求参数和摘录范围另以受控协议测试验证。

| 原生结构化动作场景 | 实测结果 |
| --- | --- |
| 初始数据库，只有一条北京住宿标准 | 两轮分别用 6、4 步返回 answered，均引用 650 元原文。[第二轮运行快照](../verification/results/answered.json) |
| 再导入每晚 580 元的北京住宿补充细则 | 两轮分别用 4、6 步返回 conflict，均引用 650 元和 580 元两份原文。[第二轮运行快照](../verification/results/conflict.json) |

复现时在本项目目录执行以下命令。组合项目内的脚本每次自动启动新进程、分配端口并使用独立的临时数据库。模型再次运行时可选择不同的合法路径，脚本断言结论、原文及完成状态。

```powershell
$env:POLICY_MODEL_PROTOCOL = 'ollama'
$env:POLICY_MODEL_BASE = 'http://127.0.0.1:11434'
$env:POLICY_MODEL_NAME = 'qwen3:0.6b'
$env:POLICY_MODEL_NO_THINK = '1'
$env:POLICY_MODEL_TIMEOUT = '120'
python ..\verification\model_smoke.py
python ..\verification\model_smoke.py --conflict
```

同一模型的兼容 tools 端点在单一条款用例中首次超时，延长等待后仍未给出可用的 tool_calls。失败已进入运行轨迹。tools 协议的功能覆盖来自 HTTP 替身，原生协议的上述两项结果来自实际模型。若要复核兼容端点，在上述环境中切换两项参数后运行同一单一条款脚本。

```powershell
$env:POLICY_MODEL_PROTOCOL = 'tools'
$env:POLICY_MODEL_BASE = 'http://127.0.0.1:11434/v1'
python ..\verification\model_smoke.py
```

## 复现验收

```powershell
python -X utf8 evaluate.py
python -X utf8 -m unittest discover -s tests -v
```

- 题集位于 `evaluations.json`。18 题中，7 题应给出带来源的答案，10 题应拒答，1 题应提示跨文档冲突。评测逐条检查状态、关键事实、空引用或原文一致性，输出逐类通过数和未通过的问题。固定题集与规则共享领域词汇，分数仅用于回归。
- 日期题集 `date_evaluations.json` 的 9 题逐项验证当天适用的版本 ID、原文、起止日期和结论，覆盖闰年、单边日期、重叠首日、区间空档和缺日期。实测原题 18/18、日期题 9/9。
- 48 个自动化测试中，12 个覆盖检索评测、10 次并发重复导入、跨文档冲突、重启后回放、相反许可条款、候选溢出、输入错误及两种模型协议。模型日期测试放入 101 条过期文本以及有效条款，确认检索在候选上限前排除过期版本，模型端可见出差日期与有效条款摘录。3 个签档试算测试覆盖引用重排、精确到分的增减、零额度，以及第一晚核完后并发导入政策仍保持整单读取一致。
- 另 5 个测试覆盖复核提交与办结重试、6 个并发客户端竞争、无效意见或状态、队列分页、旧库加表，以及受信主机和浏览器同源限制。6 个客户端对同一运行提交不同意见，只能有 1 个成功，其余 5 个收到 HTTP 409。
- 8 个身份测试覆盖结构化和自由提问、缺失或矛盾身份、通用条款与人群标准并存、多段排除中混有未知角色、跨日期名单、历史原文回放和未知输入。模型替身将检索词改为项目负责人，服务端仍按原始实习生身份排除。浏览器验收还走通了追问、补充身份重查及刷新后回放。
- 4 个独立 Python 进程同时启动升级旧库，检查旧版导入幂等、原 ID 可查和历史原样回放。针对旧库初次切换 WAL 的锁竞争增加有界重试后，单独重复该测试 32 轮均通过。
- 6 个测试覆盖多轮补件、版本乱序及幂等重放、8 个客户端并发提交、子运行写入后的故障回滚、旧版复核数据兼容，以及必交材料数的正反例。
- 11 个住宿限额测试覆盖每晚和每次行程、每人和每间房、押金和参考价、带千分位的金额、同口径冲突、历史回放及模型改写检索词。模型替身把“每晚”改写成“每次行程”后，服务端仍按员工原问题给出每晚制度的引用。
- 浏览器验收覆盖日期与身份核查、冲突单的执行意见，以及待补件单从导入制度、回到原单到办结的全过程。刷新后从历史回放原始证据和补件子运行，窄屏也能返回原单。安装 Playwright 与 Chromium 后，运行 `python ../verification/browser_policy.py` 可重现并刷新截图。

对照实验复用相同条款、问题、索引和排序。基线总是直接返回排名第一的条款，无候选时才拒答。可答命中要求返回正确状态，且引用原文包含题目预期的事实。

| 固定题集指标 | Top-1 直接回答 | Agent 条件核验 |
| --- | ---: | ---: |
| 可答问题命中数（7 题） | 7 | 7 |
| 依据不足时给出答案的次数（10 题） | 9 | 0 |
| 冲突识别数（1 题） | 0 | 1 |
| 总通过数（18 题） | 8 | 18 |

### 差旅审单质量对照

新增 12 个审单情境。临时库保留 3 份内置制度（9 条原文），再分两次导入 10 份虚构制度。首轮检查同城不同费用、两项必交凭证、特定人群例外等问题。第二轮加入两份临时住宿通知和两份互相矛盾的轮渡规定，检查三份有效文件能否同时引用、未提供出差日期时是否拒答，以及通知过期后能否回到原标准。更新后重新打开数据库，逐字段核对最初的住宿查询快照，1 次检查通过。[案例与预期条款](quality_cases.json)

两种方法使用同一份语料、倒排索引、排序和出差日期过滤。Top-1 直接引用第一条命中，候选为空时才拒答。离线 Agent 使用实际 HTTP 业务路由的 Flask 测试客户端完成查询。逐题检查预期状态、关键事实、引用条款集合及其文档、序号、原文和有效期。要求说明日期的拒答还须给出日期提示。固定案例允许复核工程效果，不能据此估计真实财务人员的使用准确率。[逐题输出与评测环境](metrics.json)

| 新审单集指标 | Top-1 | 离线 Agent |
| --- | ---: | ---: |
| 满足全部判据 | 4/12 | 12/12 |
| 可答题正确且依据完整 | 4/6 | 6/6 |
| 资料不足题正确拒答、引用为空 | 0/4 | 4/4 |
| 冲突题提示核对并列齐依据 | 0/2 | 2/2 |
| 应拒答或提示冲突时仍给出确定答案，越低越好 | 6/6 | 0/6 |
| 所有应给出依据的题中，引用集合完全正确 | 4/8 | 8/8 |

同一组 12 题中，加入人员核验前严格通过 10 题。人员限定修正了桂林实习生案例，增至 11 题。本次补上“乘客运轮渡后，财务要核对哪两份材料？”这一类清单问法，按活动核对条款中的实名船票和支付回单，12 题均通过。规则只在明确的清单提问中解析材料数量，逐条识别原文明示的必交项目。重复同一项、缺一项、来自其他活动或二选一的凭证均不能凑足数量。其他开放问法仍可能漏答，固定样本不能代表真实使用准确率。语料、题目和预期条款均沿用原版。

复测使用 Windows、Python 3.9.25、SQLite 3.51.0、Flask 3.1.2；每次运行创建独立数据库，全程离线。以下命令保存逐题结果和评测所用源码摘要。原有 18 道检索题、9 道日期题单独输出，本节 12 个情境单独计分。

```powershell
python -X utf8 measure_quality.py --output metrics.json
```

**简历表述**　在差旅制度检索工作台实现身份条件核验、冲突识别、原单补件及引用回放。12 个合成审单情境中，同索引 Top-1 基线严格通过 4 题，离线 Agent 通过 12 题。在 6 个应拒答或提示冲突的情境中，两者给出确定答案的次数分别为 6 和 0。

### 三年制度归档的核查范围

在 4 个城市、36 个月的合成归档中导入 144 份月度文件，另保留系统自带的 9 条条款。按城市各取 3 个出差日，12 次查询都从 HTTP 工具轨迹核实实际读取了 7 条候选。10 次给出了对应月份的金额及原文，1 次提示同月两份文件冲突并列出两条依据，1 次在制度空档返回依据不足。对四座城市分别省略日期时，每次都读到 96 条核查上限并拒答。补充通知入库、进程重启后，通知发布前的答复仍能逐字段回放。[逐次结果](../verification/results/policy_archive_metrics.json)

在作品集根目录执行 `python -X utf8 verification/measure_policy_archive.py` 可复现；追加 `--output <文件名>` 可保存报告。这个实验统计给定日期条件下的候选条数，用户等待时间另需单独计时。[归档生成与核对脚本](../verification/measure_policy_archive.py)

## HTTP 接口

| 方法 | 路径 | 请求与返回 |
| --- | --- | --- |
| GET | `/api/stays/<reference>/versions/<revision>/handover/preview` | 已交接版可试算，未交接返回 404。返回完整原交接 `handover`、逐晚的 `signed` 与 `current`、差异 `change` 及处理建议 `next_action`。任一晚待核时，`eligible_cents` 和 `delta_eligible_cents` 均为 null。差额以所选交接版为基数，金额以人民币分表示。 |
| GET | /api/config | 模型模式开关和可选的规范人员身份 applicant_roles。 |
| GET / POST | /api/documents | 列表或导入。导入 JSON 包含 title、body 和可选的 valid_from、valid_to。新增返回 201，相同版本返回 200。 |
| GET | /api/documents/<id> | 标题及条款原文，包含条款 ID 与序号 |
| POST | /api/runs | JSON 包含 question 及可选 mode（offline 或 model）、travel_date、applicant_role。身份接受 1 至 40 字的单行文本、null 或省略。返回 201 与完整快照。 |
| GET | /api/runs | 最近 50 次运行摘要 |
| GET | /api/runs/<id> | 该次运行快照 |
| GET / POST | /api/runs/<id>/review | 读取该次运行的复核单，未提交时返回 `{"review": null}`。POST 空 JSON 对象提交，首次返回 201，重试返回现有记录与 200。 |
| POST | /api/runs/<id>/review/resolve | JSON 包含 reviewer、decision、note。guidance 办结，request_documents 转入待补件。成功或原样重试返回 200，不同意见冲突返回 409。 |
| POST | /api/runs/<id>/review/supplements | 提交 expected_revision、document_ids、reviewer、note。初始 revision 为 0。首次 201，同版同内容重放 200，返回 review 和 supplement。查无制度返回 404，状态或版本冲突返回 409。 |
| GET | /api/reviews?state=pending&page=1 | state 可取 pending、awaiting_documents、resolved，默认待处理，第 1 页。返回 items、total、page、page_size。 |

正常业务结果为 `answered`、`insufficient`、`conflict`。模型错误返回 HTTP 502 及 `failed` 快照，可按其 ID 回查。数据库暂不可用返回 503。

需确认身份时，`status=insufficient`、`clarification="applicant_role"`、`citations=[]`。新快照中，`applicant_role` 保存结构化填写值，`role_check.role` 是识别后的角色，`role_check.source` 表示字段、问题文本、缺失、歧义或未知来源，`role_check.clauses` 保存相关限定条款和判定。身份已明确但条款排除该人时，`clarification` 为 null，可以补充制度或提交复核。

住宿限额查询的 `basis_check` 随每次运行保存，含所问口径 `requested` 和逐条核对记录 `clauses`。每条带有制度 ID、条号、原文、识别出的口径和判定结果。需要选择每晚或每次行程时，`clarification="amount_basis"`，本次答复的 `citations` 为空。较早的运行按保存时的字段回放。

上述三个日期字段接受公历日期字符串 `YYYY-MM-DD`、null 或省略。非法日期、时间戳及倒置的有效期返回 HTTP 400。新快照在顶层保存 travel_date，每条引用保存 valid_from、valid_to；查询旧运行时返回原始快照。

