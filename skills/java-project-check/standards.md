# Java 开发规范

适用于 digital-bet-service（JDK 8 · Spring Boot 2.2.2 · Dubbo 2.7.7 · MyBatis · Redis · Elasticsearch · Kafka · Nacos · AWS Secrets Manager）。基于阿里巴巴 Java 开发手册，结合项目实际编码风格。覆盖命名、分层、SQL、日志安全、密钥管理、事务、Redis、Elasticsearch、Dubbo、资金安全、Git/MR、发布回滚、Code Review。

本文件是落地检查的基线。示例里的「禁止」是红线，「正确」是合规写法。

## 一、命名规范

### 1.1 通用规则

| 元素 | 规则 | 正确 | 禁止 |
|------|------|------|------|
| 类名 | UpperCamelCase | LoginHandlerImplV2 | loginHandlerImplV2 |
| 方法名/变量名 | lowerCamelCase | getUserSynchReport | GetUserSynchReport |
| 常量名 | 全大写 + 下划线 | MAX_RETRY_COUNT | maxRetryCount |
| 包名 | 全小写 | com.seektop.user.handler.impl | com.seektop.User.Handler |
| 枚举类 | 不加 Enum 后缀 | ResultCode、SmsVerifyCodeModule | ResultCodeEnum |

### 1.2 分层命名

| 层 | 命名 | 职责 |
|----|------|------|
| Controller | XxxController | 只做参数校验和转发，不含业务逻辑 |
| Handler | XxxHandler / XxxHandlerImpl | 业务编排 |
| Business | XxxBusiness | 单领域业务逻辑 |
| Service | XxxService / XxxServiceImpl | 基础服务 / Dubbo 服务暴露 |
| Mapper | XxxMapper | MyBatis 数据访问 |

### 1.3 命名禁则

- 禁止拼音（yonghu → user）
- 禁止非通用缩写（允许 url、ip、rpc）
- 禁止布尔字段以 is 开头：`boolean deleted`，禁止 `boolean isDeleted`（避免序列化问题）
- 禁止包名大写
- 禁止抽象类以 Abstract 开头；统一用 Base 前缀

## 二、代码结构规范

### 2.1 分层职责

调用链：Controller → Handler → Business（可选）→ Service(Impl) → Mapper / Redis / Dubbo。

| 层 | 做 | 禁止 |
|----|----|------|
| Controller | 参数校验、调用 Handler、返回 Result | 业务逻辑、直接调 Mapper |
| Handler | 业务编排、多 Service 组合 | 直接写 SQL、解析 HTTP 参数 |
| Business | 单领域业务 | 跨领域调用 |
| Service | 基础 CRUD、单表操作 | 跨表 Join 逻辑 |
| Mapper | 数据库访问 | 业务判断 |

### 2.2 类组织顺序

1. 静态常量
2. 依赖注入：先 `@DubboReference`，后 `@Resource`
3. 公共方法
4. 私有方法

### 2.3 依赖注入

```java
@DubboReference(timeout = 5000, retries = 1)
private FundUserAccountService fundUserAccountService;

@Resource
private RedisService redisService;
```

- Dubbo 必须显式 timeout 和 retries。禁止裸 `@DubboReference`。
- 本地 Bean 用 `@Resource`，不用 `@Autowired`。
- 禁止在 Controller 里 `@DubboReference`。RPC 收到 Handler 或 Business。

### 2.4 事务规范（红线）

禁止在数据库事务内调用 RPC，尤其是对端有写入。事务内 RPC 会占着连接和行锁，超时拖垮事务，本地回滚后对端写入无法回滚。

禁止：

- 事务内 RPC 写入。先 RPC，再本地事务。
- 事务内 RPC 查询。查询移到事务外，结果传入事务方法。
- `@Transactional` 方法内直接调用 `@DubboReference`。
- 事务内多个 RPC 组合写入。用可靠消息最终一致性，或拆步 + 补偿。

```java
public void transfer(Integer userId, BigDecimal amount) {
    fundLogService.recordTransferLog(userId, amount);
    doTransferInTransaction(userId, amount);
}

@Transactional(rollbackFor = Exception.class, timeout = 30)
public void doTransferInTransaction(Integer userId, BigDecimal amount) {
    accountMapper.deductBalance(userId, amount);
    accountMapper.updateStatus(userId, 1);
}
```

规则：

- 事务内只做数据库操作。RPC、Redis、HTTP、文件 IO 全部在事务外。
- `@Transactional` 必须 `rollbackFor = Exception.class`，禁止只回滚 RuntimeException。
- 必须设置 timeout，默认按 30 秒。
- 传播默认 REQUIRED。嵌套隔离用 REQUIRES_NEW。
- 查询方法 `@Transactional(readOnly = true)`。
- 确需分布式事务时，评审后使用可靠消息最终一致性。

## 三、SQL 开发规范

### 3.1 MyBatis

用户输入必须 `#{}`。`${}` 只允许动态表名、动态列名（ORDER BY / GROUP BY），且 Handler 层白名单校验，不在白名单抛 `GlobalException(ResultCode.PARAM_ERROR)`。

禁止 `SELECT *`。明确列出字段。原因：多传数据、妨碍覆盖索引、新字段可能泄露敏感数据。

批量查询用 `IN` + `foreach`。批量插入用一条 `foreach` insert。禁止 Java 循环里逐条 `mapper.insert()`。

### 3.2 计算下沉 Java（红线）

RDS 不能横向扩容，JVM 可以。能在 Java 做的逻辑禁止下推数据库。数据库只做存储和基本检索。复杂聚合、大数据量统计必须研发负责人评审。

禁止下推（无评审不可上）：

- 存储过程 / 触发器
- 复杂 JOIN 多表聚合
- `IF()`、`CASE WHEN` 做业务分支
- 子查询做业务过滤
- `GROUP BY + HAVING` 做业务统计
- 用 `ORDER BY + LIMIT` 在大结果上做业务排序
- `INSERT ... SELECT` 跨表复制
- `ON DUPLICATE KEY UPDATE` 承载业务判断

允许、无需评审：

- 按主键的增删改查
- 简单条件：status、时间范围
- 2 表以内且走索引的 JOIN
- 单表 `COUNT(*)` 做分页总数
- 有索引的单字段 ORDER BY
- LIMIT 分页
- 单表 SUM/MAX/MIN，且数据量 < 10 万行

需评审后才允许：3 表以上 JOIN、存储过程、超过 10 万行的聚合、复杂子查询、多字段 GROUP BY、批量 INSERT…SELECT。MR 标注 `[需评审-DB计算]`，写清原因、数据量、性能影响。研发负责人审批后实施。

合规方向：分页查明细，Java 里分组、过滤、分批写回。状态文案用枚举，不在 SQL 里 CASE。

### 3.3 索引

- WHERE 字段必须有索引，EXPLAIN 确认
- JOIN 字段类型一致且都有索引
- 联合索引最左前缀，区分度高的列在前
- 禁止在索引列上套函数：`DATE(create_time)` 改为范围
- 禁止隐式类型转换

### 3.4 查询性能

- 必须 LIMIT，禁止无分页全表查
- 超过 10 万行用游标：`WHERE id > #{lastId} LIMIT #{size}`
- 单次结果不超过 1000 行；导出不超过 10000 行
- 判断存在用 `SELECT 1 ... LIMIT 1` 或 EXISTS，不用 `COUNT(*)`
- 用 JOIN 替代子查询

### 3.5 表设计

- 必有 `id`（BIGINT 自增）、`create_time`、`update_time`
- 金额 `DECIMAL(18,2)`，禁止 FLOAT/DOUBLE；状态 TINYINT
- utf8mb4 / utf8mb4_general_ci
- 字段和表都必须有 COMMENT
- 业务数据用 status 软删除，禁止物理删除
- 表名小写加下划线：`gl_user`、`fund_account_log`

### 3.6 SQL 变更

1. DDL 放到 `release/sql/{YYYYMMDD}/`
2. 文件名 `{YYYYMMDD}_{模块}_{描述}.sql`
3. MR 含变更原因、影响范围、回滚 SQL
4. 大表加索引用 pt-online-schema-change
5. 禁止业务高峰执行 DDL

### 3.7 禁止任意 SQL 执行接口（红线）

禁止暴露可执行任意 SQL 的接口。数据访问必须是 Mapper 方法 + XML，或预编译的 JdbcTemplate。禁止 `@PostMapping` 接收 SQL 字符串再 `jdbcTemplate.execute(sql)` 或 `queryForList(sql)`。

## 四、日志安全规范

### 4.1 声明

用 Lombok `@Slf4j`。禁止 `LoggerFactory.getLogger`。

### 4.2 级别

| 级别 | 场景 |
|------|------|
| error | 影响业务、要人工介入：RPC 失败、数据库异常、资金失败 |
| warn | 可恢复：缓存未命中走 DB、限流、非核心失败 |
| info | 关键节点和审计：登录、下单、状态变更 |
| debug | 调试。禁止用 info 在生产打调试信息 |

### 4.3 格式

关键词全大写、下划线分隔：`MODULE_ACTION_RESULT`。参数用 `{}`。异常对象作为最后一个参数。关键业务带 userId、orderId、ip。只打需要的字段。

禁止字符串拼接。禁止只打 `getMessage()` 不传堆栈。禁止无关键词前缀的中文句子当唯一检索键。

### 4.4 禁止直接打印对象（红线）

禁止 `log.info("user={}", user)`、`JSON.toJSONString(param)`、打印 request/response/result 整个对象。

调试若必须看对象：只用 `log.debug`，且先 `ApiParamMaskUtil.maskApiParams`。

### 4.5 脱敏（红线）

| 数据 | 要求 |
|------|------|
| 密码 | 日志中完全禁止 |
| Token / JWT | 禁止完整值，最多前 8 位 |
| 手机号 | `StringEncryptor.encryptMobile` → 138****1234 |
| 身份证 | 110***********1234 |
| 银行卡 | 只留后 4 位 |
| 邮箱 | `StringEncryptor.encryptEmail` |
| 密钥 | 完全禁止 |

HTTP 参数用 `ApiParamMaskUtil.maskApiParams` / `maskApiParamsMap` / `markUrl`。已覆盖 password、token、secret、key、cert、sign、authorization。

审计日志可以用 info，但必须先脱敏。未脱敏的原始请求体禁止 info。

### 4.6 审计

以下操作 info 且落库：登录（userId、ip、deviceId、loginType、结果）、资金（userId、金额、类型、前后余额、orderId）、权限变更、敏感数据访问、生产数据修改（操作人、SQL、影响行数、审批单号）。保留 ≥ 180 天。

### 4.7 配置与密钥（红线）

禁止把密钥、密码、Token 放进 Nacos。Nacos 研发可看可改。密钥放 AWS Secrets Manager，启动时 SDK 拉取，研发不接触生产密钥。

| 类型 | 放哪 |
|------|------|
| 密钥/密码/Token | AWS Secrets Manager |
| 业务配置 | Nacos |
| 不随环境变的静态配置 | application.yml |

- 禁止密钥进 Git、源码、脚本
- 禁止把 Secrets Manager 拉到的值打进日志
- 启动拉取后缓存在内存，禁止每次使用都实时拉取
- 轮换后要能热刷新；可用 Nacos 的非密钥变更触发重新拉取
- dev/staging/prod 使用不同 Secret，禁止跨环境复用
- 研发对生产 Secret 只读或无权限

application.yml 只写 Secret ARN，不写密钥值。禁止 `spring.datasource.password: Prod@123456`，禁止 `private static final String DB_PASSWORD = "..."`。

## 五、异常处理规范

- 禁止 catch 后吞掉。捕获后打带堆栈的日志，再降级或抛业务异常。
- 禁止只打 `e.getMessage()`。
- 业务失败抛 `GlobalException(ResultCode.XXX)`，禁止 `new RuntimeException("验证失败")`。
- 空判断用 `ObjectUtils.isEmpty` 或 Optional。禁止不判空的链式调用。
- 返回用 `Result.newBuilder()` / `Result.genSuccessResult` / `Result.genFailResult`。生产环境不把堆栈返回前端。

## 六、接口与参数规范

Controller 只做参数校验和转发。

外部输入：非空、字符串最大长度、金额 ≥ 0、过滤特殊字符防 XSS、枚举值合法。

安全：对外接口 Token 校验，公开接口限流；登录、验证码、下单按 IP 限流；支付、提现幂等；三方 HMAC-SHA256；敏感接口时间戳 + 5 分钟有效期。

## 七、并发与线程安全规范

- 多线程用 `ConcurrentHashMap`、`CopyOnWriteArrayList`。禁止共享 `HashMap`、`ArrayList`、`SimpleDateFormat`。
- 时间用 `java.time` 的 `DateTimeFormatter`、`LocalDateTime`。
- `@Async` 只做旁路（通知、日志、上报），主路径不依赖异步结果返回前端。
- 异步必须 try-catch。重要任务失败要持久化失败记录或重试，不能只打日志。
- 资金并发：`setNx(lockKey, lockToken, ttl)`，token 用 UUID，finally 里比对 token 再删除。

## 八、Redis 使用规范

Redis 是内存、单线程。禁止慢命令。Key 必须有 TTL。读走只读池。客户端是 Jedis，封装为 RedisService。

### 8.1 Key

格式 `{MODULE}:{BUSINESS}:{ID}`，全大写，冒号分隔。不超过 200 字符。用业务 ID，禁止把对象 JSON 拼进 Key。优先复用 RedisKeyHelper、KeyConstant。不同业务前缀必须不同。

正确：`USER_HEARTBEAT_BALANCE:`、`FUND_TRANSFER_LOCK:`、`LOGIN_FAIL_COUNT:`、`USER_INFO:`、`VERIFY_CODE:`、`RATE_LIMIT:`、`USER_TOKEN:`。

禁止 `USER:` 同时表示余额和资料。

### 8.2 红线

| 规则 | 要求 |
|------|------|
| TTL | 必须有过期时间。两参 `set(key, value)` 在 RedisService 中默认 3600 秒。`expireTime <= 0`、`persist`、Jedis `set` 后不 `expire` 算无 TTL |
| 安全类 TTL | 最长 4 小时（14400 秒），更长要续期，禁止一次设超长 TTL |
| 抖动 | `ttl + ThreadLocalRandom.current().nextInt(60)` |
| KEYS | 禁止 `redis.keys(pattern)` |
| SCAN | 禁止 scan、scanKey、scanDeleteByPattern。批量删除放运维窗口手工做 |
| FLUSH | 禁止 FLUSHALL / FLUSHDB |
| 大 Key | String 不超过 10KB；Hash/Set/ZSet 元素不超过 5000 |
| 大范围 | 禁止 ZRANGE 全量、SMEMBERS 大集合、HGETALL 大 Hash |
| 穿透 | 空值短 TTL 60 秒，空标记 `__BLANK__` |
| 更新 | 先更新 DB，再 delete，不在写路径更新缓存 |
| 击穿 | setNx 只放一个线程回源 |

### 8.3 结构选型

单对象和列表用 String。计数器用 incrBy。锁用 setNx。多字段用 Hash。去重用 Set 的 sismember。排行榜用 ZSet 的 zrangeByScore。禁止用 Redis List 当消息队列。禁止 Redis Pub/Sub。消息用 Kafka，推送可用 EMQX。

### 8.4 缓存

标准路径：读缓存，异常则 warn 并回源 DB，回写带 TTL，写失败不影响返回值。

击穿：锁 Key 单独前缀，setNx，拿不到锁则短暂等待再读缓存。释放前比对 token。

空值：`exists` 区分未缓存和空值缓存。空值 TTL 60 秒。

### 8.5 分布式锁

`setNx(key, value, expireTime)` 必须原子。禁止 `getLock(key, second)`（setnx 与 expire 分两步）。锁值用 UUID，禁止固定 `"1"`。过期 10–30 秒。按 userId 等业务维度，禁止全局锁。锁内禁止 RPC、慢 SQL、耗时操作。finally 释放，释放前比对 token。需要重试时用 `getSafetyLockWithResult(key, second, retryTimes, retryInterval)`。

### 8.6 批量

用 pipeline 或 MGET。禁止循环单条 set。

### 8.7 异常

Redis 异常必须降级到 DB，禁止缓存故障阻断主流程。Redis 不是一致性数据源。

## 九、Elasticsearch 使用规范

ES 7.4.0 + RestHighLevelClient，封装在 common-elasticsearch。ES 是查询引擎。禁止事务内调用。必须限制字段和条数。异常降级，不阻断业务。

### 9.1 客户端

继承 `ElasticsearchBaseDao`，使用注入的 esClient。禁止自行 `new RestHighLevelClient`。禁止在 `@Transactional` 方法里 search。

### 9.2 索引

报表：`report-{业务}-{时间分片}`，如 `report-withdraw-202611`、`report-login-20261128`。用户索引 `gl_user`。允许 `report-withdraw-*`。禁止 `report-*`，除非评审通过。索引名用常量。

### 9.3 查询红线

- `fetchSource` 只取需要的字段
- `size` ≤ 10000，更大用 scroll，用完 clearScroll
- 禁止 `from + size > 10000`
- 禁止 `wildcardQuery` 前缀或中缀通配（`*keyword*`）。用 matchQuery 或 matchPhraseQuery
- terms 聚合必须 `.size(N)`
- 报表查询必须有 `rangeQuery` 时间条件
- 事务内禁止 ES
- try-catch，失败返回空列表或默认值。禁止 `printStackTrace`

### 9.4 聚合

时间范围 + terms.size + 只要聚合时 `size(0)`。禁止不写 size 的 terms。

### 9.6 DSL

禁止暴露任意 DSL 接口。禁止把用户输入拼进 DSL 字符串。前端只传业务参数；后端用 QueryBuilder，或预定义模板并做 JSON 校验。

## 十、Dubbo 使用规范

RPC 接口、入参 DTO、返回 DTO、URL 路径放在独立 JAR（如 fund-rpc-api.jar）。消费方 Maven 依赖该 JAR。禁止在消费方复制接口或自定义 DTO。禁止继承、覆盖、增删 JAR 里的字段。禁止 `@DubboReference(url = "dubbo://...")`。

DTO 实现 `Serializable`。升级只增字段，不删不改名。新字段有默认值。

`@DubboReference` 必须写 timeout 和 retries。

| 类型 | timeout | retries |
|------|---------|---------|
| 查询 | 3000 | 1 |
| 写 | 5000 | 0 |
| 资金 | 5000 | 0 |
| 通知 | 3000 | 0 |

调用后用 `RPCResponseUtils.isSuccess`。失败打日志并抛 `GlobalException(ResultCode.RPC_CALL_FAIL)`。禁止不判断成功就 `getData()`。`GlobalException` 原样抛出，其他异常记日志再转业务异常。

## 十一、资金安全规范

- 金额 `BigDecimal`，用字符串构造。禁止 float/double，禁止 `new BigDecimal(double)`。
- 比较用 `compareTo`，禁止 `equals`。
- 库字段 `DECIMAL(18,2)`。
- 余额更新必须带条件：`balance = balance - #{amount} WHERE user_id = #{userId} AND balance >= #{amount}`。
- 每笔交易唯一 orderId，重复请求返回原结果。
- 资金事务内禁止 RPC。
- 记录操作前后余额。
- 每日对账，差异告警。

## 十二、Git 与 MR

| 分支 | 用途 |
|------|------|
| main | 生产主干，禁止直接 push |
| release/* | 发布，如 release/20261128 |
| feature/* | feature/BTY-xxxx-描述 |
| hotfix/* | hotfix/BTY-xxxx-描述 |

Commit：`[BTY-xxxx] feat|fix|refactor|perf|docs: 描述`。

MR 必须含：变更说明、影响范围、回滚方案、安全检查（无硬编码密钥、无未白名单的 `${}`、无任意 SQL、无任意 DSL、无敏感日志、无直接打印对象、密钥未进 Nacos、新接口有鉴权、资金幂等、事务内无 RPC、事务内无 ES）。

禁止 force push 到 main/release。禁止一个 MR 塞多个无关功能。禁止提交 application-local.yml、.env、IDE 里的密钥。

## 十三、发布与回滚

发布前：CI（git-secrets、SAST、SCA、单测）通过；至少 1 人审批，核心模块 2 人；回滚方案就绪；SQL 在 `release/sql/{YYYYMMDD}/`；Nacos 业务配置在 `release/nacos/{YYYYMMDD}/` 且无密钥；密钥已在 Secrets Manager；接口文档已更新。

发布：负责人触发生产流水线，运维确认，部署后验证核心功能，观察 15 分钟，异常立即回滚。禁止手工打包上生产。

| 问题 | 回滚 |
|------|------|
| 代码 | 退回上一稳定版本 |
| DB | 执行预先写好的回滚 SQL |
| 配置 | Nacos 回到上一版本 |
| 无法回滚 | 立即修复 + 热更新，24 小时内复盘 |

## 十四、Code Review 检查清单

安全必查：无硬编码密钥和 Token；密钥未进 Nacos；`${}` 在白名单；无任意 SQL；无任意 DSL；敏感表无 `SELECT *`；日志无明文敏感信息；无直接打印对象；新接口有鉴权；敏感接口幂等；资金用 BigDecimal 和条件更新；事务内无 RPC；事务内无 ES；无测试账号或后门。

性能：无循环单条查库；无全表无分页；Redis Key 有 TTL；安全类 TTL ≤ 4 小时；前缀按业务唯一；无 KEYS；无 scan 家族；不用 Redis 做队列或 Pub/Sub；大结果有上限；ES 有 fetchSource 和时间范围；无 wildcard 前缀通配；from+size ≤ 10000；ES 有降级；Dubbo 有 timeout 和 retries；RPC 来自公共 JAR；业务计算不在库内，除非已评审。

质量：命名无拼音和滥用缩写；无空指针和吞异常；日志格式正确；分层正确；无 SimpleDateFormat；Commit 含 Jira 单号。

## 十五、文档维护

接口变更更新接口文档。DDL / Nacos 变更进入 `release/` 对应日期目录，并带回归与回滚说明。规范本身的例外必须在 MR 里写明评审结论，不能靠口头放行。
