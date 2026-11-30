# 衡账 · Recon Desk

财务运营人员用一个页面导入订单与银行流水、发起后台核账、查看差异证据并记录处理意见。Java 17、Spring Boot 3.5、Spring JDBC、H2 / MySQL 8.4，前端使用浏览器原生 JavaScript。

Recon Desk reconciles orders against bank receipts, queues discrepancies for human review, and records each processing step in a durable audit trail.

## 启动与演示

需要 JDK 17 或以上和 Maven 3.9。在项目目录运行：

```sh
mvn package
java -jar target/recon-desk-1.0.0.jar
```

打开 [本地对账工作台](http://127.0.0.1:8311)。默认数据库为当前目录的 `data/recon.mv.db`。启动会自动导入一组虚构流水，可重复启动。

1. 在默认批次中打开 `SO-704`。预期收款 580 元，银行有两笔各 290 元的入账。即使总额相等，仍需要核对拆单原因。
2. 打开「导入批次」，点击「载入示例」后提交，再点击「开始核账」。也可以直接粘贴两份无表头的清单，金额单位为分，两份合计最多 2000 行。
3. 点击「待复核」，打开一单，检查实收凭证，录入意见并确认差异或转交调查。「已处理」可回看意见，底部「任务轨迹」记录每次决策。页面刷新与服务重启后仍能回读。

## 后端设计

- **不可变导入**。每批订单号、银行流水号分别唯一；订单号可关联多笔流水。单边清单也能核账。导入在一个事务内写入，幂等键有唯一约束，重复提交相同载荷返回同一个批次。键相同而载荷不同返回 HTTP 409。行顺序计入载荷摘要。
- **金额与规则**。以整数分保存正向收款。SQL 取两边单号的并集，将银行流水聚合后对比。依次判定无订单、无流水、多笔入账、金额不符、一致。多笔入账优先进入复核，在行内同时展示金额差和每笔流水。退款、多币种和手续费拆分超出本版规则。
- **核账任务**。每个不可变批次对应一个持久任务。工作进程按数据库中的阶段选择确定性工具。比对后根据差异数直接完成或建复核单。每步在一个短事务内锁定任务、重读阶段、写入结果与轨迹并推进阶段。进程退出后可从最近提交的阶段恢复。工具异常回滚本步并另起事务记录失败；同一阶段连续失败三次进入 FAILED。终止后保留现场供诊断。
- **人工审批**。服务端从个人令牌或本机演示模式确定身份。单据行锁串行化竞争操作，单据状态、审批人和审计事件同一事务提交。同一人以相同意见和处理方式重试返回成功。其他身份重放、或以不同内容尝试改写，返回 HTTP 409。
- **存储边界**。默认 H2 文件模式与 `WRITE_DELAY=0` 便于离线展示，支持单 JVM 内多线程访问。MySQL profile 使用 InnoDB、区分大小写的编号、唯一约束及相同的事务路径。两个 profile 均默认开启建表和样例导入。

## 审批身份

直接启动时，页面显示「本机演示员」，这个身份可以处理差异。若需要实名归属，在**服务器**环境变量 `RECON_REVIEWERS_JSON` 中配置“显示名 → 私有令牌”的 JSON 对象，再启动应用。显示名须为 1 至 40 个文字、数字、空格或 `_.-`，两端不能有空格，「本机演示员」为保留名。每人分配独立、高熵的随机令牌，限定 24 至 256 个字母、数字、下划线或连字符。令牌可从密码管理器生成。显示名是历史记录的稳定标识，轮换令牌时保留原名。

在 PowerShell 7 中可以从密码管理器粘贴专用令牌，终端隐藏输入：

```powershell
$env:RECON_REVIEWERS_JSON = @{
    '审核员甲' = Read-Host '甲的个人审批令牌' -MaskInput
    '审核员乙' = Read-Host '乙的个人审批令牌' -MaskInput
} | ConvertTo-Json -Compress
java -jar target/recon-desk-1.0.0.jar
```

在设置了此变量的进程环境中重复启动，以保持令牌验证模式。配置为空对象、格式错误、姓名或令牌重复时，服务会拒绝启动。令牌仅用于个人审批，默认服务地址为本机回环。将服务提供给其他设备时，应通过 HTTPS 传输令牌，并根据数据访问要求配置外层访问控制。

- **访客**可以浏览核账、差异与审计，也可以导入批次和发起自动核账。确认差异、转交调查需在页面点击「启用审批身份」并验证个人令牌。
- **审核员**可以在差异详情中核实当前身份再提交。审批人的名字写入复核单和审计事件。前端将令牌保存在当前页面内存，仅向本站身份与审批接口发送。刷新、关闭页面或「退出身份」后，需要重新验证。
- **历史数据**首次使用新版时，H2 和 MySQL 都会增加以差异单号为主键的审批人表。旧已处理单继续显示原结果、意见和时间；此前未记录的审批人显示为「历史记录，身份未知」。此类审批保持终态。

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
| POST /api/batches | 导入批次，要求 Idempotency-Key 请求头 |
| GET /api/batches/{id} | 读取批次、任务状态、核账明细与轨迹 |
| POST /api/batches/{id}/runs | 幂等发起任务 |
| GET /api/batches/{id}/payments?orderRef=SO-101 | 按该批次与订单号回查银行凭证 |
| POST /api/issues/{id}/decision | 提交 action 与 note；action 取 APPROVE 或 ESCALATE，令牌模式要求 Authorization: Bearer 请求头 |

身份接口返回 `mode`、`reviewer` 和 `canApprove`。令牌模式下，匿名查询返回 `TOKEN`、`null`、`false`。无效令牌或匿名提交审批返回 401。批次明细的 `reviewedBy` 是服务端认定的姓名，`reviewIdentity` 为 `TOKEN`、`DEMO`，历史已办未知时为 `UNKNOWN`。未审批时两个字段均为空。

导入请求示例：

```json
{
  "name": "门店日结",
  "orders": [{"orderRef": "SO-101", "amountCents": 12500}],
  "payments": [{"bankRef": "BN-001", "orderRef": "SO-101", "amountCents": 12300}]
}
```

## 验证

`mvn test` 运行 Spring 上下文、MockMvc 与 H2 集成测试。覆盖五种匹配结果、无差异短路、输入拒绝、并发导入和启动、审批竞争，以及故障注入后的回滚、恢复与重试上限。审批用例覆盖访客和错误令牌、冒用字段、同人重放、跨人冲突、历史记录升级、配置失败。八位审核员同时提交完全相同的意见时，测试核对获准人数、数据库中的姓名和审计条数。

