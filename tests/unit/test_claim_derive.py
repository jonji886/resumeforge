"""B 组核心：bullet.text → Claim 确定性推导的单测。

覆盖三类必须钉住的行为：
1) 正常拆解：分句 → action/object/scope/level 正确，且按 LCS 归属到正确事实；
2) 失真场景：bullet 文本层的职责拔高/幻觉项目必须原样进 claim，
   供 fact_audit 与 R05/R07 对照事实拦截（审计基准 = claim↔fact）；
3) 推导端与审计端（claim_coverage._pairing_check 同源工具）口径一致：
   推导出的 level 与审计端从分句重算的 rank 不得互相打架（否则误报打回）。
"""

from __future__ import annotations

from app.core.claim_derive import derive_claims
from app.core.clauses import clause_responsibility, locate_object, split_clauses
from app.core.text import normalize_text
from app.domain.facts import Confirmation, Fact, FactSource
from app.core.logging import utc_now


def _fact(fid: str, content: str) -> Fact:
    return Fact(
        fact_id=fid, version=1, content=content, category="responsibility",
        status="auto_admitted",
        confirmation=Confirmation(method="machine", confirmed_at=utc_now(),
                                  confirmed_content_version=1),
        source=FactSource(type="resume_source", source_id="SRC_D",
                          source_text=content, source_span="段落1:0-1"),
        created_at=utc_now(), updated_at=utc_now(),
    )


FACTS = [
    _fact("F1", "独立负责20+家客户技术支持"),
    _fact("F2", "参与ERP/MES系统集成"),
]


def test_two_clause_bullet_derives_two_aligned_claims():
    claims = derive_claims(
        "独立负责20+家企业客户技术支持，参与ERP/MES系统集成。", FACTS, ["F1", "F2"])
    assert len(claims) == 2
    first, second = claims
    assert (first.action, first.object, first.scope, first.responsibility_level) == (
        "独立负责", "20+家企业客户技术支持", "20+家", "independent")
    assert first.fact_ids == ["F1"]  # LCS 归属，而不是照抄 bullet 级引用
    assert (second.action, second.responsibility_level, second.fact_ids) == (
        "参与", "participate", ["F2"])


def test_inflated_text_kept_verbatim_for_fact_audit():
    """bullet 文本把"参与"写成"独立负责"——推导必须忠实呈现，不得美化。"""
    claims = derive_claims(
        "独立负责20+家企业客户技术支持，独立负责ERP/MES系统集成。", FACTS, ["F1", "F2"])
    assert claims[1].responsibility_level == "independent"
    assert claims[1].fact_ids == ["F2"]
    # fact_audit 的判据：claim action/level 高于 F2 事实文本中的"参与" → high
    assert "参与" in FACTS[1].content


def test_phantom_project_object_carries_unmatched_tokens():
    claims = derive_claims("主导星河数据中台项目落地。", FACTS, ["F1"])
    assert claims[0].responsibility_level == "lead"
    assert "星河数据中台项目" in claims[0].object
    # R07 判据：object 含"项目"、token 不在引用事实文本中
    assert "星河" not in FACTS[0].content and "星河" not in FACTS[1].content


def test_clause_without_qualifier_has_no_level_and_falls_back_to_bullet_refs():
    """无限定词分句：level=None（审计不判定），归属不到事实时回落 bullet 级引用。"""
    claims = derive_claims("获得年度优秀员工称号。", FACTS, ["F2"])
    assert claims[0].responsibility_level is None
    assert claims[0].fact_ids == ["F2"]  # LCS < 3 或命中弱 → 回落保留模型引用意图
    assert claims[0].action == "获得年度优秀员工称号"


def test_derive_and_audit_share_consistent_pairing():
    """推导出的 level 必须与审计端重算的分句 rank 一致（口径同源，无结构性误报）。"""
    from app.core.anchors import RESPONSIBILITY_RANK
    bullet = "独立负责20+家企业客户技术支持，参与ERP/MES系统集成，协助数据迁移。"
    claims = derive_claims(bullet, FACTS, ["F1", "F2"])
    normalized = normalize_text(bullet)
    clauses = split_clauses(normalized)
    for claim in claims:
        if claim.responsibility_level is None:
            continue
        pos = locate_object(normalized, normalize_text(claim.object))
        assert pos is not None, "推导 object 必须是 bullet 原文子串，审计端可定位"
        clause = next(text for start, text in clauses if start <= pos < start + len(text))
        rank, _ = clause_responsibility(clause)
        assert rank == RESPONSIBILITY_RANK[claim.responsibility_level]


def test_lead_title_phrase_maps_to_lead_level():
    facts = [_fact("F3", "担任项目负责人，统筹交付排期")]
    claims = derive_claims("担任项目负责人，统筹客户交付排期。", facts, ["F3"])
    assert claims[0].responsibility_level == "lead"
