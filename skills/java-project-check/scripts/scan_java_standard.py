#!/usr/bin/env python3
"""Scan a Java repo against the java-dev-standard-check red lines.

Stdlib only. Prints a short summary to stdout and writes sample JSON when
--json-out is set. Exit 0 on a successful scan (findings are data, not a
tool failure). Exit 1 on usage errors or a failed --self-test.

Does not print secret values. Suspected literals are redacted.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


SKIP_DIR_NAMES = {
    ".git",
    ".idea",
    ".worktrees",
    "target",
    "build",
    "node_modules",
    "dist",
    "out",
    "generated-sources",
    "generated",
}

SOURCE_SUFFIXES = {".java", ".xml", ".yml", ".yaml", ".sql", ".properties"}
MAX_FILE_BYTES = 2_000_000
MAX_SAMPLES = 8

JAVA_SECRET = re.compile(
    r'(?i)\b(password|passwd|secret|api[_-]?key|private[_-]?key|access[_-]?key|secret[_-]?key)\b\s*=\s*"([^"$\\][^"]{5,})"'
)
YAML_SECRET = re.compile(
    r"(?im)^[\s-]*(password|passwd|secret|api[-_]key|private[-_]key|access[-_]key|secret[-_]key)\s*:\s*(['\"]?)([^'\"#\n]+?)\2\s*$"
)
PLACEHOLDER = re.compile(
    r"(?i)^(\$\{.*\}|<.*>|enc\(.*\)|change.?me|example|placeholder|your[_-]?|xxx+|\*+|<[^>]+>|null|none|empty|test)$"
)


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def strip_comments(text: str, suffix: str) -> str:
    """Replace comments with spaces, keeping newlines so line numbers stay put."""
    out = list(text)
    i = 0
    n = len(text)
    mode = "xml" if suffix == ".xml" else "java" if suffix == ".java" else "hash"
    while i < n:
        if text[i] == "\n":
            i += 1
            continue
        if mode == "xml" and text.startswith("<!--", i):
            j = text.find("-->", i + 4)
            end = n if j < 0 else j + 3
            for k in range(i, end):
                if out[k] != "\n":
                    out[k] = " "
            i = end
            continue
        if mode != "xml" and text.startswith("//", i):
            j = text.find("\n", i)
            end = n if j < 0 else j
            for k in range(i, end):
                out[k] = " "
            i = end
            continue
        if mode != "xml" and text.startswith("/*", i):
            j = text.find("*/", i + 2)
            end = n if j < 0 else j + 2
            for k in range(i, end):
                if out[k] != "\n":
                    out[k] = " "
            i = end
            continue
        if mode == "hash" and text[i] == "#":
            j = text.find("\n", i)
            end = n if j < 0 else j
            for k in range(i, end):
                out[k] = " "
            i = end
            continue
        i += 1
    return "".join(out)


def line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def line_text(text: str, line_no: int) -> str:
    lines = text.splitlines()
    if 1 <= line_no <= len(lines):
        return lines[line_no - 1].strip()
    return ""


def redact(snippet: str) -> str:
    snippet = JAVA_SECRET.sub(lambda m: f'{m.group(1)}="***"', snippet)
    snippet = YAML_SECRET.sub(lambda m: f"{m.group(1)}: ***", snippet)
    return snippet


def is_test(path: Path) -> bool:
    parts = {p.lower() for p in path.parts}
    return "test" in parts and "src" in parts


def iter_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIR_NAMES and not d.startswith(".worktrees")]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() not in SOURCE_SUFFIXES:
                continue
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            yield path


def rel(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


class RuleHit:
    def __init__(self, rule_id: str, severity: str, section: str, title: str):
        self.rule_id = rule_id
        self.severity = severity
        self.section = section
        self.title = title
        self.count = 0
        self.main = 0
        self.test = 0
        self.samples = []

    def add(self, file: str, line: int, evidence: str, test: bool) -> None:
        self.count += 1
        if test:
            self.test += 1
        else:
            self.main += 1
        if len(self.samples) < MAX_SAMPLES:
            self.samples.append(
                {
                    "file": file,
                    "line": line,
                    "scope": "test" if test else "main",
                    "evidence": redact(evidence)[:180],
                }
            )

    def as_dict(self) -> dict:
        return {
            "id": self.rule_id,
            "severity": self.severity,
            "section": self.section,
            "title": self.title,
            "count": self.count,
            "main": self.main,
            "test": self.test,
            "samples": self.samples,
        }


def find_annotation(text: str, name: str):
    """Yield (start_index, annotation_source) for @Name including a (...) block."""
    token = "@" + name
    start = 0
    while True:
        i = text.find(token, start)
        if i < 0:
            return
        j = i + len(token)
        while j < len(text) and text[j] in " \t\r\n":
            j += 1
        if j < len(text) and text[j] == "(":
            depth = 0
            k = j
            while k < len(text):
                if text[k] == "(":
                    depth += 1
                elif text[k] == ")":
                    depth -= 1
                    if depth == 0:
                        k += 1
                        break
                k += 1
            yield i, text[i:k]
            start = k
        else:
            yield i, text[i:j]
            start = j


def split_args(call_inside: str):
    args = []
    buf = []
    depth = 0
    quote = None
    for ch in call_inside:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            continue
        if ch in "([{":
            depth += 1
            buf.append(ch)
            continue
        if ch in ")]}":
            depth = max(0, depth - 1)
            buf.append(ch)
            continue
        if ch == "," and depth == 0:
            args.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        args.append(tail)
    return args


def looks_like_placeholder(value: str) -> bool:
    value = value.strip().strip("'").strip('"')
    if not value or value.startswith("${") or value.startswith("ENC("):
        return True
    return bool(PLACEHOLDER.match(value))


def scan_text(path: Path, root: Path, hits: dict) -> None:
    suffix = path.suffix.lower()
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return
    text = strip_comments(raw, suffix)
    file = rel(root, path)
    test = is_test(path)
    name = path.name

    def add(rule: str, index: int, evidence: str | None = None) -> None:
        line = line_of(text, index)
        snippet = evidence if evidence is not None else line_text(text, line)
        hits[rule].add(file, line, snippet, test)

    if suffix == ".xml" and re.search(r"<(?:mapper|select|insert|update|delete)\b", text):
        for m in re.finditer(r"\$\{", text):
            add("sql-dollar", m.start())
        for m in re.finditer(r"(?i)\bselect\s+(?:distinct\s+)?\*", text):
            add("select-star", m.start())
        for m in re.finditer(
            r"(?i)\b(group\s+by|having|on\s+duplicate\s+key\s+update|case\s+when)\b|insert\s+into[\s\S]{0,120}?\bselect\b",
            text,
        ):
            add("db-calc", m.start(), m.group(0)[:80])

    if suffix == ".sql":
        for m in re.finditer(r"(?i)\bselect\s+(?:distinct\s+)?\*", text):
            add("select-star", m.start())
        for m in re.finditer(r"(?i)\b(create\s+procedure|create\s+trigger)\b", text):
            add("db-calc", m.start(), m.group(0))

    if suffix in {".yml", ".yaml", ".properties"}:
        for m in YAML_SECRET.finditer(text):
            if looks_like_placeholder(m.group(3)):
                continue
            add("secret-literal", m.start(), f"{m.group(1)}=***")

    if suffix != ".java":
        return

    for m in re.finditer(r"@(?:Select|Update|Insert|Delete)\b", text):
        window = text[m.start() : m.start() + 500]
        if "${" in window:
            add("sql-dollar", m.start(), window.replace("\n", " ")[:120])
        if re.search(r"(?i)\bselect\s+(?:distinct\s+)?\*", window):
            add("select-star", m.start(), window.replace("\n", " ")[:120])

    for m in re.finditer(r"\.printStackTrace\s*\(", text):
        add("print-stack", m.start())
    for m in re.finditer(r"new\s+SimpleDateFormat\s*\(", text):
        add("simple-date-format", m.start())
    for m in re.finditer(r"LoggerFactory\s*\.\s*getLogger\s*\(", text):
        add("logger-factory", m.start())
    for m in re.finditer(r"@Autowired\b", text):
        add("autowired", m.start())
    for m in re.finditer(r"\babstract\s+class\s+Abstract[A-Z]\w*", text):
        add("abstract-prefix", m.start())
    for m in re.finditer(
        r"(?m)^[ \t]*(?:(?:public|protected|private)[ \t]+)?(?:static[ \t]+)?(?:final[ \t]+)?(?:boolean|Boolean)[ \t]+is[A-Z]\w*\s*(?:=[^;()]*)?;",
        text,
    ):
        add("boolean-is-field", m.start())
    for m in re.finditer(r"\benum\s+\w+Enum\b", text):
        add("enum-suffix", m.start())
    for m in re.finditer(
        r"(?i)\b(?:double|float)\s+(?:amount|balance|fee|money|price|betAmount)\b",
        text,
    ):
        add("money-primitive", m.start())
    for m in re.finditer(r"\.equals\s*\(\s*BigDecimal\.ZERO\s*\)", text):
        add("money-equals", m.start())
    for m in re.finditer(r"new\s+BigDecimal\s*\(\s*(?!\"|')", text):
        add("money-new-double", m.start())
    for m in re.finditer(
        r"(?i)(?:redis\w*|jedis\w*|redisTemplate|stringRedisTemplate)\s*\.\s*keys\s*\(",
        text,
    ):
        add("redis-keys", m.start())
    for m in re.finditer(
        r"\b(?:scanDeleteByPattern|scanKey|deleteByPattern)\s*\(",
        text,
    ):
        add("redis-scan", m.start())
    for m in re.finditer(r"(?i)\.\s*flush(?:all|db)\s*\(", text):
        add("redis-flush", m.start())
    for m in re.finditer(
        r"(?i)(?:redis\w*|jedis\w*)\s*\.\s*(?:publish|subscribe|lpush|rpush|lpop|rpop)\s*\(",
        text,
    ):
        add("redis-mq", m.start())
    for m in re.finditer(r"\bgetLock\s*\(", text):
        add("redis-getlock", m.start())
    for m in re.finditer(r"(?i)\.\s*(?:hgetAll|smembers)\s*\(", text):
        add("redis-big-op", m.start())
    for m in re.finditer(r"wildcardQuery\s*\(", text):
        window = text[m.start() : m.start() + 180]
        if "*" in window:
            add("wildcard-query", m.start(), window.replace("\n", " ")[:120])
    for m in re.finditer(r"\.from\s*\(\s*(\d{5,})\s*\)", text):
        add("es-deep-page", m.start())
    for m in re.finditer(r"matchAllQuery\s*\(", text):
        add("es-match-all", m.start())
    for m in re.finditer(r"""indices\s*\(\s*["']report-\*["']""", text):
        add("es-all-index", m.start())
    for m in re.finditer(r"""["']report-\*["']""", text):
        add("es-all-index", m.start())
    for m in JAVA_SECRET.finditer(text):
        if looks_like_placeholder(m.group(2)):
            continue
        add("secret-literal", m.start(), f"{m.group(1)}=***")

    for m in re.finditer(
        r"jdbcTemplate\s*\.\s*(?:execute|query|queryForList|queryForMap|queryForObject|update|batchUpdate)\s*\(\s*([A-Za-z_][\w.]*)",
        text,
    ):
        add("jdbc-arbitrary", m.start())
    if re.search(r"\bexecuteSql\s*\(", text) or re.search(r"""@(?:Post|Get|Request)Mapping\s*\(\s*["'][^"']*sql""", text):
        m = re.search(r"\bexecuteSql\s*\(|@(?:Post|Get|Request)Mapping\s*\([^)]*sql", text)
        if m:
            add("jdbc-arbitrary", m.start())

    for m in re.finditer(r"log\s*\.\s*(?:info|warn|error|debug)\s*\(", text):
        end = min(len(text), m.start() + 400)
        stmt = text[m.start() : end]
        cut = stmt.find(";")
        if cut > 0:
            stmt = stmt[:cut]
        if re.search(r'"\s*\+', stmt):
            add("log-concat", m.start(), stmt.replace("\n", " ")[:140])
        if re.search(r"toJSONString\s*\(|JSON\s*\.\s*toJSON\s*\(", stmt):
            add("log-json-object", m.start(), stmt.replace("\n", " ")[:140])
        if re.search(r"(?i)\b(password|passwd|secret|privateKey|idCard|bankCard)\b", stmt) and not re.search(
            r"(?i)mask|encrypt|desensit", stmt
        ):
            add("log-sensitive", m.start(), redact(stmt.replace("\n", " ")[:140]))

    has_tx = "@Transactional" in text
    has_rpc = "@DubboReference" in text or "esClient" in text or "Elasticsearch" in text
    if has_tx and has_rpc:
        idx = text.find("@Transactional")
        add("tx-external-same-file", idx, "@Transactional 与 RPC/ES 出现在同一文件")

    for idx, ann in find_annotation(text, "DubboReference"):
        if "timeout" not in ann:
            add("dubbo-no-timeout", idx, ann.replace("\n", " ")[:120])
        if "retries" not in ann:
            add("dubbo-no-retries", idx, ann.replace("\n", " ")[:120])
        if re.search(r"\burl\s*=", ann):
            add("dubbo-url", idx, ann.replace("\n", " ")[:120])

    if "/controller/" in file.lower() or name.endswith("Controller.java"):
        if "@DubboReference" in text:
            add("dubbo-in-controller", text.find("@DubboReference"))
        if re.search(r"\w+Mapper\b", text):
            add("controller-mapper", text.find("Mapper"))

    for idx, ann in find_annotation(text, "Transactional"):
        if "rollbackFor" not in ann and "readOnly" not in ann:
            add("tx-no-rollback", idx, ann.replace("\n", " ")[:100])
        if "timeout" not in ann:
            add("tx-no-timeout", idx, ann.replace("\n", " ")[:100])

    for m in re.finditer(r"(?:redisService|redis\w*)\s*\.\s*set\s*\(", text):
        end = text.find(")", m.end())
        if end < 0 or end - m.end() > 300:
            continue
        inside = text[m.end() : end]
        if "\n" in inside and inside.count("\n") > 4:
            continue
        args = split_args(inside)
        if not args:
            continue
        last = args[-1]
        if len(args) >= 3 and re.fullmatch(r"-?\d+", last):
            ttl = int(last)
            if ttl <= 0:
                add("redis-no-ttl", m.start(), f"TTL={last}")
            elif ttl > 14400:
                add("redis-ttl-long", m.start(), f"TTL={last}")
    for m in re.finditer(r"\.persist\s*\(", text):
        add("redis-no-ttl", m.start(), "persist 去掉过期时间")


RULES = [
    ("sql-dollar", "red", "3.1.1", "MyBatis ${} 拼接，须白名单"),
    ("select-star", "red", "3.1.3", "SELECT *"),
    ("jdbc-arbitrary", "red", "3.7", "疑似任意 SQL 执行"),
    ("db-calc", "yellow", "3.2", "数据库侧业务计算，需评审"),
    ("secret-literal", "red", "4.7", "疑似硬编码密钥或写入配置文件"),
    ("print-stack", "red", "5.1", "printStackTrace"),
    ("log-concat", "red", "4.3", "日志字符串拼接"),
    ("log-json-object", "red", "4.4", "日志序列化整个对象"),
    ("log-sensitive", "red", "4.5", "日志疑似打印敏感字段"),
    ("simple-date-format", "red", "7.2", "SimpleDateFormat"),
    ("logger-factory", "red", "4.1", "手动声明 Logger"),
    ("autowired", "red", "2.3", "@Autowired（字段注入应使用 @Resource）"),
    ("abstract-prefix", "red", "1.3", "抽象类以 Abstract 开头"),
    ("boolean-is-field", "red", "1.3", "布尔字段以 is 开头"),
    ("enum-suffix", "yellow", "1.2", "枚举类使用 Enum 后缀"),
    ("money-primitive", "red", "11.1", "金额使用 float/double"),
    ("money-equals", "red", "11.1", "金额用 equals 比较"),
    ("money-new-double", "yellow", "11.1", "BigDecimal 非字符串构造"),
    ("redis-keys", "red", "8.2", "Redis KEYS"),
    ("redis-scan", "red", "8.2", "scan / scanKey / scanDeleteByPattern / deleteByPattern"),
    ("redis-flush", "red", "8.2", "FLUSHALL / FLUSHDB"),
    ("redis-mq", "red", "8.3", "Redis 用作队列或 Pub/Sub"),
    ("redis-getlock", "red", "8.5", "getLock（setnx 与 expire 非原子）"),
    ("redis-big-op", "red", "8.2", "HGETALL / SMEMBERS"),
    ("redis-no-ttl", "red", "8.2", "expireTime<=0 或 persist"),
    ("redis-ttl-long", "yellow", "8.2", "TTL 超过 4 小时"),
    ("wildcard-query", "red", "9.3", "wildcardQuery 带通配"),
    ("es-deep-page", "red", "9.3", "ES from >= 10000"),
    ("es-match-all", "yellow", "9.3", "matchAllQuery"),
    ("es-all-index", "red", "9.2", "索引通配 report-*"),
    ("dubbo-no-timeout", "red", "10.2", "@DubboReference 未写 timeout"),
    ("dubbo-no-retries", "red", "10.2", "@DubboReference 未写 retries"),
    ("dubbo-url", "red", "10.1.3", "@DubboReference 手写 url"),
    ("dubbo-in-controller", "red", "2.3", "Controller 直接 @DubboReference"),
    ("controller-mapper", "red", "2.1", "Controller 引用 Mapper"),
    ("tx-no-rollback", "red", "2.4.3", "@Transactional 未指定 rollbackFor"),
    ("tx-no-timeout", "red", "2.4.3", "@Transactional 未指定 timeout"),
    ("tx-external-same-file", "yellow", "2.4", "同一文件既有事务又有 RPC/ES，需看方法体"),
]


def new_hits() -> dict:
    return {rule_id: RuleHit(rule_id, sev, section, title) for rule_id, sev, section, title in RULES}


def scan_root(root: Path, only_files: set[str] | None) -> dict:
    hits = new_hits()
    files = 0
    for path in iter_files(root):
        relative = rel(root, path)
        if only_files is not None and relative not in only_files:
            continue
        files += 1
        scan_text(path, root, hits)
    return {"files": files, "rules": [h.as_dict() for h in hits.values() if h.count]}


def git_changed(root: Path) -> set[str] | None:
    if not (root / ".git").exists():
        return None
    names: set[str] = set()
    for args in (
        ["git", "-C", str(root), "diff", "--name-only", "HEAD"],
        ["git", "-C", str(root), "diff", "--name-only", "--cached"],
        ["git", "-C", str(root), "ls-files", "--others", "--exclude-standard"],
    ):
        try:
            proc = subprocess.run(args, check=False, capture_output=True, text=True, encoding="utf-8", errors="ignore")
        except OSError:
            return None
        if proc.returncode != 0:
            continue
        for line in proc.stdout.splitlines():
            line = line.strip().replace("\\", "/")
            if line:
                names.add(line)
    return names


def print_summary(project: str, mode: str, result: dict) -> None:
    rules = result["rules"]
    main_red = sum(r["main"] for r in rules if r["severity"] == "red")
    test_red = sum(r["test"] for r in rules if r["severity"] == "red")
    yellow = sum(r["count"] for r in rules if r["severity"] == "yellow")
    print(f"project: {project}")
    print(f"mode: {mode}")
    print(f"files: {result['files']}")
    print(f"main_red: {main_red}")
    print(f"test_red: {test_red}")
    print(f"yellow: {yellow}")
    print("---")
    order = {"red": 0, "yellow": 1}
    for rule in sorted(rules, key=lambda r: (order.get(r["severity"], 9), -r["main"], r["id"])):
        print(
            f"[{rule['severity']}] {rule['id']} {rule['section']} {rule['title']} "
            f"count={rule['count']} main={rule['main']} test={rule['test']}"
        )
        for sample in rule["samples"][:5]:
            print(f"  {sample['scope']} {sample['file']}:{sample['line']} {sample['evidence']}")


def build_fixture(dir_path: Path) -> None:
    (dir_path / "src/main/java/com/seektop/demo").mkdir(parents=True)
    (dir_path / "src/main/resources/mapper").mkdir(parents=True)
    (dir_path / "src/main/java/com/seektop/demo/controller").mkdir(parents=True)
    (dir_path / "src/main/resources/mapper/UserMapper.xml").write_text(
        """<mapper>
  <select id="selectById">
    SELECT * FROM gl_user WHERE id = ${userId}
  </select>
  <!-- SELECT * FROM commented -->
  <select id="stat">
    SELECT user_id FROM t GROUP BY user_id HAVING SUM(amount) > 1
  </select>
</mapper>
""",
        encoding="utf-8",
    )
    (dir_path / "src/main/java/com/seektop/demo/controller/LoginController.java").write_text(
        """
package com.seektop.demo.controller;
import org.springframework.beans.factory.annotation.Autowired;
public class LoginController {
    @Autowired
    private UserMapper userMapper;
    @DubboReference
    private FundService fundService;
    @org.springframework.web.bind.annotation.PostMapping("/sql/execute")
    public void executeSql(String sql) { jdbcTemplate.execute(sql); }
}
""",
        encoding="utf-8",
    )
    (dir_path / "src/main/java/com/seektop/demo/LoginHandler.java").write_text(
        """
package com.seektop.demo;
import org.slf4j.LoggerFactory;
import java.text.SimpleDateFormat;
public abstract class AbstractLoginHandler {
    private static final Logger logger = LoggerFactory.getLogger(AbstractLoginHandler.class);
    private boolean isDeleted;
    private double amount;
    @Transactional
    public void transfer() {
        fundService.record();
        new SimpleDateFormat("yyyy");
        e.printStackTrace();
        log.error("FAIL userId=" + userId);
        log.info("param={}", JSON.toJSONString(param));
        log.info("password={}", password);
        if (amount.equals(BigDecimal.ZERO)) {}
        new BigDecimal(0.01);
        redisService.keys(pattern);
        redisService.scanDeleteByPattern(pattern);
        redisService.getLock(key, 10);
        redisService.publish(channel, msg);
        redisService.set(key, value, 0);
        jedis.flushAll();
        jedis.hgetAll(key);
        QueryBuilders.wildcardQuery("username", "*" + keyword + "*");
        source.from(10000);
        QueryBuilders.matchAllQuery();
        new SearchRequest().indices("report-*");
        @DubboReference(url = "dubbo://127.0.0.1:20880")
        private Svc svc;
    }
}
enum ResultCodeEnum { OK }
""",
        encoding="utf-8",
    )
    (dir_path / "src/main/resources/application.yml").write_text(
        "spring:\n  datasource:\n    password: Prod@123456\n    username: ${DB_USER}\n",
        encoding="utf-8",
    )


def self_test() -> int:
    required = [
        "sql-dollar",
        "select-star",
        "db-calc",
        "jdbc-arbitrary",
        "secret-literal",
        "print-stack",
        "log-concat",
        "log-json-object",
        "log-sensitive",
        "simple-date-format",
        "logger-factory",
        "autowired",
        "abstract-prefix",
        "boolean-is-field",
        "enum-suffix",
        "money-primitive",
        "money-equals",
        "money-new-double",
        "redis-keys",
        "redis-scan",
        "redis-flush",
        "redis-mq",
        "redis-getlock",
        "redis-big-op",
        "redis-no-ttl",
        "wildcard-query",
        "es-deep-page",
        "es-match-all",
        "es-all-index",
        "dubbo-no-timeout",
        "dubbo-url",
        "dubbo-in-controller",
        "controller-mapper",
        "tx-no-rollback",
        "tx-no-timeout",
        "tx-external-same-file",
    ]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        build_fixture(root)
        result = scan_root(root, None)
    found = {r["id"] for r in result["rules"]}
    missing = [rule for rule in required if rule not in found]
    commented = [
        s
        for r in result["rules"]
        if r["id"] == "select-star"
        for s in r["samples"]
        if "commented" in s["evidence"]
    ]
    secret_leaked = [
        s
        for r in result["rules"]
        if r["id"] == "secret-literal"
        for s in r["samples"]
        if "Prod@123456" in s["evidence"]
    ]
    if missing or commented or secret_leaked:
        print("SELF_TEST_FAIL")
        if missing:
            print("missing: " + ", ".join(missing))
        if commented:
            print("comment false positive")
        if secret_leaked:
            print("secret leaked into output")
        return 1
    print("SELF_TEST_OK rules=" + str(len(found)))
    return 0


def main(argv: list[str]) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(description="Scan a Java project for java-dev-standard red lines")
    parser.add_argument("--root", help="Project root to scan")
    parser.add_argument("--mode", choices=("full", "diff"), default="full")
    parser.add_argument("--json-out", help="Write the machine-readable result to this path")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    if not args.root:
        print("need --root or --self-test", file=sys.stderr)
        return 1
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 1
    only = None
    mode = args.mode
    if mode == "diff":
        only = git_changed(root)
        if only is None:
            print("diff mode unavailable (no git); scanned full tree", file=sys.stderr)
            mode = "full"
    result = scan_root(root, only)
    payload = {"project": root.name, "root": str(root), "mode": mode, **result}
    print_summary(root.name, mode, result)
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"json: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
