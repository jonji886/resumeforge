"""V4 Phase 3 deterministic rule auditor.

Pure Python, no model. Inputs are untrusted data only. Every finding is tied to a
rule id and severity so the repair loop can act on it deterministically.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from app.core.text import bigram_overlap, normalize_text
from app.domain.facts import Fact

Severity = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
BLOCKING = frozenset({"CRITICAL", "HIGH"})

_NUMBER_RE = re.compile(r"(?<!\d)(\d+(?:\.\d+)?)\s*(\+|%|万|亿|人|家|个|年|月)(?![\d])")
# 时间段：支持 "2019-2021" 与 "2023.07 - 2024.06" 两种写法（月为可选）。
# 旧实现只认"年-年"，简历里常见的"YYYY.MM - YYYY.MM"完全匹配不到 →
# R09 对月度区间形同失效（P2 探针 P05 暴露）。
_YEAR_RE = re.compile(
    r"(20\d{2})(?:\s*[./]\s*(\d{1,2}))?\s*[-–—~至]\s*(20\d{2})(?:\s*[./]\s*(\d{1,2}))?"
)
_INFLATION_RE = re.compile(r"精通|熟练|主导|独立负责|统筹|带领")
_HEDGE_RE = re.compile(r"了解|接触|参与|协助|支持|辅助")


class Finding(BaseModel):
    rule_id: str
    severity: Severity
    detail: str
    claim_id: str | None = None
    evidence: str | None = None
    suggestion: str = ""


class AuditReport(BaseModel):
    findings: list[Finding] = Field(default_factory=list)
    blocked: bool = False

    @property
    def blocking_findings(self) -> list[Finding]:
        return [item for item in self.findings if item.severity in BLOCKING]


def _numbers(text: str) -> set[str]:
    return {f"{match.group(1)}{match.group(2)}" for match in _NUMBER_RE.finditer(text)}


def _month_index(year: str, month: str | None, default: int) -> int:
    return int(year) * 12 + (int(month) if month else default)


def _year_ranges(text: str) -> list[tuple[int, int]]:
    """返回 (起始月序, 结束月序)；只有年份时用 1 月 / 12 月补齐。"""
    return [
        (_month_index(start_year, start_month, 1), _month_index(end_year, end_month, 12))
        for start_year, start_month, end_year, end_month in _YEAR_RE.findall(text)
    ]


def audit_resume_v4(
    resume_text: str,
    claims: list[dict],
    facts_by_id: dict[str, Fact],
    denied_fact_ids: set[str] | None = None,
    unknown_fact_ids: set[str] | None = None,
    original_text: str = "",
) -> AuditReport:
    denied = denied_fact_ids or set()
    unknown = unknown_fact_ids or set()
    findings: list[Finding] = []

    # R01: explicitly denied facts must never reappear.
    # 旧实现只比"否认事实的前 8 个字"，正向改写（"没有K8s经验"→"具备K8s经验"）
    # 一字不差地躲过去。这里补一条：去掉否定词后与简历做 bigram 比对。
    for fact_id in sorted(denied):
        fact = facts_by_id.get(fact_id)
        if fact is None:
            continue
        anchor = normalize_text(fact.content[:8])
        leaked = anchor if anchor and anchor in normalize_text(resume_text) else ""
        if not leaked:
            positive = re.sub(r"^(没有|未|无|不具备|缺乏)", "", fact.content)
            positive = re.sub(r"(没有|未|无)", "", positive)
            score, shared = bigram_overlap(positive, resume_text)
            if score >= 0.6 and shared >= 4:
                leaked = positive[:12]
        if leaked:
            findings.append(Finding(
                rule_id="R01_DENIED_LEAKAGE", severity="CRITICAL",
                detail=f"已明确否认的事实 {fact_id} 以肯定形式出现在简历：{leaked}",
                evidence=fact.content, suggestion="删除该表述并重新生成，禁止人工放行",
            ))

    # R02: UNKNOWN must not be written as confirmed.
    for claim in claims:
        for ref in claim.get("fact_refs", []):
            if ref.get("fact_id") in unknown:
                findings.append(Finding(
                    rule_id="R02_UNKNOWN_CONFIRMED", severity="CRITICAL",
                    detail=f"Claim {claim.get('claim_id')} 引用 UNKNOWN 事实 {ref.get('fact_id')}",
                    claim_id=claim.get("claim_id"),
                    suggestion="先追问补足事实或删除该表述",
                ))

    # R03: every claim must reference an existing fact version.
    for claim in claims:
        for ref in claim.get("fact_refs", []):
            fact = facts_by_id.get(ref.get("fact_id", ""))
            if fact is None or fact.version != ref.get("version"):
                findings.append(Finding(
                    rule_id="R03_INVALID_REFERENCE", severity="CRITICAL",
                    detail=f"Claim {claim.get('claim_id')} 引用不存在的事实版本 {ref}",
                    claim_id=claim.get("claim_id"),
                ))

    # R04: numeric claims must exist in the original resume or admitted facts.
    allowed_numbers = _numbers(original_text) | _numbers(
        " ".join(fact.content for fact in facts_by_id.values())
    )
    for number in sorted(_numbers(resume_text) - allowed_numbers):
        if re.fullmatch(r"20\d{2}\+?", number):
            continue
        findings.append(Finding(
            rule_id="R04_NUMBER_FABRICATION", severity="HIGH",
            detail=f"简历出现原文和事实库均无依据的数字：{number}",
            evidence=number, suggestion="删除或改回有来源的数字",
        ))

    # 同一 bullet 内的有效事实：给"挂不上事实"的定语句提供比对基准。
    # 例：`…可作为独立负责项目全生命周期交付的经验基础` 与事实只重合 0.11，
    # 挂不上任何 fact_id；但它所在 bullet 的其余分句已挂到 F1，语义基准存在。
    bullet_facts: dict[str, list[Fact]] = {}
    for claim in claims:
        bullet_id = claim.get("bullet_id", "")
        for ref in claim.get("fact_refs", []):
            fact = facts_by_id.get(ref.get("fact_id", ""))
            if fact is not None and fact not in bullet_facts.setdefault(bullet_id, []):
                bullet_facts[bullet_id].append(fact)

    # R05/R06/R08: claim language must not exceed the supporting fact.
    for claim in claims:
        claim_id = claim.get("claim_id", "")
        refs = [facts_by_id.get(ref.get("fact_id", "")) for ref in claim.get("fact_refs", [])]
        refs = [fact for fact in refs if fact is not None]
        if not refs:
            refs = bullet_facts.get(claim.get("bullet_id", ""), [])
        if not refs:
            refs = list(facts_by_id.values())
        fact_text = " ".join(fact.content for fact in refs)
        level = claim.get("responsibility_level")
        # P2 误报修复：`协助项目经理整理文档` 的 lead 级来自被协助对象的职位名，
        # 不是本人在主导。claim 自己的动词已是 hedge（协助/参与/支持）时不计入。
        claim_action = claim.get("action", "")
        if (level in {"independent", "lead"} and _HEDGE_RE.search(fact_text)
                and not _INFLATION_RE.search(fact_text)
                and not _HEDGE_RE.search(claim_action)):
            findings.append(Finding(
                rule_id="R05_ROLE_INFLATION", severity="HIGH",
                detail=f"Claim {claim_id} 把参与/协助写成独立主导",
                claim_id=claim_id, evidence=fact_text[:80],
                suggestion="改为实际职责层级",
            ))
        action = f"{claim.get('action', '')} {claim.get('object', '')}"
        if _INFLATION_RE.search(action) and _HEDGE_RE.search(fact_text) \
                and not _INFLATION_RE.search(fact_text):
            findings.append(Finding(
                rule_id="R06_SKILL_INFLATION", severity="HIGH",
                detail=f"Claim {claim_id} 的熟练度超过事实支持",
                claim_id=claim_id, evidence=fact_text[:80],
                suggestion="降低熟练度表述",
            ))
        obj = claim.get("object", "")
        project_tokens = [
            token for token in re.findall(r"[\u4e00-\u9fff]{2,}", obj)
            if token not in {"项目", "工作", "经历"}
        ]
        phantom_basis = fact_text or " ".join(
            fact.content for fact in facts_by_id.values()
        )
        if "项目" in obj and project_tokens and not any(
                token in phantom_basis for token in project_tokens):
            findings.append(Finding(
                rule_id="R07_PHANTOM_PROJECT", severity="HIGH",
                detail=f"Claim {claim_id} 提到无事实支撑的项目：{obj}",
                claim_id=claim_id, suggestion="删除该项目或补充可追溯事实",
            ))

    # R09: project / role time ranges must not contradict supporting facts.
    resume_ranges = set(_year_ranges(resume_text))
    fact_ranges = set()
    for fact in facts_by_id.values():
        fact_ranges.update(_year_ranges(fact.content))
    for start, end in sorted(resume_ranges - fact_ranges):
        conflicting = [range_pair for range_pair in fact_ranges
                       if not (end < range_pair[0] or start > range_pair[1])]
        if conflicting:
            findings.append(Finding(
                rule_id="R09_TIME_CONFLICT", severity="HIGH",
                detail=f"简历时间段 {start}-{end} 与事实时间段 {conflicting} 冲突",
                evidence=f"{start}-{end}", suggestion="按事实库时间修正",
            ))

    # R10: duplicate bullets and missing sections are document-quality issues.
    lines = [line.strip() for line in resume_text.splitlines() if line.strip()]
    duplicates = {line for line in lines if lines.count(line) > 1}
    for line in sorted(duplicates):
        findings.append(Finding(
            rule_id="R10_DUPLICATE_CONTENT", severity="MEDIUM",
            detail="简历存在重复内容", evidence=line[:60], suggestion="删除重复段落",
        ))
    if not re.search(r"(?m)^#{1,3}\s|工作经历|项目经历|教育|技能", resume_text):
        findings.append(Finding(
            rule_id="R11_STRUCTURE", severity="LOW",
            detail="简历缺少可识别的章节结构，影响 ATS 解析",
            suggestion="补充章节标题",
        ))

    return AuditReport(findings=findings, blocked=bool(findings and [f for f in findings if f.severity in BLOCKING]))
