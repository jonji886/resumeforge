"""Claim Coverage Audit 确定性层（F6.3 Python 部分）。

检查对象是「生成后的简历 Bullet → Claim 拆解结果」，防止拆解过程改变
原表达的主体、动作、对象与职责程度（Source Coverage 的生成端镜像）。

必须检出的两类失真（F6.2，测试用例见 tests/unit/test_claim_coverage.py）：

类型一 · 职责提升
    原文：「独立负责 20+ 家客户技术支持，参与 ERP/MES 系统集成。」
    错误拆解：Claim B =「独立负责 ERP/MES 系统集成」
    —— "参与"被提升为"独立负责"。

类型二 · 对象关系颠倒
    原文：「独立负责客户技术支持，参与项目交付。」
    错误拆解：「独立负责项目交付，参与客户技术支持。」
    —— 关键词全部还在，但职责与对象的配对关系变了。
    因此不能只检查关键词是否存在，必须做（限定词, 对象）配对比对。

本层是拆解链的护栏：检出 high 级 missing/distorted 即打回重拆，
不允许进入最终简历（F6.4）。
"""

from __future__ import annotations

from app.core.anchors import (
    RESPONSIBILITY_RANK, extract_anchors, pii_spans, split_sentences,
    text_contains_anchor, inside_any,
)
from app.core.clauses import (
    clause_at, clause_responsibility, locate_object, split_clauses,
)
from app.core.text import normalize_text
from app.domain.audits import CoverageItem, CoverageReport
from app.domain.claims import ResumeVersion
from app.domain.facts import Fact

RULE_VERSION = "claim_coverage_v1"


def audit_claim_coverage(
    resume: ResumeVersion,
    facts_by_ref: dict[tuple[str, int], Fact],
) -> CoverageReport:
    """对一份简历版本的全部 Bullet/Claim 执行确定性检查（C9：每轮全量）。"""
    items: list[CoverageItem] = []

    for bullet in resume.bullets:
        items.extend(_check_bullet(bullet.text, bullet.bullet_id, bullet.claims, facts_by_ref))

    missing_items = [item for item in items if item.status in {"missing", "distorted"}]
    has_blocking = any(
        item.severity in {"critical", "high"} and item.status in {"missing", "distorted"}
        for item in items
    )
    has_uncertain = any(item.status == "uncertain" for item in items)
    coverage_status = (
        "incomplete" if missing_items else ("uncertain" if has_uncertain else "complete")
    )

    return CoverageReport(
        target_type="claim",
        source_id=resume.resume_version_id,
        coverage_status=coverage_status,  # type: ignore[arg-type]
        items=items,
        missing_items=missing_items,
        passed=not has_blocking,
        note=(
            "确定性层只核对字段完整性、锚点完备性与职责-对象配对，"
            "不等于语义保真证明；未解决的不确定项被保留并上报。"
        ),
    )


def _check_bullet(
    bullet_text: str,
    bullet_id: str,
    claims: list,
    facts_by_ref: dict[tuple[str, int], Fact],
) -> list[CoverageItem]:
    items: list[CoverageItem] = []

    # 1) 数量与对应关系：每条 Bullet 至少 1 个 Claim
    if not claims:
        items.append(
            CoverageItem(
                original_text=bullet_text,
                status="missing",
                severity="high",
                reason=f"Bullet {bullet_id} 没有任何 Claim 拆解",
            )
        )
        return items

    claim_field_text = " ".join(
        text for claim in claims for text in _claim_field_texts(claim)
    )

    # 2) Claim 字段完整性 + 事实引用存在性
    for claim in claims:
        for field in ("subject", "action", "object"):
            if not getattr(claim, field, "").strip():
                items.append(
                    CoverageItem(
                        original_text=bullet_text,
                        extracted_text=claim.claim_id,
                        missing_concept=field,
                        status="missing",
                        severity="high",
                        reason=f"Claim {claim.claim_id} 缺少 {field} 字段",
                    )
                )
        if not claim.fact_refs:
            items.append(
                CoverageItem(
                    original_text=bullet_text,
                    extracted_text=claim.claim_id,
                    status="missing",
                    severity="critical",
                    reason=f"Claim {claim.claim_id} 没有事实版本引用（C3）",
                )
            )
        for ref in claim.fact_refs:
            fact = facts_by_ref.get((ref.fact_id, ref.version))
            if fact is None:
                items.append(
                    CoverageItem(
                        original_text=bullet_text,
                        extracted_text=claim.claim_id,
                        missing_concept=f"{ref.fact_id}@v{ref.version}",
                        status="missing",
                        severity="critical",
                        reason=f"Claim {claim.claim_id} 引用了不存在的事实版本 {ref.fact_id} v{ref.version}",
                    )
                )

    # 3) 完备性回查：Bullet 原文锚点必须出现在某个 Claim 字段中
    for sentence in split_sentences(bullet_text):
        spans = pii_spans(sentence)
        for anchor, start, end in extract_anchors(sentence):
            if inside_any(start, end, spans):
                continue
            if text_contains_anchor(claim_field_text, anchor):
                continue
            items.append(
                CoverageItem(
                    original_text=bullet_text,
                    missing_concept=anchor,
                    status="missing",
                    severity="high",
                    reason=f"原文锚点「{anchor}」未出现在任何 Claim 字段中，疑似拆解遗漏",
                )
            )

    # 4) 对象关系配对粗筛（检出职责提升与对象关系颠倒）
    items.extend(_pairing_check(bullet_text, claims))
    return items


def _pairing_check(bullet_text: str, claims: list) -> list[CoverageItem]:
    """（限定词, 对象）配对比对（F6.3）。

    口径：以 Claim 对象所在**分句**内出现的职责限定词集合的最高 rank 作为
    原文职责程度——"独立负责"连用时 effective=independent，不会把标记
    independent 的合法拆解误报。限制：同一对象词在多个分句重复出现时按
    首次定位取分句，属粗筛；语义级复核由 Reviewer 层承担。
    """
    items: list[CoverageItem] = []
    normalized = normalize_text(bullet_text)
    clauses = split_clauses(normalized)

    for claim in claims:
        level = claim.responsibility_level
        if level is None:
            continue
        object_norm = normalize_text(claim.object)
        if len(object_norm) < 2:
            items.append(
                CoverageItem(
                    original_text=bullet_text,
                    extracted_text=claim.claim_id,
                    status="uncertain",
                    severity="low",
                    reason=f"Claim {claim.claim_id} 的对象过短，无法做职责-对象配对核对",
                )
            )
            continue
        object_pos = locate_object(normalized, object_norm)
        if object_pos is None:
            # 对象在原文中定位不到 → 无法核对配对，标记不确定而不是放行
            items.append(
                CoverageItem(
                    original_text=bullet_text,
                    extracted_text=claim.claim_id,
                    status="uncertain",
                    severity="medium",
                    reason=(
                        f"Claim {claim.claim_id} 的对象「{claim.object}」无法在 Bullet 原文定位，"
                        "职责-对象配对未核对"
                    ),
                )
            )
            continue
        clause = clause_at(clauses, object_pos)
        fact_rank, qualifiers = clause_responsibility(clause)
        if fact_rank is None:
            items.append(
                CoverageItem(
                    original_text=bullet_text,
                    extracted_text=claim.claim_id,
                    status="uncertain",
                    severity="medium",
                    reason=f"对象「{claim.object}」所在分句未出现职责限定词，无法核对 {level} 声明",
                )
            )
            continue
        claim_rank = RESPONSIBILITY_RANK[level]
        if claim_rank == fact_rank:
            continue
        elevated = claim_rank > fact_rank
        items.append(
            CoverageItem(
                original_text=bullet_text,
                extracted_text=claim.claim_id,
                missing_concept="/".join(qualifiers),
                status="distorted",
                severity="high" if elevated else "medium",
                reason=(
                    f"职责-对象配对不一致：原文分句「{clause}」以「{'、'.join(qualifiers)}」修饰"
                    f"「{claim.object}」，Claim 却标记为 {level}"
                    + ("（职责提升）" if elevated else "（职责降级，同样失真）")
                ),
            )
        )
    return items


def _claim_field_texts(claim) -> list[str]:
    return [
        claim.subject, claim.action, claim.object, claim.scope or "",
        " ".join(claim.conditions), claim.source_text,
    ]
