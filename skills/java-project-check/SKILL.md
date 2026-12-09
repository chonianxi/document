---
name: java-dev-standard-check
description: >-
  Audits a Java service against the team Java development standard for the
  digital-bet-service stack (JDK 8, Spring Boot 2.2, Dubbo 2.7, MyBatis, Redis,
  Elasticsearch, Kafka, Nacos, AWS Secrets Manager): naming, layering, SQL, log
  and secret safety, transactions, Redis, Elasticsearch, Dubbo, fund safety,
  Git/MR, and release rollback. Use when the user asks for 规范落地检查,
  规范检查, Java 开发规范, 项目规范审计, standards compliance, or
  /java-dev-standard-check on one project, every project, or a diff. Does not
  replace /code-reviewer.
---

# Java 开发规范落地检查

对照 [standards.md](standards.md) 检查一个或每个 Java 项目。日常 MR 审查仍用 `/code-reviewer`。本 skill 只出检查报告，不改业务代码。

规范正文以 [standards.md](standards.md) 为准。判定步骤和降级条件用 [checklist.md](checklist.md)。两边冲突时以 standards.md 的红线为准。

## 范围

| 用户说法 | 模式 |
|----------|------|
| 落地、全量、差距、每个项目 | `full` |
| MR、diff、这次改动、审查提交 | `diff` |
| 没说 | 点名项目用 `full`；只说「看我这次改的」用 `diff` |

项目别名按仓库目录名解析，不写死盘符：`bet` → `digital-bet-service`，`gateway` → `open-gateway`，`svp` → `sports_video_platform`，`pay` → `st-pay-script`。先在当前工作区找同名目录，再找同级目录。

「每个项目」= 工作区下带 `pom.xml` 且有 `src/main/java` 的一级子目录。没有 Java 源码的仓标 N/A，不扫描。

没有 Dubbo / ES / Redis / 资金模块的章节标 N/A。RabbitMQ 或 Kafka 发送业务消息本身不判红；用 Redis 做队列或 Pub/Sub 仍判红。

## 扫描

脚本与本文件同目录：`scripts/scan_java_standard.py`。用读到本 skill 的目录拼绝对路径。

```bash
python "<skill>/scripts/scan_java_standard.py" --root "<repo>" --mode full
python "<skill>/scripts/scan_java_standard.py" --root "<repo>" --mode diff --json-out "<repo>/.scan-java-standard.json"
```

多仓顺序跑。先看 stdout 摘要，再对红线最多的仓读样本。`--json-out` 只在需要回看样本时写，报告结束后删除该 json，不要提交。

stdout 里的 `password=***` 保持打码。禁止把密钥值写进报告。

## 确认

1. 打开 [checklist.md](checklist.md)。
2. `full`：每类红线读 3 条主代码样本。样本都是误报则去掉该类；部分成立则写「脚本 N，复核 3 条成立」。
3. `diff`：每条红线样本都读。
4. `tx-external-same-file` 不是违规。打开方法体，RPC、ES、Redis、HTTP、文件 IO 在 `@Transactional` 方法里才算红线。
5. `${}` 只在「动态表名或排序列 + 调用链白名单」时降级。
6. 资金仓读 1 条余额更新 SQL，看有没有 `balance >= amount`。
7. 有配置变更时看 `release/nacos/` 和 yml，密钥字面量算红线。

误报不要为了凑数留下。看不清就标「待确认」，并写还缺哪段代码。

## 与现有 .mdc 不一致时

报告单列「口径差异」。检查结论按本规范，不按旧条文把红线放行：

| 主题 | 本规范 | 仓库里常见旧口径 |
|------|--------|------------------|
| 密钥 | AWS Secrets Manager，禁止进 Nacos | 敏感配置走 Nacos |
| Redis SCAN | 代码里禁止 scan / scanKey / scanDeleteByPattern | 允许 SCAN 分批 |
| Key 形式 | 全大写 + 冒号 | 有的示例是全小写 |
| 金额列 | `DECIMAL(18,2)` | 有的写 `DECIMAL(16,2)` |
| 注入 | 字段用 `@Resource` | 未禁止 `@Autowired` |
| 消息 | 不用 Redis 当 MQ | 业务 MQ 可能是 RabbitMQ |

## 报告

```markdown
# Java 规范落地检查 — {项目}

- 模式：full / diff
- 结论：不通过 / 有条件通过 / 通过
- 主代码红线：{类数} 类，脚本命中 {条数}（已复核样本 {条数}）
- 测试代码红线：{条数}（不计入结论）
- 黄色：{条数}

## 红线
| 优先级 | 规则 | 计数 | 样本 | 判定 |
| P0 | 3.1.1 sql-dollar | 40（复核 3） | path:line | 成立，未见白名单 |

优先级：P0 注入、任意 SQL、密钥、敏感日志、SELECT *；P1 事务内 RPC/ES、Redis KEYS/SCAN/FLUSH、资金精度与条件更新、写接口 Dubbo retries；P2 @Autowired、事务 timeout、日志拼接、枚举后缀等存量。

## 需评审
db-calc 等黄色项。没有 `[需评审-DB计算]` 就标缺口。

## 口径差异
只写本次命中的主题。

## N/A 与未覆盖
缺 Dubbo / ES / 资金模块时写在这里。

## 落地顺序
先 P0 再 P1。不要在本轮改代码，除非用户另点名要修。
```

结论：

- 主代码有确认的红线 → 不通过
- 没有红线，黄色或人工项未闭合 → 有条件通过
- 红线复核后都不成立，人工抽样没有新的红线 → 通过

多项目先给总表（项目、主代码红线类数、结论），再按仓展开。不要把每个仓的全部样本贴进同一条回复；每个仓每类最多 5 条样本。

## 不做的事

- 不改、不提交业务代码
- 不把本报告当成 `/code-reviewer` 或 `/pre-merge-gate` 的替代品
- 不把测试代码红线算进「不通过」
- 不连接数据库或 Redis 验证线上数据
