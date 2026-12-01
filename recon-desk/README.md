# 衡账 · Recon Desk

衡账是日终对账与交班工作台。财务人员核对订单和银行流水，追踪次日到账，或把差异转交给经办人凭证结案。面对多笔订单合并到账，清算岗可独立导入渠道结算单，逐笔核对毛额和手续费，在银行净入账与应付净额相符后署名核销。遇到银行回单晚到，复核员可在原单约定跟进日期，并在换班时署名交给接班人，保留每次转交的理由。

Recon Desk reconciles daily orders and bank receipts, tracks late payments and hands open investigations to the next shift. For a combined payout, finance staff import a separate channel statement, compare each order's gross amount and documented fee against the bank receipt, and sign off on the net settlement. Daily snapshots retain their original amounts and classifications. A reviewer can transfer a missing-receipt follow-up to the next shift while retaining its original due date and signed handover history.

Java 17+ · Spring Boot 3.5 · Spring JDBC · H2 / MySQL 8.4 · JavaScript

## 启动与操作

需要 JDK 17 或以上和 Maven 3.9。在项目目录运行：

```sh
mvn package
java -jar target/recon-desk-1.0.0.jar
```

服务默认监听 `127.0.0.1:8311`，使用工作目录下的 `data/recon.mv.db`。首次启动会导入一组虚构订单与流水，同一组样例只导入一次。[打开对账工作台](http://127.0.0.1:8311)

1. 在默认批次中打开 `SO-704`。预期收款 580 元，银行有两笔各 290 元的入账。即使总额相等，仍需要核对拆单原因。
2. 打开「导入批次」，点击「载入示例」后提交，再点击「开始核账」。也可以直接粘贴两份无表头的清单，金额单位为分，两份合计最多 2000 行。
3. 点击「待复核」，打开一单，检查实收凭证，录入意见并确认差异或转交调查。「已处理」可回看意见，底部「任务轨迹」记录每次决策。页面刷新与服务重启后仍能回读。
4. 交班时点击「交班待跟进」，查看待复核、转交待接单和调查中的单据。已确认、跨日已核销、渠道已核销及调查已结案的单据退出待跟进清单，仍可从「全部」回查和导出。

## 渠道结算单与银行净入账

青禾门店两笔订单分别应收 358 元、142 元，渠道分别扣费 8 元、2 元，银行以一笔 490 元回单入账。日结按订单号比对会列出两笔缺款和一笔无对应订单的流水，清算岗可以用渠道结算单解释三条记录。

1. 在工作台右上打开「渠道结算单」，点击「载入示例批次」，保存合成订单与银行流水并启动日结。使用自有样例时，先从工作台导入具有商户、渠道、业务日的订单批次和银行批次，分别完成核账。两者可来自同一批次。
2. 点击「导入结算单」，选择订单和银行的来源批次，填写渠道单号、银行回单号以及明细，或点击「填入示例单据」。每行按订单号、毛额分、手续费分、费用凭证号录入。服务端从已有订单读取应收，从实际银行流水读取实收。
3. 核对页面中的渠道毛额 500 元、费用 10 元、应付净额 490 元，以及银行实收 490 元。非零费用须填写可供复核的渠道凭证编号，文件原件由财务在渠道系统核验。银行少入 1 分即显示 −0.01 元；即使净额对得上，缺费用凭证或逐笔毛额有误仍须调查。
4. 按下文配置个人令牌，在本页启用审批身份，填写核对依据并确认。回到工作台可从任一方的批次、差异详情、交班 CSV 回查结算单和核销人。待跟进数扣除已经核销的差异，原日结收入、差额和分类均保留。

![两笔订单的费用凭证、490 元银行净入账及实名核销记录](../verification/previews/recon-settlement.png)

一个结算单对应一个订单来源批次、一个银行来源批次和一笔回单，银行业务日须在订单业务日当天或之后。结算单号、订单号与回单号以商户、渠道为范围，区分大小写。单据号与规范化明细构成幂等导入依据，调换行序可重复导入，改写内容返回 409。已导入的缺凭或不符单据保留供查阅，有更正依据时用新的渠道更正单号单独导入。确认时重新检查范围内的重复订单、重复回单、其他入账、现有审批和跨日核销。在同一事务内锁定商户渠道、登记订单和回单的唯一占用、记录实名意见，并给双方涉及的批次写审计。同人原样重试取回原确认。

**实测。** 独立 MySQL 8.4.0 上，6 张预先标注的合成结算单中，1 张满足核销条件，5 张分别因少入 1 分、缺手续费凭证、渠道毛额不符、缺银行回单、缺订单而阻断。8 个请求同时首次导入相同单据，只生成 1 张单。8 位复核员争同一回单，1 位成功，7 位收到 409，胜出者重复提交 8 次均取回原确认。分别只复用订单或只复用回单的两张新单，即使净额相符也无法重复核销。与跨日核销、普通审批竞争时，两组均只产生一次有效处置。服务重启后逐份对照 10 张结算单的完整详情。[合成验收与原始断言](../verification/measure_settlements.py) · [实测结果与 JAR 指纹](../verification/results/settlement_metrics.json)

在项目目录执行 `mvn package`。然后在作品集根目录执行 `python verification/measure_settlements.py --mysql-bin "<MySQL 8.4 bin 目录>"`。浏览器验收使用 `python verification/browser_settlement.py`，需预先安装 Playwright 及 Chromium。

## 回单跟催交班

渠道发出结算单后，银行明细可能尚未列示同号回单。打开「渠道结算单」，选择原单，启用个人审批身份，在「缺回单跟进」填写约定日期和渠道给出的查账事由。系统记录当前经办人及登记时间。同一结算单只有一张跟进记录；重复提交同一内容可取回原记录。

在同一商户、同一渠道任一批次展开「回单跟催交班」，按约定日期找出截至该日仍要跟进的原单。日期包含当天，点击单号回到原批次。日期筛选针对当前未核销记录；它不重建过去的队列。A finance operator can register a missing bank receipt with an owner, a follow-up date and a reason. The next shift can open the original statement from the merchant and channel queue. [合成场景与重跑脚本](../verification/measure_receipt_watches.py) · [实测结果](../verification/results/receipt_watch_metrics.json)

![约定日期内的缺回单交班清单与跟进事由](../verification/previews/recon-receipt-watch.png)

## 换班时把跟催转给接班人

早班已向银行索取回单，约定周三跟进。午班接手续查时，早班在原结算单启用自己的个人审批身份，在「缺回单跟进 → 轮班交接」选择已配置的接班复核员，填写“银行下午回传材料，请核对原订单及手续费”，点击「确认转交跟催」。同一商户与渠道的到期队列随即显示接班人；原登记人、原约定日、向银行索取回单的事由在原单仍可查看。

接班人启用自己的身份后可以再次交接。每次操作记录交出人、接班人、时间、理由和轮次。两次提交争用同一轮时，只有先提交的交接生效；同一经办人原样重试可取回该轮回执。核销后保留完整交接记录。交接调整跟催排班，核对银行回单和确认资金核销仍按原来的财务审批流程执行。

The current owner can hand an open receipt follow-up to another configured reviewer before leaving the shift. The due queue shows the new owner, while finance staff can replay the original appointment and every signed handover, including after settlement.

![原跟催单显示原登记人和约定日期，交接记录显示早班转午班的事由](../verification/previews/recon-watch-handoff.png)

在作品集根目录运行 `python verification/measure_watch_handoffs.py --mysql-bin "<MySQL 8.4 bin 目录>" --output watch-handoff.json`。加 `--previous-jar <20d8224 版 JAR>` 可验证旧跟催单升级；加 `--preview <PNG 路径>` 可运行桌面和 390 像素窄屏交接验收。[合成业务实测](../verification/results/watch_handoff_metrics.json)

## 在原跟催单查找到账批次

接班人只拿到回单号和渠道应付净额时，可打开原结算单的「缺回单跟进」，点击「查找可关联的到账批次」。页面显示匹配批次的名称、业务日、银行实收金额。银行在页面打开后才导入新批次时，重新查找即可读取新记录。启用个人审批身份后点击「选用此批次」，填写补录依据并提交实名关联，最后单独确认三方核销。

查找按原单的商户、渠道和区分大小写的回单号读取已导入流水。同号只出现一次时，服务复用实名关联的完整核查，包括银行业务日、双方日结、订单毛额、费用凭证、净额和已有处置。只要同一范围内有两张同号流水，即使一张实收正好相符、另一张少一分，也会显示重复来源供人工核对。每次查找只读数据，选用只填写表单。提交关联会在事务中重新核对最新凭证。

The receipt lookup searches a merchant and channel for the original bank reference. It shows an eligible bank batch only when the signed attachment checks pass. Repeated references stay under review, including when just one receipt matches the expected amount. An operator explicitly selects a batch, signs the attachment and then confirms settlement separately.

`GET /api/settlements/{id}/receipt-watch/candidates?limit=10` 可在原跟催单读取查找结果。`totalReceipts` 汇总该商户渠道内的全部同号流水；`limit` 控制歧义明细的显示行数，范围 1 至 50。发生截断时 `truncated` 为真，`candidates` 为空。已关联、已核销或尚未登记跟催的结算单直接返回对应状态并省去查找。

独立 MySQL 8.4.0 的合成验收中，8 个并发查找都找到同一笔 490 元净到账，前后对照 19 张表的校验和，变化为 0 张。同范围内出现 3 笔同号流水时，即使上限设为 1 条，仍显示 3 个来源、0 个可选批次。另一场景在查到唯一回单后导入重复流水，沿用原结果实名关联返回 HTTP 409。服务也排除了金额少一分、业务日过早、尚未日结，以及被其他渠道单、跨日核销或普通审批占用的凭证。

![原单的商户渠道、回单号、应付净额与可供人工选用的到账批次](../verification/previews/recon-receipt-candidates.png)

在作品集根目录运行 `python verification/measure_receipt_candidates.py --mysql-bin "<MySQL 8.4 bin 目录>" --output receipt-candidates.json`。加 `--previous-jar <9871db6 版 JAR>` 可验证旧版登记并已导入后续银行流水的跟催单升级；加 `--preview <PNG 路径>` 可运行桌面与 390 像素窄屏浏览器验收。[合成业务脚本](../verification/measure_receipt_candidates.py) · [HTTP 验收结果](../verification/results/receipt_candidate_metrics.json)

## 次日回单如何回填原结算单

银行补发的是原回单的次日明细时，在对账工作台导入新的银行批次并完成核账，保留渠道结算单号、原订单和费用明细。在「渠道结算单」打开已登记的缺回单跟进，选择实际到账的批次、填写银行文件依据，点击「核对并关联晚到回单」。关联要通过同商户、同渠道、原回单号、订单与手续费、足额入账和其他既有核对条件。清算岗可查看最初查找和实际到账的两个批次，及本次关联人的署名。

关联成功后原单可供审批，会继续出现在到期跟进清单。复核员点击「确认三方核销」时服务端再次查重。完成确认后，原批次和实际银行批次的日结明细均可见这次核销；跟催清单移除已结项目。银行少入一分、实际流水重复、渠道或日期不符时仍需核实。Late receipts can be matched to the original statement and checked against the documented net payout before a separate reviewer action confirms settlement. [晚到回单结果](../verification/results/late_receipt_metrics.json)

实名关联会在当前商户与渠道内预留银行回单和结算单列出的订单。两个经办人同时把同一回单关联到不同结算单时，先成功的原单保留关联，另一单收到冲突并保留待查状态。预留期间，普通差异审批、跨日核销和其他渠道结算单不能再占用同一笔订单或回单。最终确认仍由经办人单独提交；历史关联可按原内容重试。

![同一张结算单上的最初查账批次、次日回单和实名核销依据](../verification/previews/recon-late-receipt.png)

在仓库根目录运行两项 HTTP 验收。两者均使用独立 MySQL 8.4 实例。`--preview <PNG 路径>` 可附加 Chromium 桌面及 390 像素窄屏验收。可在第二条命令加 `--previous-jar <第一轮 JAR 路径>`，以第一轮的真实数据库开始验收。

```sh
python verification/measure_receipt_watches.py --mysql-bin "<MySQL 8.4 bin 目录>" --output receipt-watch.json
python verification/measure_late_receipts.py --mysql-bin "<MySQL 8.4 bin 目录>" --output late-receipt.json
```

如需复现升级，从仓库根目录检出第一轮源码并构建当时的版本，然后将生成的 JAR 交给第二轮验收脚本。

```sh
git worktree add --detach ../portfolio-wave1 7ae58b68e2967e1efdeaa230d55a2c16b02722ac
mvn -f ../portfolio-wave1/recon-desk/pom.xml package
python verification/measure_late_receipts.py --mysql-bin "<MySQL 8.4 bin 目录>" --previous-jar ../portfolio-wave1/recon-desk/target/recon-desk-1.0.0.jar --output late-receipt.json
```

## 受理调查与结案

夜班复核员发现同一笔 580 元应收分两次入账，每笔 290 元。夜班先记录转交理由；次日渠道提供清单，日班经办人核对清单后结案。要跟做这个流程，先按下文配置两个个人令牌。

1. 初审人在差异详情填写理由，点击「转交调查」。退出身份，以日班人员的令牌进入同一批次。
2. 点击该行的「调查记录」和「受理调查」。接单人由服务端解析令牌确定，交班待跟进数此时保持不变。
3. 经办人填写结案凭证号及结案意见，点击「提交结案」。凭证号引用业务系统中的渠道回函或清算记录，支持 1 至 96 个文字、数字及 `._:/-` 字符，须以文字或数字开头。意见支持 1 至 500 字。结案后可同时回读初审署名、转交理由、经办人、受理时间、结案凭证、意见和时间。
4. 点击「导出交接单」，核对原审批和后续调查。详情接口的 `entries` 始终保存原日结分类、初始审批与意见，`investigations` 返回调查事实，`followupCount` 表示该批当前需交班跟进的差异数。

![拆分入账的转交依据及日班经办人结案记录](../verification/previews/recon-investigation.png)

H2 和 MySQL 均以差异行锁串行化受理和结案。调查表以差异单号为主键，状态写入与各自的审计事件同事务提交。已有转交单自动呈现为「待接单」，受理时才新增经办记录。相同经办人重复受理返回当前状态；重复提交同一凭证和意见返回原结案结果。其他人抢单返回 409，其他人提交结案返回 403，改写已结案件返回 409。

## 跨日到账核销

11 月 30 日，应收订单 `SO-N401` 为 580 元，当日无对应流水。12 月 1 日，银行凭证 `BK-1201-A` 到账 580 元。保留两个业务日的金额和原始差异分类，另外建立一条可从双方回查的核销记录。

1. 打开「导入批次」，选择「跨日 · 原订单」并点击「载入示例」，提交并开始核账。再按同样步骤导入「跨日 · 次日到账」。两份样例的商户均为 `CJ-STORE`，渠道均为 `BANK-CNY`。原样重复载入返回同一批次。
2. 在任一批次打开「跨日到账核销」中的「查看凭证」。核对双方业务日、订单号、银行流水号及金额。启用个人审批身份，填写核销依据后确认。访客和共享席位可以查看候选，个人身份的服务端配置见下文。
3. 切回订单批次。11 月 30 日的日结应收和实收仍为原金额。该笔差异的处理进度显示「跨日已核销」，从「交班待跟进」移出。CSV 中的原应收、实收和差额保持日结口径，处理意见列列出到账日、银行凭证及核销依据。

![跨日到账的待核销凭证和已核销记录](../verification/previews/recon-cross-day.png)

**候选口径。** 两个批次已完成核账、处于同一商户及渠道，且付款业务日严格晚于订单业务日。订单侧应为待复核的缺少流水，到账侧应为待复核的无对应订单。系统检查该范围内全部已导入的原始清单，包括尚未执行核账的批次。仅当同单号恰有一笔订单、一笔等额流水、银行流水号也只出现一次时才出候选。同日、提前到账、拆分、重复凭证、累计同号及已处置差异需要人工判断。金额单位为整数分。不同商户或渠道分别判断，跨年也按业务日比较。

**确认与重试。** 确认时先锁定商户与渠道，再按固定顺序锁定双方差异单，重新检查候选。导入同一范围的新批次与核销确认使用同一把范围锁。数据库唯一约束限制同一范围的一笔订单或银行凭证只被消费一次。关系、确认人、UTC 时间、意见与双方各一条审计事件在同一事务提交。同一人重放相同双方单号与意见可取回同一记录。改动意见、其他人重放、双方中任何一方已审批或关联发生变化均返回 409。

**独立实测。** 在 MySQL 8.4.0 / InnoDB 上，两侧批次均找到全部 20 对跨月次日到账，46 组反例全部排除，另有 5 条其他商户的同号凭证未被采用。8 位审核人同时核销同一凭证，仅 1 人成功。最终 20 条核销关系对应 40 条双方审计，154 条原日结明细逐行对照保持一致。重启后 20 条关系均可回查。复测命令为 `python verification/measure_cross_day.py --mysql-bin "<MySQL 8.4 bin 目录>"`，在作品集根目录运行。[验收脚本](../verification/measure_cross_day.py) · [完整计数和样本指纹](../verification/results/cross_day_metrics.json)

## 差异交接单

导出在一个可重复读事务中读取该批次的已提交状态。每张差异占一行，包含订单号、差异类型、应收分、实收分、净差额分、流水笔数、处理进度、复核身份、复核人、UTC 审批时间及意见。净差额按实收减应收计算。两笔入账合计等于应收时，金额差为零，仍有一张多笔入账复核单。

表格筛选只改变屏幕显示。CSV 始终纳入本批次的全部差异，便于接班人也能查阅已处理依据。已核账且全匹配的批次会导出表头，未完成核账时接口返回 409。UTF-8 CSV 带 BOM，保留字段内的逗号、引号和换行。可能触发表格公式的文本会加前置单引号，金额列保持有符号整数。

## 后端设计

- **不可变导入**。每批订单号、银行流水号分别唯一；订单号可关联多笔流水。单边清单也能核账。导入在一个事务内写入，幂等键有唯一约束，重复提交相同载荷返回同一个批次。键相同而载荷不同返回 HTTP 409。行顺序计入载荷摘要。
- **金额与规则**。以整数分保存人民币正向收款。普通日结取订单号并集，将银行流水聚合后依次判定无订单、无流水、多笔入账、金额不符、一致。多笔入账优先进入复核。渠道结算单按各订单明确列示的费用和凭证核对银行净额。退款和多币种换汇另需独立的业务规则。
- **核账任务**。每个不可变批次对应一个持久任务。工作进程按数据库中的阶段选择确定性工具。比对后根据差异数直接完成或建复核单。每步在一个短事务内锁定任务、重读阶段、写入结果与轨迹并推进阶段。进程退出后可从最近提交的阶段恢复。工具异常回滚本步并另起事务记录失败；同一阶段连续失败三次进入 FAILED。终止后保留现场供诊断。
- **人工审批**。服务端根据个人令牌或共享复核席位确定身份。单据行锁串行化竞争操作，单据状态、审批人和审计事件同一事务提交。同一身份以相同意见和处理方式重试返回成功。其他身份重放、或以不同内容尝试改写，返回 HTTP 409。
- **存储边界**。默认 H2 文件模式由单个 JVM 管理，可供进程内多个线程访问，`WRITE_DELAY=0` 让提交同步写盘。MySQL profile 使用 InnoDB、区分大小写的编号、唯一约束及相同的事务路径。两个 profile 均默认开启建表和样例导入。

## 审批身份

默认使用「共享复核席」。能访问服务的使用者均可进行单批次初审，记录归属到席位。调查受理、结案、跨日核销和渠道结算单确认要求个人身份。请在服务端环境变量 `RECON_REVIEWERS_JSON` 中配置“显示名 → 私有令牌”的 JSON 对象，再启动应用。显示名支持 1 至 40 个文字、数字、空格或 `_.-`，两端不能有空格。每人分配独立、高熵的随机令牌，限定 24 至 256 个字母、数字、下划线或连字符。令牌可从密码管理器生成。显示名是历史记录的稳定标识，轮换令牌时保留原名。

在 PowerShell 7 中可以从密码管理器粘贴专用令牌，终端隐藏输入：

```powershell
$env:RECON_REVIEWERS_JSON = @{
    '审核员甲' = Read-Host '甲的个人审批令牌' -MaskInput
    '审核员乙' = Read-Host '乙的个人审批令牌' -MaskInput
} | ConvertTo-Json -Compress
java -jar target/recon-desk-1.0.0.jar
```

在设置了此变量的进程环境中启动，以保持令牌验证模式。配置为空对象、格式错误、使用保留的历史席位名称或重复令牌时，服务会拒绝启动。令牌仅用于个人审批。向其他设备提供服务时，应通过 HTTPS 传输令牌，并根据数据访问要求配置外层访问控制。

- **访客**可以浏览核账、差异与审计，也可以导入批次和发起自动核账。确认差异、转交调查需在页面点击「启用审批身份」并验证个人令牌。
- **审核员**可以在差异详情中核实当前身份再提交。审批人的名字写入复核单和审计事件。前端将令牌保存在当前页面内存，仅向本站身份与审批接口发送。刷新、关闭页面或「退出身份」后，需要重新验证。
- **历史数据**。H2 和 MySQL 均支持增量创建审批人表。旧版已记录的共享身份现在显示为「共享复核席」，同一席位仍可重试原处置，原始审计记录保留。更早版本未记录审批人的已办单标注为「历史记录，身份未知」，交接单保留已有意见和审批时间。

## 切换至 MySQL 8.4

准备一个空数据库和有建表、读写权限的账户。用环境变量注入专用账户凭据。启动时提供 `SPRING_PROFILES_ACTIVE=mysql`、`SPRING_DATASOURCE_URL`、`SPRING_DATASOURCE_USERNAME` 和 `SPRING_DATASOURCE_PASSWORD`。JDBC URL 示例：

```text
jdbc:mysql://127.0.0.1:3306/recon_desk?connectionTimeZone=UTC&forceConnectionTimeZoneToSession=true
```

仍使用同一个可执行 JAR。加入 `--recon.sample=false` 可启动一个空工作台；`--recon.worker=false` 可独立验证任务在重启后的恢复。

## 接口约定

| 方法和路径 | 作用 |
| --- | --- |
| GET /api/reviewer | 查询当前身份模式、显示名、审批权限；可使用 Authorization Bearer 请求头验证个人令牌 |
| GET /api/batches | 按创建时间列出批次 |
| POST /api/batches | 导入批次，要求 Idempotency-Key 请求头。可选的 merchant、channel、businessDate 三项一起提供 |
| GET /api/batches/{id} | 读取批次、任务状态、核账明细与轨迹 |
| GET /api/batches/{id}/handoff.csv | 按现状导出标准 13 列。页面使用 `?view=investigation` 下载 18 列详细版，追加调查经办人、受理时间、结案凭证号、结案时间、结案意见。两种格式均保留原始复核人和原始转交意见 |
| GET /api/batches/{id}/cross-day | 返回本批次涉及的候选 candidates 和已核销 confirmed 记录，双方均可查 |
| POST /api/settlements | 独立导入 `batchId`、`bankBatchId`、`statementRef`、`bankRef` 和 `lines`。每行含 `orderRef`、`grossCents`、`feeCents`、`feeRef` |
| GET /api/batches/{id}/settlements | 列出该批作为订单或银行来源的渠道结算单 |
| GET /api/settlements/{id} | 查看逐行原始应收、渠道金额、扣费凭证、银行实收与差额。`status` 为 READY、BLOCKED 或 CONFIRMED，`problems` 列出阻断原因 |
| POST /api/settlements/{id}/confirm | 以个人 Bearer 提交 `{"note":"核对依据"}`。响应含核销人、UTC 时间和意见；证据已被占用或冲突返回 409 |
| POST /api/cross-day/confirm | 使用个人 Bearer 令牌和 orderIssueId、paymentIssueId、note 确认候选，成功或同人同内容重放返回同一条记录（HTTP 200） |
| POST /api/batches/{id}/runs | 幂等发起任务 |
| GET /api/batches/{id}/payments?orderRef=SO-101 | 按该批次与订单号回查银行凭证 |
| POST /api/issues/{id}/decision | 提交 action 与 note；action 取 APPROVE 或 ESCALATE，令牌模式要求 Authorization: Bearer 请求头 |
| GET /api/issues/{id}/investigation | 读取已转交差异的 WAITING、CLAIMED 或 CLOSED 状态及经办详情，其他差异返回 409 |
| POST /api/issues/{id}/investigation/claim | 以个人 Bearer 令牌受理，正文为 `{}` |
| POST /api/issues/{id}/investigation/close | 经办人提交 `evidenceRef` 和 `note`。首次及同内容重放均返回 200 |

身份接口返回 `mode`、`reviewer` 和 `canApprove`。令牌模式下，匿名查询返回 `TOKEN`、`null`、`false`。无效令牌或匿名提交审批返回 401。批次明细的 `reviewedBy` 是服务端认定的姓名或席位，`reviewIdentity` 为 `TOKEN`、`DEMO`，历史已办未知时为 `UNKNOWN`。`decidedAt` 是 UTC 审批时间。未审批时三个字段均为空。

`merchant`、`channel` 为区分大小写的 1 至 40 字符编号，支持文字、数字和 `._-`。`businessDate` 是 `YYYY-MM-DD` 格式的结算业务日。既有批次及沿用旧格式导入的批次，其范围信息为空，继续原日结及审批流程。相同的旧版请求可用原幂等键重放。范围或业务日变化视为新的导入内容。

导入请求示例：

```json
{
  "name": "门店日结",
  "merchant": "CJ-STORE",
  "channel": "BANK-CNY",
  "businessDate": "2026-11-30",
  "orders": [{"orderRef": "SO-101", "amountCents": 12500}],
  "payments": [{"bankRef": "BN-001", "orderRef": "SO-101", "amountCents": 12300}]
}
```

## 对账业务基准

基准脚本通过 HTTP 向应用提交 10 个虚构结算批次。每批含 975 笔订单、1,000 笔银行流水，按两边单号并集形成 1,000 组。组别由输入的业务情形事先给定，脚本逐组核对分类、应收分、实收分、流水笔数和复核单状态。每批在固定种子下打散行顺序。

| 每批判定依据 | 已知组数 | 预期处置 |
| --- | ---: | --- |
| 一单一收，金额完全相等 | 900 | 直接匹配 |
| 单笔少收或多收 37 分 | 25 | 金额差异 |
| 有订单，未收到银行流水 | 25 | 缺少流水 |
| 有流水，无对应订单 | 25 | 无对应订单 |
| 同一订单有两笔流水，相加等于应收 | 25 | 多笔入账，需核对拆分原因 |

**两个比较对象。** 全量人工复核按每组创建一项待办计数。金额对照则对同一批数据按单号汇总，只在应收分与实收分不相等时提示异常。拆分入账是否应进复核遵循该工作台的业务规则。输入中的异常占比是预设的，所得复核量降幅只描述这批样本；未测人工耗时或生产流量。

**复测。** 在作品集根目录运行，使用 JDK 17+、Maven 3.9、Python 3.9+ 和完整的 MySQL 8.4 服务端发行版（含 mysqld、mysqladmin、mysql）。脚本在随机回环端口创建临时 InnoDB 实例和临时审核员凭据，结束时关闭并清理数据库。

```powershell
Push-Location recon-desk
mvn package
Pop-Location
python verification/bench_recon.py --mysql-bin "<MySQL 8.4 bin 目录>"
```

**实测结果。** 在 Windows x64、Java 21.0.1、Spring Boot 3.5.11 和独立 MySQL 8.4.0 / InnoDB 上，从当前源码构建 JAR 后经 HTTP 导入 9,750 笔订单与 10,000 笔流水。两边共有 10,000 个不同业务单号，逐组分类、应收、实收及流水笔数全部符合真值。

| 同一批输入的比较 | 实测 |
| --- | --- |
| 全组人工复核与系统分流 | 逐组审阅需检查 10,000 组；系统生成 1,000 张待复核单，剩余 9,000 组直接匹配；按组计数，待办量减少 90%。 |
| 仅比较净额与完整规则 | 对原始两份账本独立求和后，净额法发现 750/1,000 组需复核样本，漏掉全部 250 组等额拆分。完整规则命中 1,000/1,000 组，9,000 组正常样本均未误报。 |
| 并发写入与重试 | 首批的 8 路同键导入和 8 路启动分别只落 1 个批次、1 个任务。随后 8 个独立身份提交相同审批，1 人成功、7 人收到 409；胜出者再同时重放 8 次均返回 204。SQL 回读仍只有 1 条审批归属与 1 条人工审计。 |

**简历表述示例。** 实现 Spring Boot / MySQL 对账与审批工作台，在 1 万组合成账目上，将待复核量从逐组检查的 1 万组收敛至 1,000 组，识别净额对比漏掉的 250 组等额拆分；8 路并发争抢审批仅一笔生效，重复提交保留单条审计。

[基准脚本](../verification/bench_recon.py) · [实测计数](../verification/results/recon_metrics.json)

## MySQL 备份与恢复演练

这项演练回答一个交班问题：如果昨晚的数据库只能从备份恢复，哪些调查已结案，哪些仍需跟进？脚本先启动独立的 MySQL 8.4 实例，在两个合成批次中录入一张已结案调查、一张已受理待结案调查，以及一笔跨日到账。它在源应用运行期间用 `mysqldump --single-transaction --quick` 读取 InnoDB 一致性快照。随后再通过源应用结案并新增一个批次，作为快照边界的对照。

源服务和源数据库停止、临时数据目录清理后，脚本用新的数据目录和凭据初始化第二个 MySQL 实例，核对两个服务端 UUID 不同且目标库为空。通过 `mysql` 恢复后，新的应用进程会关闭自动建表和样例导入。它通过 HTTP 对照两批明细、完整审计、调查署名与结案意见、跨日核销关系，以及两份详细交接 CSV 的完整字节。

**实测结果。** 在独立 MySQL 8.4.0 实例恢复了 19 张表和 22 个外键。恢复库保存了 3 批日结、跨日核销、调查记录，以及两笔订单合并到账 490 元的渠道结算单。三份交接表与备份前逐字节一致。另一张单的 99 元回单在备份时已关联，恢复后接班人可继续确认。重放批次导入、启动核账、转交、受理、结案、跨日核销、结算单导入、结算确认、缺回单登记、轮班转交和晚到回单关联共 11 个请求，业务记录和审计条数均保持一致。随后由原经办人结清待办，新增 1 条审计。[验收脚本](../verification/recover_recon.py) · [完整实测计数](../verification/results/recon_recovery.json)

在作品集根目录运行，需要已构建的 JAR、Python 3.9+、JDK 17+ 和含 `mysqld`、`mysqladmin`、`mysqldump`、`mysql` 的 MySQL 8.4 发行版。

```powershell
Push-Location recon-desk
mvn package
Pop-Location
python verification/recover_recon.py --mysql-bin "<MySQL 8.4 bin 目录>"
```

默认向终端输出 JSON。要保存此次复测结果，可追加 `--output verification/results/recon_recovery_rerun.json`，文件名须为新名称。转储和专用客户端凭据文件位于受控临时目录，脚本直接以二进制流连接客户端，结束时清理。演练范围是单个应用库的逻辑快照。目标数据库账户和应用身份配置由演练重新提供；线上备份保留、异地复制、binlog 增量追赶和恢复时限需要单独演练。

## 验证

`mvn test` 运行 Spring 上下文、MockMvc 与 H2 集成测试。覆盖五种匹配结果、无差异短路、输入拒绝、并发导入和启动、审批竞争，以及故障注入后的回滚、恢复与重试上限。审批和交接用例覆盖匿名访问与鉴权、旧席位重放、未知历史归属、未完成和空差异导出、金额符号、表格公式、引号、换行和审批时间。八位审核员同时提交相同意见时，测试核对获准人数、数据库中的姓名和审计条数。

单独运行 `mvn -Dtest=InvestigationTest test` 可验证调查状态、身份权限、保留初审、CSV 和并发重放。该套件已在 H2 和独立 MySQL 8.4.0 上执行。8 个不同经办人竞争同一调查，只有 1 人成功。胜出者并发重试结案 8 次，数据库仅保留一条受理审计与一条结案审计。要切换到 MySQL，使用上文的 profile 及凭据配置，并将 `INVESTIGATION_TEST_JDBC` 设置为专用测试库的 JDBC URL。

作品集根目录的 `python verification/browser_recon.py` 使用 Chromium 实际完成两人交接、凭证结案、18 列 CSV 及跨日核销，并重启服务回查经办人和凭证。运行前请完成 `mvn package` 并安装 Playwright 及其 Chromium。

