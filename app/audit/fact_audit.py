"""Fact Audit 确定性层（F7.2，Python，每轮全量执行 C9）。

检查对象是 Claim → Fact 引用关系：
- Fact ID / Version 是否存在，且与简历版本 used_fact_versions 一致；
- 事实状态是否允许进入正式简历（C2：rejected / pending / inferred / extracted 一律阻断）；
- Claim 中的每个数字是否在其引用事实的 content 或 source_text 中出现（数字必须有来源）；
- Bullet 中的职责限定词是否能在其支撑 Claim 的引用事实文本中找到等价依据
  （扩展 F7.2"必须有来源"到限定词——只核对 bullet↔fact，不核对
  bullet↔claim，防止改写原文后 Claim 拆解除自证一致）；
- 引用关系是否完整（每条 Claim 至少一个有效引用）。

要求：引用有效性 100% 通过，否则审计不通过（F7.2）。
本层是确定性判定， findings 直接进审计结果；语义夸大属 Reviewer 层（F7.3）。
"""

from __future__ import annotations

from app.core.anchors import (
    CN_NUMBER_RE, LEAD_TITLE_PHRASES, NUMBER_RE, QUALIFIER_TO_LEVEL,
    RESPONSIBILITY_RANK, anchor_equivalents,
)
from app.core.logging import utc_now
from app.core.text import normalize_text
from app.domain.audits import AuditFinding, AuditResult, Severity
from app.domain.claims import ResumeVersion
from app.domain.facts import ADMISSIBLE_STATUSES, Fact

RULE_VERSION = "fact_audit_v2"

_SEVERITY_ORDER = ("critical", "high", "medium", "low", "info")
# 只核对职责程度词：精通/熟悉类技术强度词属语义域（Reviewer），
# 词面等价判断误报率高（如事实"熟练Docker"与简历"Docker容器化"）。
_DUTY_QUALIFIERS = ("独立", "主导", "负责", "参与", "协助")


def audit_facts(
    resume: ResumeVersion,
    facts_by_ref: dict[tuple[str, int], Fact],
) -> AuditResult:
    findings: list[AuditFinding] = []
    used_pairs = {(ref.fact_id, ref.version) for ref in resume.used_fact_versions}

    for bullet in resume.bullets:
        for claim in bullet.claims:
            findings.extend(_claim_responsibility_findings(bullet, claim, facts_by_ref))
            seq = len(findings) + 1

            # 1) 引用存在性 + 与版本记录一致
            if not claim.fact_refs:
                findings.append(_finding(
                    claim.claim_id, "critical",
                    f"Claim {claim.claim_id} 没有任何事实引用，内容无来源（C1）",
                    seq,
                ))
                continue
            valid_refs: list[tuple[str, int]] = []
            for ref in claim.fact_refs:
                pair = (ref.fact_id, ref.version)
                fact = facts_by_ref.get(pair)
                if fact is None:
                    findings.append(_finding(
                        claim.claim_id, "critical",
                        f"Claim 引用了不存在的事实版本 {ref.fact_id} v{ref.version}", seq,
                    ))
                    continue
                valid_refs.append(pair)
                # 2) 与 used_fact_versions 记录一致
                if pair not in used_pairs:
                    findings.append(_finding(
                        claim.claim_id, "high",
                        f"引用 {ref.fact_id} v{ref.version} 未记录在该简历版本的 "
                        "used_fact_versions 中，版本绑定不完整（C3）", seq,
                    ))
                # 3) 状态准入（C2）
                if fact.status not in ADMISSIBLE_STATUSES:
                    findings.append(_finding(
                        claim.claim_id, "critical",
                        f"事实 {ref.fact_id} v{ref.version} 状态为 {fact.status}，"
                        "禁止进入正式简历（C2）", seq,
                    ))
                    continue

            # 4) 数字必须有来源
            unsourced = _unsourced_numbers(claim, valid_refs, facts_by_ref)
            for number in unsourced:
                findings.append(_finding(
                    claim.claim_id, "high",
                    f"Claim 中的数字「{number}」在其引用事实的 content/source_text 中不存在，"
                    "疑似擅自增加量化指标（C1）", seq,
                ))

    risk = _worst_severity(findings)
    passed = not any(f.risk_level in {"critical", "high"} for f in findings)
    return AuditResult(
        audit_id=f"AUDIT_{utc_now().replace(':', '').replace('-', '')[:15]}_FACT",
        resume_version_id=resume.resume_version_id,
        audit_type="fact",
        rule_version=RULE_VERSION,
        risk_level=risk,
        findings=findings,
        passed=passed,
        created_at=utc_now(),
        note="确定性校验每轮全量执行（C9）；通过仅说明引用与数字锚点有效，不代表语义保真。",
    )


def _claim_responsibility_findings(bullet, claim, facts_by_ref) -> list[AuditFinding]:
    """Claim 声明的职责断言不得超过其引用事实中的最高职责程度（C1）。

    核对对象是 Claim 自身的 action 文本与 responsibility_level，对照其
    fact_refs 指向的事实 content/source_text。bullet 改写无法自证一致——
    事实文本是唯一基准。引用事实无职责词时不判定（教育/证书类不适用）。
    """
    claim_rank: int | None = None
    claim_word = ""
    if claim.responsibility_level is not None:
        claim_rank = RESPONSIBILITY_RANK[claim.responsibility_level]
        claim_word = claim.responsibility_level
    for qualifier in _DUTY_QUALIFIERS:
        if qualifier in normalize_text(claim.action):
            rank = RESPONSIBILITY_RANK[QUALIFIER_TO_LEVEL[qualifier]]
            if claim_rank is None or rank > claim_rank:
                claim_rank, claim_word = rank, qualifier
    if claim_rank is None:
        return []

    facts: list[Fact] = []
    for ref in claim.fact_refs:
        fact = facts_by_ref.get((ref.fact_id, ref.version))
        if fact is not None:
            facts.append(fact)
    if not facts:
        return []  # 无效引用已有 critical 检查负责

    fact_text = normalize_text(" ".join(
        f"{fact.content} {fact.source.source_text}" for fact in facts
    ))
    fact_rank: int | None = None
    fact_word = ""
    for qualifier in _DUTY_QUALIFIERS:
        if qualifier in fact_text:
            rank = RESPONSIBILITY_RANK[QUALIFIER_TO_LEVEL[qualifier]]
            if fact_rank is None or rank > fact_rank:
                fact_rank, fact_word = rank, f"{qualifier}({QUALIFIER_TO_LEVEL[qualifier]})"
    for phrase in LEAD_TITLE_PHRASES:
        if phrase in fact_text:
            lead_rank = RESPONSIBILITY_RANK["lead"]
            if fact_rank is None or lead_rank > fact_rank:
                fact_rank, fact_word = lead_rank, f"{phrase}(lead)"
            break
    if fact_rank is None or fact_rank >= claim_rank:
        return []
    return [AuditFinding(
        finding_id=f"DET_{claim.claim_id}_DUTY",
        audit_type="fact",
        risk_level="high",
        finding=(
            f"Claim 职责断言「{claim_word}」高于所引用事实中的「{fact_word}」，"
            "职责被拔高（C1）"
        ),
        claim_id=claim.claim_id,
        evidence_refs=[fact.fact_id for fact in facts],
        created_at=utc_now(),
    )]


def _unsourced_numbers(
    claim, valid_refs: list[tuple[str, int]], facts_by_ref: dict[tuple[str, int], Fact]
) -> list[str]:
    """Claim 文本域里的每个数量锚点，必须能在其引用事实的文本域中找到等价形式。"""
    haystack = normalize_text(" ".join(
        f"{fact.content} {fact.source.source_text}"
        for pair in valid_refs
        if (fact := facts_by_ref.get(pair)) is not None
    ))
    claim_text = normalize_text(" ".join([
        claim.subject, claim.action, claim.object, claim.scope or "",
        " ".join(claim.conditions),
    ]))
    unsourced: list[str] = []
    for match in NUMBER_RE.finditer(claim_text):
        number, suffix, unit = match.groups()
        anchor = f"{number}{suffix or ''}{unit or ''}"
        # 数字本体（不带单位）出现在引用事实中即视为有来源（"20+家"→"20" 等价）。
        if number in haystack:
            continue
        unsourced.append(anchor)
    for match in CN_NUMBER_RE.finditer(claim_text):
        chinese, suffix, unit = match.groups()
        if not (suffix or unit):
            continue
        anchor = f"{chinese}{suffix or ''}{unit or ''}"
        if not any(form in haystack for form in anchor_equivalents(anchor)):
            unsourced.append(anchor)
    return unsourced


def _worst_severity(findings: list[AuditFinding]) -> Severity:
    for level in _SEVERITY_ORDER:
        if any(f.risk_level == level for f in findings):
            return level  # type: ignore[return-value]
    return "info"


def _finding(claim_id: str, level: str, message: str, seq: int) -> AuditFinding:
    return AuditFinding(
        finding_id=f"DET_{claim_id}_{seq:03d}",
        audit_type="fact",
        risk_level=level,  # type: ignore[arg-type]
        finding=message,
        claim_id=claim_id,
        evidence_refs=[claim_id],
        created_at=utc_now(),
    )
