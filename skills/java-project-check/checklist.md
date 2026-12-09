# 检查清单

脚本规则 id 与 `scripts/scan_java_standard.py` 一致。严重度：红线 = 主代码确认后结论为不通过；黄色 = 需评审或抽样，不单独否决。测试代码命中单列，不与主代码混计。

确认前先读样本。脚本命中不是最终结论。

## 可降级

| 规则 | 降为通过的条件 |
|------|----------------|
| sql-dollar | 仅动态表名或 ORDER BY / GROUP BY 列名，且调用链有白名单校验 |
| tx-external-same-file | 读方法体后，RPC / ES / Redis / HTTP 不在 `@Transactional` 方法内 |
| redis-getlock | 不是 Redis `getLock(key, second)`，也不是用非原子 setnx + expire 加锁 |
| secret-literal | 值是占位符、示例或测试夹具，且不会进入生产配置 |
| select-star | 位于已排除的生成代码；业务 Mapper 中的 `SELECT *` 不降级 |
| autowired | 不降级。全量检查时聚合计数，不逐条展开 |

## 一、命名

| 项 | 怎么判 | 脚本 |
|----|--------|------|
| 类 UpperCamelCase，方法/变量 lowerCamelCase，常量 UPPER_SNAKE，包全小写 | 抽样新增类 | 人工 |
| 枚举不加 `Enum` 后缀 | 存量聚合 | enum-suffix 黄 |
| 布尔字段禁止 `is` 前缀 | 字段，不是 `isXxx()` 方法 | boolean-is-field |
| 抽象类用 `Base` 前缀，禁止 `Abstract` 开头 | | abstract-prefix |
| 禁止拼音；缩写仅限 url、ip、rpc 这类通用词 | 抽样 | 人工 |
| Controller / Handler / Business / Service / Mapper 后缀与职责一致 | 抽样 | 人工 |

## 二、分层与事务

| 项 | 怎么判 | 脚本 |
|----|--------|------|
| Controller 只做校验和转发，不写业务，不调 Mapper | 读 2 个 Controller | controller-mapper |
| Controller 禁止 `@DubboReference` | | dubbo-in-controller |
| 字段注入用 `@Resource`，不用 `@Autowired` | 全量只报计数 | autowired |
| `@DubboReference` 必须写 timeout 和 retries | | dubbo-no-timeout、dubbo-no-retries |
| 禁止 `@DubboReference(url = "dubbo://...")` | | dubbo-url |
| `@Transactional` 必须 `rollbackFor = Exception.class` 且 `timeout` | 查询方法 `readOnly = true` 仍要 timeout | tx-no-rollback、tx-no-timeout |
| 事务内禁止 RPC、ES、Redis、HTTP、文件 IO | 以方法体为准，不以同文件为准 | tx-external-same-file 只是线索 |
| 事务默认 REQUIRED；嵌套隔离用 REQUIRES_NEW | 抽样 | 人工 |

## 三、SQL

| 项 | 怎么判 | 脚本 |
|----|--------|------|
| 用户输入禁止 `${}` | Mapper XML 与 `@Select` 等注解 | sql-dollar |
| 禁止 `SELECT *` | | select-star |
| 禁止任意 SQL 接口：`jdbcTemplate.execute(变量)`、`executeSql`、入参即 SQL | 字符串字面量 SQL 不报 | jdbc-arbitrary |
| 禁止循环里逐条 `insert` | 抽样改动或热点 Mapper | 人工 |
| GROUP BY / HAVING / CASE WHEN / ON DUPLICATE KEY / INSERT…SELECT / 存储过程 | 没有 `[需评审-DB计算]` 证据则记黄色缺口 | db-calc |
| WHERE、JOIN 列要有索引；禁止索引列上套函数 | 有 DDL 或慢 SQL 时看 | 人工 |
| 分页必须有 LIMIT；深度分页用 `id > lastId`；单次结果 ≤ 1000，导出 ≤ 10000 | 抽样查询接口 | 人工 |
| DDL 在 `release/sql/{YYYYMMDD}/`，文件名 `{日期}_{模块}_{描述}.sql`，MR 含回滚 SQL | 本次有 SQL 变更时 | 人工 |

## 四、日志与密钥

| 项 | 怎么判 | 脚本 |
|----|--------|------|
| `@Slf4j`，禁止 `LoggerFactory.getLogger` | | logger-factory |
| 占位符 `{}`，禁止拼接 | | log-concat |
| 禁止 `log` + `JSON.toJSONString` / `toJSON` 打整个对象 | `log.debug` 且已脱敏可降为备注 | log-json-object |
| 禁止打印密码、完整 Token、密钥、明文手机号/身份证/银行卡 | 应使用 `StringEncryptor` / `ApiParamMaskUtil` | log-sensitive |
| 异常日志最后一个参数传异常对象 | 抽样 `log.error` 只有 `getMessage()` | 人工 |
| 关键词前缀 `MODULE_ACTION_RESULT` | 抽样 | 人工 |
| 禁止 `printStackTrace` | | print-stack |
| 密钥禁止进 Git、Nacos、日志。生产密钥走 AWS Secrets Manager | 配置里的字面量 | secret-literal |
| `release/nacos/` 中出现 password、secret、api-key 字面量 | 打开变更文件，值打码 | 人工 |

## 五、异常与接口

| 项 | 怎么判 | 脚本 |
|----|--------|------|
| 禁止空 catch；禁止只打 message 不传堆栈 | 抽样 | 人工 |
| 业务异常用 `GlobalException` + `ResultCode`，禁止裸 `RuntimeException` 当业务错误 | 抽样 | 人工 |
| 链式调用要有空判断 | 抽样 | 人工 |
| 对外返回 `Result`，生产环境不回传堆栈 | 抽样 | 人工 |
| 外部入参：非空、长度、金额范围、枚举值 | 抽样新接口 | 人工 |
| 对外接口有鉴权；登录/验证码/下单有限流；资金接口幂等；三方 HMAC-SHA256；敏感接口时间戳 5 分钟 | 抽样 | 人工 |

## 六、并发

| 项 | 怎么判 | 脚本 |
|----|--------|------|
| 禁止 `SimpleDateFormat`；用 `java.time` | | simple-date-format |
| 多线程禁止 `HashMap` / `ArrayList` / `SimpleDateFormat` 共享 | 抽样 | 人工 |
| `@Async` 必须 catch，重要任务失败要落库或重试，不能只打日志 | 抽样 | 人工 |
| 资金锁：`setNx(key, token, ttl)` + finally 比对 token 再删 | 见 Redis | 人工 |

## 七、Redis

| 项 | 怎么判 | 脚本 |
|----|--------|------|
| Key：`{MODULE}:{BUSINESS}:{ID}`，全大写，≤ 200，禁止不同业务共用前缀 | 抽样新 Key | 人工 |
| 无 TTL：`expireTime <= 0` 或 `persist`。两参 `redisService.set(key, value)` 走封装时默认 3600 秒，不单独判红 | | redis-no-ttl |
| 安全类 Key TTL > 14400 | | redis-ttl-long 黄 |
| 禁止 KEYS、scan、scanKey、scanDeleteByPattern、deleteByPattern、FLUSHALL/FLUSHDB | 封装定义和调用都算 | redis-keys、redis-scan、redis-flush |
| 禁止 HGETALL、SMEMBERS 作为大集合读取 | | redis-big-op |
| 禁止 Redis Pub/Sub 与 LPUSH/RPOP 当消息队列 | 项目若用 RabbitMQ/Kafka 发送业务消息，不因此判红 | redis-mq |
| 禁止 `getLock(key, second)` | 改 `setNx` | redis-getlock |
| 缓存失败降级，不阻断主流程；先更新 DB 再删缓存 | 抽样 | 人工 |
| 锁内禁止 RPC 和慢 SQL | 读锁方法体 | 人工 |

## 八、Elasticsearch

| 项 | 怎么判 | 脚本 |
|----|--------|------|
| 走 `ElasticsearchBaseDao` / 已注入客户端，禁止新造 `RestHighLevelClient` | 抽样 | 人工 |
| 必须 `fetchSource`；报表查询必须有时间范围；`size` 有上限 | 抽样 | 人工 |
| 禁止 `wildcardQuery` 带 `*` | | wildcard-query |
| 禁止 `from` ≥ 10000 | | es-deep-page |
| `matchAllQuery` | 需说明范围 | es-match-all 黄 |
| 禁止索引名 `report-*` | `report-withdraw-*` 这种带业务名的通配不报 | es-all-index |
| 事务内禁止 ES；异常 `try-catch` 后降级，禁止 `printStackTrace` | 同事务线索 | tx-external-same-file |
| 禁止把前端传入的任意 DSL 交给 `searchEs` | 抽样 | 人工 |

没有 ES 依赖时，本节标 N/A。

## 九、Dubbo

| 项 | 怎么判 | 脚本 |
|----|--------|------|
| 接口和 DTO 来自 RPC API JAR，消费方不自定义接口、不改字段 | 抽样 import | 人工 |
| DTO 实现 `Serializable`；只增字段且有默认值 | 改了 RPC DTO 时 | 人工 |
| 查询 timeout 3000 retries 1；写、资金、通知 retries 0 | 脚本只检查“写了没有”，语义要人工看 | dubbo-no-timeout、dubbo-no-retries |
| 调用后检查 `RPCResponseUtils.isSuccess`，禁止直接 `getData()` | 抽样 | 人工 |

没有 Dubbo 时，本节标 N/A。

## 十、资金

| 项 | 怎么判 | 脚本 |
|----|--------|------|
| 金额用 `BigDecimal`，禁止 float/double | | money-primitive |
| 用 `compareTo`，禁止 `equals(BigDecimal.ZERO)` | | money-equals |
| `new BigDecimal` 用字符串，禁止把 double 塞进去 | | money-new-double 黄 |
| 余额条件更新：`balance = balance - amount AND balance >= amount` | 读资金 SQL | 人工 |
| 唯一 orderId 幂等；事务内无 RPC；操作前后余额有审计日志 | 抽样 | 人工 |
| 金额列 `DECIMAL(18,2)` | 有 DDL 时 | 人工 |

没有资金模块时写明“未覆盖”，不要写成已通过。

## 十一、Git、发布、评审

只在 diff / MR / 用户点名时检查。

| 项 | 怎么判 |
|----|--------|
| 分支 `feature/*`、`hotfix/*`、`release/*`；禁止直推 main | `git status` / 用户说明 |
| Commit：`[BTY-xxxx] feat\|fix\|refactor\|perf\|docs: 描述` | `git log` |
| MR 含变更说明、影响范围、回滚方案，以及第十二节安全检查项 | 有 MR 文本时 |
| 禁止 force push 到 main/release；一个 MR 不做多件无关的事 | |
| 发布：CI、审批、回滚、`release/sql`、`release/nacos`（无密钥）、Secrets Manager、接口文档 | 用户说发版时 |
| 代码评审按第十四节：安全必查、性能、质量 | 把上面红线映射进结论，不另起一套 |

## 人工项（每次都做，控制在抽样）

全量：每类红线读 3 条主代码样本；`tx-external-same-file` 读最多 5 个文件的方法体；有资金模块时读 1 条余额更新 SQL；有 `${}` 时追一次白名单。

diff：每条红线样本都读。黄色的 db-calc 看 MR 有没有评审标记。
