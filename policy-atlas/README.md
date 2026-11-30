# Policy Atlas · 政策证据台

面向企业差旅报销的本地制度检索工作台。使用者导入制度、提出问题，再从每条答复跳到原文。财务可以回放某次查询使用的工具、耗时、引用和当时的结论。内置资料均为虚构示例。

A local evidence workbench for travel-expense policies. A bounded agent retrieves policy clauses, checks the evidence and saves a replayable decision. It supports offline execution and an optional tool-calling model.

## 启动

需要 Python 3.9 或更高版本。已在 Windows、Python 3.9.25、Flask 3.1.2、SQLite 3.51.0 实测。在本目录执行以下 PowerShell 命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python app.py --port 8762
```

打开 [本机政策证据台](http://127.0.0.1:8762)。已有 Flask 环境可直接运行 `python app.py --port 8762`。首次启动自动导入 3 份制度、9 条样例。SQLite 数据默认保存在 `var/atlas.sqlite3`，可用 `POLICY_ATLAS_DB` 指定其他路径。服务仅绑定本机，适合个人演示。

## 三分钟演示

1. 在「制度检索」提交“北京出差住宿每晚能报销多少钱？”。展开证据原文，可看到 650 元的原始条款和四步运行轨迹。点击引用打开制度全文。
2. 到「制度库」添加《北京出差执行细则》，正文填写“北京出差住宿每人每晚报销上限为580元。”。也可读取 UTF-8 TXT 再保存，每个非空行单独编号。
3. 再次提出同一问题。工作台提示“条款待核”，展示 580 元与 650 元两份依据。到「运行记录」打开第一次查询，仍能看到当时的 650 元依据。
4. 问“北京出差酒店可以带宠物吗？”。资料缺少宠物条款时返回“依据不足”，引用为空。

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

| 模块 | 实现与取舍 |
| --- | --- |
| 客户端 | HTML、CSS、JavaScript。检索、TXT 导入、引用跳转、状态反馈、历史回放及窄屏布局。所有用户文本均以文本节点展示。 |
| 数据层 | Flask JSON API、SQLite WAL。文档、按行条款、倒排索引在同一事务提交。唯一摘要包含标题、条款和有效期，并发重复导入只产生一个版本。 |
| 检索 | 中文词组归一化和字符二元组。SQL 在排序和候选上限之前按出差日期过滤，其后按索引重合度召回候选。核证器用原问题的主题、地点、数值和剩余限定词筛选原文。 |
| Agent | 离线规则规划按检索、读取、核验、提交执行。模型读取条文摘录后，可选择核验，或改写关键词补检一次。补检会优先排列新检索的命中项，并要求再次读取。每次检索均覆盖原问题，整个流程最多 6 步。 |
| 核验 | 结论引用逐字原文。金额、天数不同或识别到相反报销许可时提示人工核对。条件不足或候选数超过 96 时拒答。 |
| 审计 | 每次运行保存问题、模式、状态、用时、工具参数、观察结果和引用快照。模型调用出错也留存失败记录。历史页显示最近 50 次，可按 ID 回放更早查询。 |

词法核验最适合一次询问单个费用项目或流程。未覆盖的同义表达可能拒答。生效日期以导入时填写的字段为准。职级优先级、条款效力等需要人工判断。演示样例与固定评测覆盖的领域是中文国内差旅。

## 接入模型规划

默认 `tools` 协议适用于支持 Chat Completions 形式的 `tools`、`tool_choice: required` 和结构化 `tool_calls` 的模型服务。例如，在 PowerShell 为已经安装并加载工具模型的本地服务设置以下变量，然后启动应用。模型名称填写本机服务实际提供的名称。

```powershell
$env:POLICY_MODEL_PROTOCOL = 'tools'
$env:POLICY_MODEL_BASE = 'http://127.0.0.1:8000/v1'
$env:POLICY_MODEL_NAME = '<已加载模型名称>'
python app.py --port 8762
```

对本地 Ollama 模型也可使用原生结构化动作协议。将模型名称替换为本机 `ollama list` 已有的标签。

```powershell
$env:POLICY_MODEL_PROTOCOL = 'ollama'
$env:POLICY_MODEL_BASE = 'http://127.0.0.1:11434'
$env:POLICY_MODEL_NAME = 'qwen3:0.6b'
$env:POLICY_MODEL_NO_THINK = '1'
python app.py --port 8762
```

此模式向服务根地址下的 `/api/chat` 发送非流式请求，温度设为零，使用 JSON Schema 约束当步的合法动作。检索动作必须给出关键词，其他动作的关键词必须为空。服务端解析模型的 `message.content`，通过与 tools 协议相同的校验后执行。每次模型任务快照中的 planner 字段记录实际协议和模型名称，协议错误会出现在失败轨迹中。[Ollama Chat API](https://docs.ollama.com/api/chat)

如果服务要求鉴权，在进程环境中提供 `POLICY_MODEL_KEY`。可按本机速度设置以下参数，重启工作台后生效。

| 环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| POLICY_MODEL_TIMEOUT | 60 | 每次模型 HTTP 操作的网络等待超时，支持 1–300 的整数秒。 |
| POLICY_MODEL_MAX_TOKENS | 256 | 每次模型生成的 token 预算，tools 协议通过 max_tokens 发送，Ollama 通过 num_predict 发送，支持 64–1024 的整数。 |
| POLICY_MODEL_NO_THINK | 0 | 设为 1 时在系统提示中加入 /no_think。Ollama 同时发送 think=false。 |

例如，在本地 Qwen3 首轮加载较慢时，可设置 `$env:POLICY_MODEL_TIMEOUT = '120'` 和 `$env:POLICY_MODEL_NO_THINK = '1'`。模型是否执行软开关取决于具体模型和模板。[Qwen3 官方说明](https://qwenlm.github.io/zh/blog/qwen3/)

在界面显式切换「模型工具规划」后，后端向该服务发送问题、出差日期、工具运行摘要和最近一次读取的候选摘录，每次请求最多包含 3 条摘录，每条为原文前 120 字并附条款 ID 和制度有效期。补查后重新读取期间清空上一批摘录。离线规划始终是默认选项。模型请求失败会在轨迹中显示并结束。模型只规划只读工具动作，证据筛选和原文引用由本地工具完成。本项目的协议测试运行本地 HTTP 替身，覆盖依据真实摘录选择补检、重新读取以及非法调用。

### 本地模型实测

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

同一模型的兼容 tools 端点在本机的单一条款用例中首次超时，延长等待后仍未给出可用的 tool_calls。失败已进入运行轨迹。tools 协议的功能覆盖来自本地 HTTP 替身，原生协议的上述两项结果来自实际模型。若要复核兼容端点，在上述环境中切换两项参数后运行同一单一条款脚本。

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
- 12 个自动化测试覆盖评测全集、10 次并发重复导入、跨文档冲突、重启后回放、相反许可条款、候选溢出、输入错误及两种模型协议。模型日期测试放入 101 条过期文本以及有效条款，确认检索在候选上限前排除过期版本，模型端可见出差日期与有效条款摘录。每次验证使用独立临时数据库。
- 4 个独立 Python 进程同时启动升级旧库，检查旧版导入幂等、原 ID 可查和历史原样回放。针对旧库初次切换 WAL 的锁竞争增加有界重试后，单独重复该测试 32 轮均通过。
- 浏览器验收走过 TXT 导入、按日期查询、引用跳转、缺日期提示、重叠冲突及旧结果回放，并检查了窄屏布局。

对照实验复用相同条款、问题、索引和排序。基线总是直接返回排名第一的条款，无候选时才拒答。可答命中要求返回正确状态，且引用原文包含题目预期的事实。

| 固定题集指标 | Top-1 直接回答 | Agent 条件核验 |
| --- | ---: | ---: |
| 可答问题命中数（7 题） | 7 | 7 |
| 依据不足时给出答案的次数（10 题） | 9 | 0 |
| 冲突识别数（1 题） | 0 | 1 |
| 总通过数（18 题） | 8 | 18 |

## HTTP 接口

| 方法 | 路径 | 请求与返回 |
| --- | --- | --- |
| GET | /api/config | 模型模式是否启用 |
| GET / POST | /api/documents | 列表或导入。导入 JSON 包含 title、body 和可选的 valid_from、valid_to。新增返回 201，相同版本返回 200。 |
| GET | /api/documents/<id> | 标题及条款原文，包含条款 ID 与序号 |
| POST | /api/runs | JSON 包含 question 以及可选的 mode（offline 或 model）和 travel_date；返回 201 与完整快照。 |
| GET | /api/runs | 最近 50 次运行摘要 |
| GET | /api/runs/<id> | 该次运行快照 |

正常业务结果为 `answered`、`insufficient`、`conflict`。模型错误返回 HTTP 502 及 `failed` 快照，可按其 ID 回查。数据库暂不可用返回 503。

上述三个日期字段接受公历日期字符串 `YYYY-MM-DD`、null 或省略。非法日期、时间戳及倒置的有效期返回 HTTP 400。新快照在顶层保存 travel_date，每条引用保存 valid_from、valid_to；查询旧运行时返回原始快照。

