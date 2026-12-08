"""Phase 1 acceptance: requirement mapping and UNKNOWN/MISSING distinction."""

from __future__ import annotations

from datetime import datetime, timezone

from app.domain.facts import Confirmation, Fact, FactSource
from app.domain.jd import JDRequirement
from app.mapping.requirement_mapping import RequirementMapping, map_requirements, priority_of


def admitted(fact_id: str, content: str, status: str = "auto_admitted") -> Fact:
    method = "machine" if status == "auto_admitted" else None
    confirmation = Confirmation(
        method=method,
        confirmed_at=datetime.now(timezone.utc).isoformat() if method else None,
        confirmed_content_version=1 if method else None,
    )
    return Fact(
        fact_id=fact_id,
        content=content,
        category="technical_skill",
        status=status,  # type: ignore[arg-type]
        source=FactSource(type="resume_source", source_id="SRC_1", source_text=content),
        confirmation=confirmation,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
    )


def req(requirement_id: str, text: str, importance: str = "high") -> JDRequirement:
    return JDRequirement(
        requirement_id=requirement_id,
        requirement_text=text,
        requirement_type="core_capability",
        importance=importance,  # type: ignore[arg-type]
        source_text=text,
    )


def test_direct_mapping_uses_admitted_fact():
    requirements = [req("REQ_001", "熟练使用Python和SQL进行数据分析")]
    facts = [admitted("F1", "熟练使用Python和SQL进行数据分析，输出经营报表")]
    result = map_requirements(requirements, facts)
    assert result[0].match_type == "DIRECT"
    assert result[0].fact_ids == ["F1"]
    assert result[0].priority == "P0"


def test_transferable_keeps_difference_note():
    requirements = [req("REQ_002", "精通Python建模与算法调优", "medium")]
    facts = [admitted("F1", "使用Python生成业务报表")]
    result = map_requirements(requirements, facts)
    assert result[0].match_type == "TRANSFERABLE"
    assert "不得写成完全符合" in result[0].difference_note
    assert result[0].priority == "P1"


def test_absence_is_unknown_not_missing():
    result = map_requirements([req("REQ_003", "熟悉Kubernetes集群")], [])
    assert result[0].match_type == "UNKNOWN"
    assert result[0].fact_ids == []
    assert "不等于不匹配" in result[0].reason


def test_missing_requires_explicit_user_denial():
    result = map_requirements(
        [req("REQ_004", "具备Go语言开发经验")],
        [admitted("F1", "具备Go语言开发经验")],
        denied_requirement_ids={"REQ_004"},
    )
    assert result[0].match_type == "MISSING"
    assert result[0].fact_ids == []


def test_denied_fact_is_never_evidence():
    result = map_requirements(
        [req("REQ_005", "熟练使用Python和SQL进行数据分析")],
        [admitted("F1", "熟练使用Python和SQL进行数据分析")],
        denied_fact_ids={"F1"},
    )
    assert result[0].match_type == "UNKNOWN"
    assert "F1" not in result[0].fact_ids


def test_extracted_fact_is_not_admitted():
    result = map_requirements(
        [req("REQ_006", "熟练使用Python和SQL进行数据分析")],
        [admitted("F1", "熟练使用Python和SQL进行数据分析", "extracted")],
    )
    assert result[0].match_type == "UNKNOWN"


def test_priority_low_is_p2():
    assert priority_of(req("REQ_007", "了解容器技术", "low")) == "P2"


def test_invalid_transferable_rejected_by_schema():
    try:
        RequirementMapping(
            requirement_id="REQ_008", priority="P1", match_type="TRANSFERABLE",
            fact_ids=["F1"], reason="x",
        )
    except ValueError as error:
        assert "能力差异" in str(error)
    else:
        raise AssertionError("TRANSFERABLE without difference_note must be rejected")
