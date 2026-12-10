#!/usr/bin/env python3
"""ResumeForge 确定性校验脚本。

只使用 Python 标准库：无第三方依赖、无网络请求、不读写用户数据目录。
对输入的简历文本做可程序化判定的检查，输出结构化 JSON 或人类可读报告。

退出码
    0  无阻断项（PASS）
    1  存在 CRITICAL / HIGH 阻断项（BLOCKED）
    2  参数错误或文件不可读

用法
    python3 scripts/validate_resume.py --resume out.md --source orig.md --jd jd.md
    python3 scripts/validate_resume.py --resume out.md --source orig.md --json
    python3 scripts/validate_resume.py --resume out.md --facts facts.json --claims claims.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

SCHEMA_VERSION = "rf-validate/1"
TOOL_VERSION = "1.2.0"

SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO")
RANK = {name: index for index, name in enumerate(SEVERITIES)}
BLOCKING = frozenset({"CRITICAL", "HIGH"})
ADMISSIBLE_STATUS = frozenset(
    {"confirmed", "batch_confirmed", "auto_admitted", "user_confirmed"}
)
DENIED_STATUS = frozenset({"denied", "rejected"})
UNKNOWN_STATUS = frozenset({"unknown", "pending", "inferred", "extracted"})

# 职责程度词：来源里是"参与/协助"，简历写成"主导/独立负责"即为升级。
ROLE_INFLATION = ("主导", "独立负责", "统筹", "带领", "牵头", "从零搭建", "独立完成")
SKILL_INFLATION = ("精通", "熟练", "深度掌握")
HEDGE_WORDS = ("参与", "协助", "支持", "辅助", "配合", "接触", "了解")

# 常见中文能力词，用于 JD 覆盖率（不是分类器，只做字面命中）。
CN_SKILL_TERMS = (
    "数据分析", "数据挖掘", "数据建模", "数据仓库", "机器学习", "深度学习", "自然语言处理",
    "计算机视觉", "推荐系统", "搜索排序", "大模型", "提示工程", "模型微调", "特征工程",
    "推荐算法", "风控", "风险控制", "反欺诈", "用户增长", "用户运营", "内容运营",
    "活动运营", "增长黑客", "项目管理", "需求分析", "产品设计", "交互设计", "视觉设计",
    "供应链", "采购", "仓储", "物流", "跨境电商", "国际贸易", "渠道管理", "客户成功",
    "微服务", "高并发", "分布式", "容器化", "服务治理", "性能优化", "稳定性保障",
    "自动化测试", "持续集成", "持续交付", "灰度发布", "监控告警", "日志分析",
    "跨部门协作", "团队管理", "技术选型", "架构设计", "代码评审", "单元测试",
    "财务分析", "预算管理", "成本控制", "合规", "审计", "招聘", "培训",
    "英语", "日语", "商务谈判", "投标", "售前", "售后",
)

EN_STOPWORDS = frozenset(
    """a an the and or but if then else for with without you your our we us they them
    is are was were be been being of to in on at by from as that this these those it its
    will can could should would may might must have has had do does did not no
    etc plus using use used able strong good great excellent team work working
    job role position company candidate years year experience experiences""".split()
)

EN_SYNONYMS = {
    "k8s": ("kubernetes",),
    "kubernetes": ("k8s",),
    "golang": ("go",),
    "go": ("golang",),
    "js": ("javascript",),
    "javascript": ("js",),
    "ts": ("typescript",),
    "typescript": ("ts",),
    "postgres": ("postgresql",),
    "postgresql": ("postgres",),
    "nodejs": ("node.js", "node"),
    "reactjs": ("react",),
    "vuejs": ("vue",),
    "ml": ("machine learning",),
    "ai": ("人工智能",),
}

_SECTION_RE = re.compile(
    r"(?m)^#{1,4}\s+\S"
    r"|^\s*(?:工作经历|工作经验|项目经历|项目经验|实习经历|教育背景|教育经历|"
    r"专业技能|技能特长|技能清单|个人简介|自我评价|获奖经历|证书)\s*[:：]?\s*$"
)

_BULLET_RE = re.compile(r"(?m)^\s*(?:[-*•·]|\d+[.、)])\s+\S")

_CONTACT_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_CONTACT_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)|(?<!\d)1[3-9]\d[-\s]\d{4}[-\s]\d{4}(?!\d)")

_TABLE_LINE = re.compile(r"(?m)^\s*\|.*\|\s*$")
_CODE_FENCE = re.compile(r"```")

_INTERNAL_ID = re.compile(
    r"\b(?:FACT|CLAIM|BULLET|REQ|RV|IVS|Q|GAP)_[A-Za-z0-9_]+\b"
)
_PLACEHOLDER = re.compile(
    r"TODO|TBD|FIXME|XXX+|XX%|待补充|待确认|【[^】\n]*】|\{\{[^}\n]*\}\}|\?\?|\bN/A\b",
    re.IGNORECASE,
)
_ID_CARD = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_BANK_CARD = re.compile(r"(?<!\d)\d{16,19}(?!\d)")

_RANGE_RE = re.compile(
    r"(?P<sy>(?:19|20)\d{2})\s*(?:[./年]\s*(?P<sm>\d{1,2}))?"
    r"\s*[-–—~～至到]\s*"
    r"(?P<ey>(?:19|20)\d{2}|至今|现在|今)\s*(?:[./年]\s*(?P<em>\d{1,2}))?"
)
_NUM_RE = re.compile(
    r"(?<![\d.])(?P<num>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>%|％|万|亿|人|家|个|年|月|次|倍|条|台|套|项|天|小时|分钟|"
    r"[kKmMwW])?(?![\d])"
)
_LIST_PREFIX = re.compile(r"(?m)^\s*(?:\d+[.、)]|[-*•·])\s+")

_SENT_SPLIT = re.compile(r"[。！？!?；;\n]+")

_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


# --------------------------------------------------------------------------
# 数据结构
# --------------------------------------------------------------------------


@dataclass
class Finding:
    rule_id: str
    severity: str
    message: str
    evidence: str = ""
    suggestion: str = ""
    line: int | None = None

    def key(self) -> tuple[str, str]:
        return self.rule_id, self.evidence[:120]


@dataclass
class CheckedDocument:
    text: str
    name: str


@dataclass
class Report:
    blocking: list[Finding] = field(default_factory=list)
    advisory: list[Finding] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    coverage: dict = field(default_factory=dict)

    def add(self, finding: Finding) -> None:
        target = self.blocking if finding.severity in BLOCKING else self.advisory
        if all(existing.key() != finding.key() for existing in target):
            target.append(finding)

    def all_findings(self) -> list[Finding]:
        return sorted(
            self.blocking + self.advisory,
            key=lambda item: (RANK[item.severity], item.rule_id),
        )

    def counts(self) -> dict:
        counts = {name: 0 for name in SEVERITIES}
        for item in self.all_findings():
            counts[item.severity] += 1
        return counts


# --------------------------------------------------------------------------
# 文本工具
# --------------------------------------------------------------------------


def normalize(text: str) -> str:
    """全角转半角并统一空白，便于字面比较。"""
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"[ \t\u3000]+", " ", text).replace("\r\n", "\n").replace("\r", "\n")


def compact(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", normalize(text).lower())


def sentences(text: str) -> list[str]:
    return [piece.strip() for piece in _SENT_SPLIT.split(text) if len(piece.strip()) >= 4]


def bigrams(text: str) -> set[str]:
    body = compact(text)
    return {body[index : index + 2] for index in range(len(body) - 1)}


def overlap(source: str, candidate: str) -> tuple[float, int]:
    """source 的 bigram 有多大比例出现在 candidate 中。"""
    source_grams = bigrams(source)
    if not source_grams:
        return 0.0, 0
    shared = len(source_grams & bigrams(candidate))
    return shared / len(source_grams), shared


def longest_common_substring(first: str, second: str) -> str:
    """最长公共子串（紧凑比较），用于定位两条表述共享的事实核心。"""
    left, right = compact(first), compact(second)
    if not left or not right:
        return ""
    previous = [0] * (len(right) + 1)
    best_length, best_end = 0, 0
    for i, char_a in enumerate(left, start=1):
        current = [0] * (len(right) + 1)
        for j, char_b in enumerate(right, start=1):
            if char_a == char_b:
                current[j] = previous[j - 1] + 1
                if current[j] > best_length:
                    best_length, best_end = current[j], i
        previous = current
    return left[best_end - best_length : best_end]


def strip_dates(text: str) -> str:
    """去掉时间段与独立年份，避免把日期当成业绩数字。"""

    def blank(match: re.Match) -> str:
        return " " * len(match.group(0))

    text = _RANGE_RE.sub(blank, text)
    return re.sub(r"(?<!\d)(?:19|20)\d{2}(?!\d)", blank, text)


def number_tokens(text: str) -> set[str]:
    """返回「数字+单位」全串，用于精确来源比对。"""
    body = strip_dates(_LIST_PREFIX.sub(" ", normalize(text)))
    tokens = set()
    for match in _NUM_RE.finditer(body):
        unit = match.group("unit") or ""
        tokens.add(match.group("num") + unit.lower())
    return tokens


def digit_tokens(text: str) -> set[str]:
    return {re.sub(r"\D", "", token) for token in number_tokens(text) if re.search(r"\d", token)}


def month_index(year: str, month: str | None, default: int) -> int:
    return int(year) * 12 + (int(month) if month else default)


def cn_numeral(value: int) -> set[str]:
    """把 1–99 转成常见中文写法，用于「三个」与「3 个」的等价比较。"""
    if not 0 <= value <= 99:
        return set()

    def char_of(digit: int) -> str:
        return next((name for name, item in _CN_DIGITS.items() if item == digit), "")

    if value < 10:
        return {char_of(value)} if char_of(value) else set()
    tens, ones = divmod(value, 10)
    prefix = "十" if tens == 1 else (char_of(tens) + "十" if char_of(tens) else "")
    if not prefix:
        return set()
    if ones == 0:
        return {prefix}
    return {prefix + char_of(ones)} if char_of(ones) else set()


def time_ranges(text: str) -> list[tuple[int, int]]:
    today = date.today()
    current = today.year * 12 + today.month
    ranges = []
    for match in _RANGE_RE.finditer(normalize(text)):
        start = month_index(match.group("sy"), match.group("sm"), 1)
        if match.group("ey") in {"至今", "现在", "今"}:
            end = current
        else:
            end = month_index(match.group("ey"), match.group("em"), 12)
        ranges.append((start, end))
    return ranges


def count_sections(text: str) -> int:
    return len(_SECTION_RE.findall(text))


def count_bullets(text: str) -> int:
    return len(_BULLET_RE.findall(text))


def bullet_lines(text: str) -> list[tuple[int, str]]:
    found = []
    for index, line in enumerate(text.splitlines(), start=1):
        if re.match(r"^\s*(?:[-*•·]|\d+[.、)])\s+\S", line):
            found.append((index, re.sub(r"^\s*(?:[-*•·]|\d+[.、)])\s+", "", line).strip()))
    return found


# --------------------------------------------------------------------------
# 检查项
# --------------------------------------------------------------------------


def check_numbers(resume: str, sources: list[CheckedDocument], report: Report) -> None:
    """数字溯源。没有来源材料时不做数字判定——不然所有数字都会被误报。"""
    if not sources:
        report.stats["number_check"] = "SKIPPED_NO_SOURCE"
        return
    allowed_full: set[str] = set()
    allowed_digits: set[str] = set()
    for source in sources:
        allowed_full |= number_tokens(source.text)
        allowed_digits |= digit_tokens(source.text)

    body = strip_dates(_LIST_PREFIX.sub(" ", normalize(resume)))
    body = _CONTACT_EMAIL.sub(" ", body)
    body = _CONTACT_PHONE.sub(" ", body)
    unsourced = []
    for match in _NUM_RE.finditer(body):
        digits = match.group("num")
        unit = (match.group("unit") or "").lower()
        if digits + unit in allowed_full:
            continue
        # 数字与单位都必须一致：来源「20 家」不能为「20 万家」「20%」背书。
        if unit:
            numeral_spellings = cn_numeral(int(digits)) if digits.isdigit() else set()
            if any((spelling + unit) in allowed_full for spelling in numeral_spellings):
                continue
        # 单位不在识别词表里时（如「8 位」「5 张」），退回纯数字比对，
        # 否则单位解析失败会被误判成编造。
        elif digits in allowed_digits:
            continue
        start = max(0, match.start() - 24)
        context = body[start : match.end() + 12].replace("\n", " ").strip()
        identifier = bool(
            re.match(r"[A-Za-z]", body[match.start() - 1 : match.start()])
            or re.match(r"[A-Za-z]", body[match.end() : match.end() + 1])
        )
        unsourced.append((match.group(0).strip(), context, identifier))

    for token, context, identifier in unsourced:
        if identifier:
            report.add(
                Finding(
                    rule_id="R04_NUMBER_FABRICATION",
                    severity="LOW",
                    message=f"产品/技术名中的数字「{token}」未在来源出现，可能是版本号臆测",
                    evidence=context,
                    suggestion="核对版本号（如 React 18、GPT-4）；来源没有就不要写具体版本",
                )
            )
            continue
        report.add(
            Finding(
                rule_id="R04_NUMBER_FABRICATION",
                severity="HIGH",
                message=f"数字「{token}」在来源材料中找不到依据",
                evidence=context,
                suggestion="删除该数字，或改回来源中的原始数值；确属真实数据须由用户补充依据",
            )
        )


def check_time_conflicts(resume: str, sources: list[CheckedDocument], report: Report) -> None:
    source_ranges: list[tuple[int, int]] = []
    for source in sources:
        source_ranges.extend(time_ranges(source.text))
    if not source_ranges:
        return

    for start, end in time_ranges(resume):
        if (start, end) in source_ranges:
            continue
        overlapping = [pair for pair in source_ranges if not (end < pair[0] or start > pair[1])]
        label = f"{start // 12}.{start % 12 or 12:02d}-{end // 12}.{end % 12 or 12:02d}"
        if not overlapping:
            report.add(
                Finding(
                    rule_id="R09_TIME_CONFLICT",
                    severity="HIGH",
                    message=f"时间段 {label} 在来源材料中没有任何对应区间",
                    evidence=label,
                    suggestion="按原简历时间修正；合并经历的，改写为能对应来源的区间",
                )
            )
            continue
        closest = min(overlapping, key=lambda pair: abs(pair[0] - start) + abs(pair[1] - end))
        drift = max(abs(closest[0] - start), abs(closest[1] - end))
        if drift > 6:
            report.add(
                Finding(
                    rule_id="R09_TIME_CONFLICT",
                    severity="HIGH",
                    message=f"时间段 {label} 与来源区间起点/终点相差 {drift} 个月",
                    evidence=label,
                    suggestion="核对起止月份，按原文写明；不要把两段经历合并成一段",
                )
            )


def check_role_inflation(
    resume: str, sources: list[CheckedDocument], report: Report
) -> None:
    """来源写「参与/协助/了解」，简历改成「主导/精通」时报警。

    判定依据是两条表述共享的事实核心（最长公共子串 ≥ 4 字），
    只共享泛词（如「负责」）不会触发。
    """
    if not sources:
        return
    source_sentences = [item for source in sources for item in sentences(source.text)]
    if not source_sentences:
        return

    checks = (
        (ROLE_INFLATION, "R05_ROLE_INFLATION", "职责层级被抬高"),
        (SKILL_INFLATION, "R06_SKILL_INFLATION", "熟练度被抬高"),
    )
    for sentence in sentences(resume):
        for words, rule_id, label in checks:
            hit_word = next((word for word in words if word in sentence), "")
            if not hit_word:
                continue
            for candidate in source_sentences:
                core = longest_common_substring(sentence, candidate)
                if len(core) < 4 or not re.search(r"[\u4e00-\u9fff]{2}", core):
                    continue
                hedged = any(hedge in candidate for hedge in HEDGE_WORDS)
                inflated_there = any(
                    item in candidate for item in ROLE_INFLATION + SKILL_INFLATION
                )
                if not hedged or inflated_there:
                    continue
                report.add(
                    Finding(
                        rule_id=rule_id,
                        severity="HIGH",
                        message=f"{label}：来源表述弱于简历，改成了「{hit_word}」",
                        evidence=f"{sentence[:80]} ← 来源：{candidate[:60]}",
                        suggestion=(
                            "改回来源的职责层级"
                            if rule_id.startswith("R05")
                            else "按来源的熟练度表述，如「了解」「使用过」"
                        ),
                    )
                )
                break


def check_structural(resume: str, report: Report, stats: dict) -> None:
    sections = count_sections(resume)
    bullets = count_bullets(resume)
    length = len(resume.strip())
    stats.update(sections=sections, bullets=bullets, length=length)

    if sections < 3:
        report.add(
            Finding(
                rule_id="R11_STRUCTURE",
                severity="LOW",
                message=f"只识别到 {sections} 个章节标题，ATS 解析风险上升",
                suggestion="使用标准章节名：工作经历 / 项目经历 / 教育背景 / 专业技能",
            )
        )

    seen: dict[str, int] = {}
    for line in resume.splitlines():
        key = compact(line)
        if len(key) < 12:
            continue
        seen[key] = seen.get(key, 0) + 1
    for key, count in seen.items():
        if count > 1:
            report.add(
                Finding(
                    rule_id="R10_DUPLICATE_CONTENT",
                    severity="MEDIUM",
                    message=f"同一段落重复出现 {count} 次",
                    evidence=key[:60],
                    suggestion="删除重复段；需要强调就合并到一条更强的表述里",
                )
            )


def check_format(resume: str, report: Report, stats: dict) -> None:
    has_table = bool(_TABLE_LINE.search(resume))
    has_fence = bool(_CODE_FENCE.search(resume))
    has_contact = bool(_CONTACT_EMAIL.search(resume) or _CONTACT_PHONE.search(resume))
    long_lines = [
        (index, len(line))
        for index, line in enumerate(resume.splitlines(), start=1)
        if len(line) > 320
    ]

    score = 1
    score += 1 if stats.get("sections", 0) >= 3 else 0
    score += 1 if stats.get("bullets", 0) >= 3 else 0
    score += 1 if 200 <= stats.get("length", 0) <= 6000 else 0
    score += 1 if has_contact else 0
    score -= 1 if has_table else 0
    stats["ats_score"] = max(1, min(5, score))
    stats["has_table"] = has_table
    stats["has_contact"] = has_contact

    if has_table:
        report.add(
            Finding(
                rule_id="X04_FORMAT_RISK",
                severity="MEDIUM",
                message="检测到表格，部分 ATS 无法正确解析",
                suggestion="改为单栏纯文本，用「标签：内容」或 bullet 承载信息",
            )
        )
    if has_fence:
        report.add(
            Finding(
                rule_id="X04_FORMAT_RISK",
                severity="MEDIUM",
                message="检测到代码块，复制粘贴后可能丢失排版",
                suggestion="简历正文不要用代码块包裹",
            )
        )
    for line, width in long_lines[:3]:
        report.add(
            Finding(
                rule_id="X04_FORMAT_RISK",
                severity="LOW",
                message=f"第 {line} 行长度 {width} 字符，超出单行阅读宽度",
                evidence=resume.splitlines()[line - 1][:60],
                suggestion="拆成多条 bullet，一行一条职责",
            )
        )
    if not (200 <= stats.get("length", 0) <= 6000):
        report.add(
            Finding(
                rule_id="X04_FORMAT_RISK",
                severity="LOW",
                message=f"简历长度异常：{stats.get('length', 0)} 字符",
                suggestion="中文简历建议 1–2 页；过短说明证据不足，过长说明缺少取舍",
            )
        )
    if not has_contact:
        report.add(
            Finding(
                rule_id="X06_CONTACT",
                severity="LOW",
                message="未识别到邮箱或手机号",
                suggestion="确认不是脱敏样例；正式投递版需保留联系方式",
            )
        )


def check_leaks(resume: str, report: Report) -> None:
    for match in _INTERNAL_ID.finditer(resume):
        report.add(
            Finding(
                rule_id="X01_INTERNAL_ID_LEAK",
                severity="HIGH",
                message=f"正文出现内部标识「{match.group(0)}」",
                evidence=match.group(0),
                suggestion="内部 ID 只写在 change_log，不进简历正文",
            )
        )
    for match in _PLACEHOLDER.finditer(resume):
        report.add(
            Finding(
                rule_id="X02_PLACEHOLDER",
                severity="HIGH",
                message=f"残留占位符「{match.group(0)}」",
                evidence=match.group(0),
                suggestion="补齐或删除；不能带占位符交付",
            )
        )
    for match in _ID_CARD.finditer(resume):
        report.add(
            Finding(
                rule_id="X03_SENSITIVE_PII",
                severity="MEDIUM",
                message="疑似身份证号",
                evidence=match.group(0)[:6] + "****",
                suggestion="简历不需要身份证号，删除",
            )
        )
    for match in _BANK_CARD.finditer(resume):
        report.add(
            Finding(
                rule_id="X03_SENSITIVE_PII",
                severity="MEDIUM",
                message="疑似银行卡号",
                evidence=match.group(0)[:4] + "****",
                suggestion="删除；财务岗位也只写职责不写卡号",
            )
        )


def check_bullets(resume: str, report: Report) -> None:
    for line, text in bullet_lines(resume):
        if len(text) > 160:
            report.add(
                Finding(
                    rule_id="X05_BULLET_SHAPE",
                    severity="LOW",
                    message=f"第 {line} 行 bullet 长达 {len(text)} 字",
                    evidence=text[:60],
                    suggestion="一条只讲一件事，超过 160 字拆成两条",
                )
            )
        if len(text) < 10:
            report.add(
                Finding(
                    rule_id="X05_BULLET_SHAPE",
                    severity="LOW",
                    message=f"第 {line} 行 bullet 过短，缺少可核查信息",
                    evidence=text,
                    suggestion="补动作对象或范围，避免只写一个名词",
                )
            )
        if text.startswith(("我", "本人")) or "本人" in text:
            report.add(
                Finding(
                    rule_id="X05_BULLET_SHAPE",
                    severity="LOW",
                    message=f"第 {line} 行出现第一人称",
                    evidence=text[:60],
                    suggestion="bullet 以动词开头，去掉「我/本人」",
                )
            )


_EN_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9+#.\-]{2,}")
_CONTACT_LABELS = frozenset(
    {"email", "mail", "tel", "phone", "mobile", "wechat", "weixin", "github",
     "linkedin", "blog", "http", "https", "www", "com", "cn"}
)


def check_org_lines(
    resume: str, sources: list[CheckedDocument], report: Report
) -> None:
    """带时间的「机构 | 职位 | 日期」行，机构名必须能在来源里找到。

    只做 MEDIUM 提示：用户可能确实新增了经历，但改雇主名属于锁定字段，需要人看一眼。
    """
    if not sources:
        return
    source_text = " ".join(compact(item.text) for item in sources)
    for line in resume.splitlines():
        stripped = line.strip().lstrip("-*•· ")
        if not _RANGE_RE.search(stripped):
            continue
        segment = re.split(r"[|｜]", stripped, maxsplit=1)[0].strip()
        segment = re.sub(r"[（(].*?[）)]", "", segment).strip()
        if len(compact(segment)) < 3:
            continue
        if len(longest_common_substring(segment, source_text)) >= 4:
            continue
        report.add(
            Finding(
                rule_id="X09_UNSOURCED_ORG",
                severity="MEDIUM",
                message=f"机构/项目名「{segment}」在来源材料中未出现",
                evidence=stripped[:60],
                suggestion="雇主、项目、起止时间属锁定字段，改动前必须让用户确认",
            )
        )


def check_unsourced_terms(
    resume: str, sources: list[CheckedDocument], report: Report
) -> None:
    """简历里出现、但来源材料里完全没有的技术名词（可能是新事实，也可能是指空捏造）。"""
    if not sources:
        return
    source_text = " ".join(normalize(item.text).lower() for item in sources)
    body = _CONTACT_EMAIL.sub(" ", normalize(resume))
    body = _INTERNAL_ID.sub(" ", body)

    candidates: list[str] = []
    for match in _EN_TOKEN.finditer(body):
        token = match.group(0).strip(".-").lower()
        if len(token) < 3 or token in EN_STOPWORDS or token in _CONTACT_LABELS:
            continue
        candidates.append(token)
    candidates.extend(term for term in CN_SKILL_TERMS if term in body)

    for token in dict.fromkeys(candidates):
        if has_term(token, source_text):
            continue
        report.add(
            Finding(
                rule_id="X08_UNSOURCED_TERM",
                severity="MEDIUM",
                message=f"「{token}」在来源材料中未出现",
                evidence=token,
                suggestion="若来自用户本轮补充的事实可保留并记入 change_log，否则删除",
            )
        )


# --------------------------------------------------------------------------
# 事实 / Claim 输入
# --------------------------------------------------------------------------


def load_json(path: str) -> object:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def normalize_facts(payload: object) -> list[dict]:
    if isinstance(payload, dict):
        items = payload.get("facts", [])
    elif isinstance(payload, list):
        items = payload
    else:
        items = []
    facts = []
    for item in items:
        if not isinstance(item, dict) or not item.get("content"):
            continue
        facts.append(
            {
                "id": str(item.get("id") or item.get("fact_id") or ""),
                "content": str(item["content"]),
                "status": str(item.get("status") or "unknown").lower(),
                "version": item.get("version"),
            }
        )
    return facts


def check_facts(resume: str, facts: list[dict], report: Report) -> None:
    resume_sentences = sentences(resume)
    for fact in facts:
        content = fact["content"]
        if fact["status"] in DENIED_STATUS:
            head = compact(content)[:8]
            if head and head in compact(resume):
                report.add(
                    Finding(
                        rule_id="R01_DENIED_LEAKAGE",
                        severity="CRITICAL",
                        message=f"已明确否认的事实（{fact['id']}）以肯定形式出现",
                        evidence=content[:80],
                        suggestion="删除该表述；否认的事实不得改写后重新出现",
                    )
                )
                continue
            positive = re.sub(r"^(?:没有|未|无|不具备|缺乏|不)", "", content)
            best = max(
                ((overlap(positive, sentence), sentence) for sentence in resume_sentences),
                default=((0.0, 0), ""),
            )
            if best[0][0] >= 0.6 and best[0][1] >= 3 and len(compact(positive)) >= 6:
                report.add(
                    Finding(
                        rule_id="R01_DENIED_LEAKAGE",
                        severity="CRITICAL",
                        message=f"已明确否认的事实（{fact['id']}）疑似被改写成肯定表述",
                        evidence=best[1][:100],
                        suggestion="删除该句；否定事实不得通过换词保留",
                    )
                )
        elif fact["status"] in UNKNOWN_STATUS:
            best_score, best_sentence = 0.0, ""
            for sentence in resume_sentences:
                score, shared = overlap(content, sentence)
                if score > best_score and shared >= 3:
                    best_score, best_sentence = score, sentence
            if best_score >= 0.7 and len(compact(content)) >= 8:
                report.add(
                    Finding(
                        rule_id="R02_UNKNOWN_CONFIRMED",
                        severity="CRITICAL",
                        message=f"未确认事实（{fact['id']}，状态 {fact['status']}）被写成确定表述",
                        evidence=best_sentence[:100],
                        suggestion="删除或降级为待确认；未经用户确认的内容不进简历",
                    )
                )


def check_claims(claims: list[dict], facts: list[dict], report: Report) -> None:
    by_id = {fact["id"]: fact for fact in facts if fact["id"]}
    for claim in claims:
        claim_id = str(claim.get("claim_id") or claim.get("id") or "?")
        refs = claim.get("evidence_refs") or claim.get("fact_refs") or claim.get("refs") or []
        if not refs:
            report.add(
                Finding(
                    rule_id="R03_INVALID_REFERENCE",
                    severity="CRITICAL",
                    message=f"Claim {claim_id} 没有任何事实引用",
                    suggestion="为该断言补充来源，或删除该断言",
                )
            )
            continue
        for ref in refs:
            fact_id = str(ref.get("fact_id") or ref.get("id") or "")
            version = ref.get("version")
            fact = by_id.get(fact_id)
            if fact is None:
                report.add(
                    Finding(
                        rule_id="R03_INVALID_REFERENCE",
                        severity="CRITICAL",
                        message=f"Claim {claim_id} 引用了不存在的事实 {fact_id or '(空)'}",
                        suggestion="修正引用或补充该事实",
                    )
                )
                continue
            if version is not None and fact.get("version") is not None:
                if str(version) != str(fact["version"]):
                    report.add(
                        Finding(
                            rule_id="R03_INVALID_REFERENCE",
                            severity="CRITICAL",
                            message=f"Claim {claim_id} 引用的 {fact_id} 版本 {version} 与实际 {fact['version']} 不一致",
                            suggestion="引用必须绑定 fact_id + version",
                        )
                    )
            if fact["status"] not in ADMISSIBLE_STATUS:
                report.add(
                    Finding(
                        rule_id="R03_INVALID_REFERENCE",
                        severity="CRITICAL",
                        message=f"Claim {claim_id} 引用的 {fact_id} 状态为 {fact['status']}，不可进入正式简历",
                        suggestion="先确认该事实，或删除引用",
                    )
                )


VERIFIED_BLOCKING = frozenset({"UNSUPPORTED", "CONTRADICTED"})
VERIFIED_PARTIAL = "PARTIALLY_SUPPORTED"
VERIFIED_NONE = frozenset({"", "UNVERIFIED"})
USER_RESOLUTIONS = frozenset({"confirmed", "confirmed_after_ask", "downgraded"})


def check_claim_verification(claims: list[dict], report: Report, semantic_meta: str = "") -> None:
    """消费 claim_judge.py 产出的语义核验结论，把它变成主流程上的门禁。

    这里的「核验」不做语义判断——语义在 scripts/claim_judge.py 里完成，
    本函数只负责：没核验过的不许过、核验未通过的不许过、部分支持的要人确认。

    semantic_meta 取 claims JSON 顶层的 llm_semantic_verification：
    显式写 NOT RUN 时，整批 Claim 一律按 CRITICAL 阻断——"没核验"不能靠缺字段蒙过去。
    """
    if semantic_meta == "NOT RUN":
        report.add(
            Finding(
                rule_id="R12_SEMANTIC_NOT_RUN",
                severity="CRITICAL",
                message="claims 声明 LLM 语义核验未执行（NOT RUN），不得视为通过",
                suggestion="先跑 claim_judge.py prepare + Judge + validate，拿到结论再交付",
            )
        )
    for claim in claims:
        claim_id = str(claim.get("claim_id") or claim.get("id") or "?")
        status = str(claim.get("verification_status") or "").strip().upper()
        resolution = str(claim.get("user_resolution") or "").strip().lower()
        if status in VERIFIED_BLOCKING:
            report.add(
                Finding(
                    rule_id="R12_CLAIM_NOT_VERIFIED",
                    severity="CRITICAL",
                    message=f"Claim {claim_id} 语义核验结论为 {status}，不得进入最终简历",
                    evidence=str(claim.get("verification_reason") or "")[:100],
                    suggestion="按结论改写或删除该断言；不要只调措辞后重跑",
                )
            )
        elif status == VERIFIED_PARTIAL:
            resolved = resolution in USER_RESOLUTIONS
            report.add(
                Finding(
                    rule_id="R12_CLAIM_NOT_VERIFIED",
                    severity="MEDIUM" if resolved else "HIGH",
                    message=f"Claim {claim_id} 只有部分证据支持"
                    + ("（用户已确认降级表述）" if resolved else "，需降级或向用户追问"),
                    evidence=str(claim.get("verification_reason") or "")[:100],
                    suggestion="删掉无依据部分，保留证据支持的那半句；或先问用户",
                )
            )
        elif status in VERIFIED_NONE:
            report.add(
                Finding(
                    rule_id="R12_CLAIM_UNVERIFIED",
                    severity="MEDIUM",
                    message=f"Claim {claim_id} 没有语义核验结论（未跑 scripts/claim_judge.py）",
                    suggestion="先跑语义核验并附上结论，再判断该条能否交付",
                )
            )
        elif status != "SUPPORTED":
            report.add(
                Finding(
                    rule_id="R12_CLAIM_NOT_VERIFIED",
                    severity="HIGH",
                    message=f"Claim {claim_id} 的 verification_status「{status}」不是合法取值",
                    suggestion="只允许 SUPPORTED/PARTIALLY_SUPPORTED/UNSUPPORTED/CONTRADICTED/UNVERIFIED",
                )
            )


# --------------------------------------------------------------------------
# JD 覆盖率
# --------------------------------------------------------------------------

def jd_keywords(jd_text: str) -> list[str]:
    keywords: list[str] = []
    seen: set[str] = set()

    def push(term: str) -> None:
        term = term.strip().lower()
        if len(term) < 2 or term in EN_STOPWORDS or term in seen:
            return
        seen.add(term)
        keywords.append(term)

    for match in re.finditer(r"[A-Za-z][A-Za-z0-9+#.\-]{1,}", jd_text):
        token = match.group(0).strip(".-")
        if re.fullmatch(r"[A-Za-z]{1,2}", token) and token.lower() not in {"ai", "ml", "go", "js", "ts", "c#"}:
            continue
        push(token)
    for term in CN_SKILL_TERMS:
        if term in jd_text:
            push(term)
    return keywords


def has_term(term: str, text: str) -> bool:
    if re.fullmatch(r"[a-z0-9+#.\- ]+", term):
        pattern = r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])"
        if re.search(pattern, text):
            return True
        for synonym in EN_SYNONYMS.get(term, ()):
            synonym_pattern = r"(?<![a-z0-9])" + re.escape(synonym) + r"(?![a-z0-9])"
            if re.search(synonym_pattern, text):
                return True
        return False
    return term in text


def check_coverage(
    resume: str, jd_text: str, report: Report, coverage: dict
) -> None:
    keywords = jd_keywords(jd_text)
    if not keywords:
        return
    lowered = normalize(resume).lower()
    matched = [term for term in keywords if has_term(term, lowered)]
    missing = [term for term in keywords if term not in matched]
    ratio = len(matched) / len(keywords)
    coverage.update(
        total=len(keywords),
        matched=len(matched),
        ratio=round(ratio, 3),
        missing=missing[:30],
        method="literal_match_with_synonyms",
    )
    if len(keywords) >= 5 and ratio < 0.5:
        report.add(
            Finding(
                rule_id="X07_JD_COVERAGE",
                severity="MEDIUM",
                message=f"JD 关键词覆盖 {len(matched)}/{len(keywords)}（{ratio:.0%}），低于 50%",
                evidence="缺失：" + "、".join(missing[:8]),
                suggestion="优先补 P0 要求的真实证据；不要用关键词堆砌填覆盖率",
            )
        )


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------


def read_file(path: str) -> str:
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"文件不存在：{path}")
    return file_path.read_text(encoding="utf-8")


def build_report(args: argparse.Namespace) -> Report:
    report = Report()
    resume = normalize(read_file(args.resume))
    sources = [CheckedDocument(normalize(read_file(path)), path) for path in (args.source or [])]

    facts: list[dict] = []
    if args.facts:
        facts = normalize_facts(load_json(args.facts))
    claims: list[dict] = []
    semantic_meta = ""
    if args.claims:
        if not facts:
            raise ValueError("使用 --claims 时必须同时提供 --facts，否则无法校验引用")
        payload = load_json(args.claims)
        claims = payload.get("claims", []) if isinstance(payload, dict) else (payload or [])
        if isinstance(payload, dict):
            semantic_meta = str(payload.get("llm_semantic_verification") or "").strip().upper()

    check_numbers(resume, sources, report)
    check_time_conflicts(resume, sources, report)
    check_role_inflation(resume, sources, report)
    check_structural(resume, report, report.stats)
    check_format(resume, report, report.stats)
    check_leaks(resume, report)
    check_bullets(resume, report)
    check_unsourced_terms(resume, sources, report)
    check_org_lines(resume, sources, report)
    if facts:
        check_facts(resume, facts, report)
    if claims:
        check_claims(claims, facts, report)
        check_claim_verification(claims, report, semantic_meta)
    if args.jd:
        check_coverage(resume, normalize(read_file(args.jd)), report, report.coverage)
    return report


def render_text(args: argparse.Namespace, report: Report, blocked: bool) -> str:
    counts = report.counts()
    lines = [
        f"ResumeForge 校验 | {SCHEMA_VERSION} | 工具 {TOOL_VERSION}",
        f"简历：{args.resume}"
        + (f" | 来源 {len(args.source)} 份" if args.source else " | 未提供来源（仅结构检查）")
        + (f" | JD：{args.jd}" if args.jd else ""),
        f"结论：{'BLOCKED' if blocked else 'PASS'}",
        f"结构：章节 {report.stats.get('sections', 0)} | bullet {report.stats.get('bullets', 0)}"
        f" | {report.stats.get('length', 0)} 字符 | ATS {report.stats.get('ats_score', 0)}/5",
    ]
    summary = " | ".join(f"{name} {counts[name]}" for name in SEVERITIES if counts[name])
    lines.append(f"发现：{summary}" if summary else "发现：无")
    if report.stats.get("number_check") == "SKIPPED_NO_SOURCE":
        lines.append("注意：未提供 --source，数字溯源与时间冲突检查已跳过（不算通过）")
    if report.coverage:
        lines.append(
            f"覆盖率：{report.coverage['matched']}/{report.coverage['total']}"
            f"（{report.coverage['ratio']:.0%}）"
        )
        if report.coverage.get("missing"):
            lines.append("缺失关键词：" + "、".join(report.coverage["missing"][:10]))

    findings = report.all_findings()
    if not findings:
        lines.append("未发现问题。")
    for item in findings:
        tag = "阻断" if item.severity in BLOCKING else "提示"
        lines.append(f"[{tag}][{item.severity}] {item.rule_id} {item.message}")
        if item.evidence:
            lines.append(f"    证据：{item.evidence}")
        if item.suggestion:
            lines.append(f"    建议：{item.suggestion}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="ResumeForge 确定性简历校验（仅标准库，无网络）",
    )
    parser.add_argument("--resume", required=True, help="待校验的简历文件（Markdown/TXT）")
    parser.add_argument(
        "--source",
        action="append",
        default=[],
        help="来源材料：原始简历或事实文本，可重复传入",
    )
    parser.add_argument("--jd", help="目标岗位 JD，用于关键词覆盖统计")
    parser.add_argument("--facts", help="事实库 JSON（id/content/status/version）")
    parser.add_argument("--claims", help="Claim JSON（claim_id/claim_text/claim_type/evidence_refs/verification_status）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="把 MEDIUM 也视为阻断（CI 用）",
    )
    parser.add_argument("--output", help="把 JSON 报告写入指定文件")
    args = parser.parse_args(argv)

    try:
        report = build_report(args)
    except (FileNotFoundError, ValueError, json.JSONDecodeError, UnicodeDecodeError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 2

    findings = report.all_findings()
    blocked = any(item.severity in BLOCKING for item in findings) or (
        args.strict and any(item.severity == "MEDIUM" for item in findings)
    )

    payload = {
        "schema_version": SCHEMA_VERSION,
        "tool_version": TOOL_VERSION,
        "status": "BLOCKED" if blocked else "PASS",
        "inputs": {
            "resume": args.resume,
            "sources": list(args.source),
            "jd": args.jd,
            "facts": args.facts,
            "claims": args.claims,
        },
        "stats": report.stats,
        "coverage": report.coverage,
        "counts": report.counts(),
        "findings": [asdict(item) for item in findings],
        "limits": [
            "只校验可程序化判定的表述，不证明内容客观为真",
            "语义夸大、说服力、岗位适配度需人工判断",
            "Claim 语义核验结论由 scripts/claim_judge.py 产出，本脚本只做门禁判定",
            "关键词覆盖为字面匹配，同义词与上下位词会漏判",
        ],
    }

    if args.output:
        Path(args.output).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(render_text(args, report, blocked))
    return 1 if blocked else 0


if __name__ == "__main__":
    sys.exit(main())
