"""Source Coverage Audit 第一层：原文 → 事实提取结果的确定性锚点检查（F2）。

局限：关键词/数字覆盖不等于语义完整性证明。检查结果与未解决的不确定项必须
保留并上报，不得静默判定通过（F2.5）。语义回查属 P1。

锚点抽取规则与 Claim Coverage Audit 共用 app/core/anchors（F6.3），
保证同一文本在两道审计中的判定口径一致。
"""

from __future__ import annotations

from app.core.anchors import (
    anchor_equivalents, extract_anchors, inside_any, pii_spans,
    split_sentences, text_contains_anchor,
)
from app.core.text import normalize_text
from app.domain.audits import CoverageItem, CoverageReport
from app.domain.facts import Fact
from app.domain.sources import ResumeSource


def audit_source_coverage(source: ResumeSource, facts: list[Fact]) -> CoverageReport:
    """比对原文句子里的锚点是否出现在提取结果 content 中。

    source_text 不计入覆盖文本：它只是原文片段，若计入则任何遗漏都会被
    原文自己"覆盖"掉，审计就失去意义。
    """
    covered = normalize_text(" ".join(fact.content for fact in facts))
    items: list[CoverageItem] = []

    for sentence in split_sentences(source.raw_text):
        spans = pii_spans(sentence)
        for start, end, label in spans:
            items.append(
                CoverageItem(
                    original_text=sentence.strip(),
                    extracted_text=None,
                    missing_concept=None,
                    status="exempted",
                    severity="info",
                    reason=f"{label}属隐私字段，按 PRD 7.9.3 不进入事实库，锚点检查豁免",
                    source_span=_locate_span(source.raw_text, sentence),
                )
            )
        for anchor, anchor_start, anchor_end in extract_anchors(sentence):
            if inside_any(anchor_start, anchor_end, spans):
                continue
            if text_contains_anchor(covered, anchor):
                status = "covered"
                severity = "info"
                reason = "锚点出现在提取结果中"
            else:
                status = "missing"
                severity = "high"
                reason = "原文锚点未出现在任何提取结果中"
            items.append(
                CoverageItem(
                    original_text=sentence.strip(),
                    extracted_text=None,
                    missing_concept=anchor if status == "missing" else None,
                    status=status,
                    severity=severity,
                    reason=reason,
                    source_span=_locate_span(source.raw_text, sentence),
                )
            )

    for fact in facts:
        if not fact.source.source_text.strip():
            items.append(
                CoverageItem(
                    original_text="",
                    extracted_text=fact.content,
                    status="missing",
                    severity="high",
                    reason="提取事实缺少 source_text，无法回定位原文",
                    source_span=fact.source.source_span,
                )
            )
        if not fact.source.source_span:
            items.append(
                CoverageItem(
                    original_text=fact.source.source_text,
                    extracted_text=fact.content,
                    status="uncertain",
                    severity="medium",
                    reason="缺少 source_span，定位信息不完整",
                    source_span=None,
                )
            )

    missing_items = [item for item in items if item.status == "missing"]
    has_high = any(item.severity == "high" for item in missing_items)
    has_uncertain = any(item.status == "uncertain" for item in items)
    coverage_status = "incomplete" if missing_items else ("uncertain" if has_uncertain else "complete")

    return CoverageReport(
        target_type="source",
        source_id=source.source_id,
        coverage_status=coverage_status,  # type: ignore[arg-type]
        items=items,
        missing_items=missing_items,
        passed=not has_high,
    )


def _locate_span(raw_text: str, sentence: str) -> str:
    start = raw_text.find(sentence)
    if start < 0:
        start = normalize_text(raw_text).find(normalize_text(sentence))
        return f"归一化字符:{start}" if start >= 0 else "未定位"
    return f"字符:{start}-{start + len(sentence)}"
