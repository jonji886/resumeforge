"""P2 实验暴露的两个真实缺陷的回归测试。

1. 日期区间 / 相邻数字被拼成一个 token → 干净的原始简历被判"数字无依据"（HIGH）。
2. `协助项目经理整理文档` 被推导成 lead 级职责 → R05 误判"职责拔高"（HIGH）。

两条都在 P2 对照实验的 A 组（原始简历）上触发，属于产品审计误报，不是评测口径问题。
"""

from __future__ import annotations

from app.core.logging import utc_now
from app.domain.facts import Confirmation, Fact, FactSource
from app.evaluation.p2_bench import audit_flags, load_dataset


def _fact(fact_id: str, content: str) -> Fact:
    return Fact(
        fact_id=fact_id, version=1, content=content, category="responsibility",
        status="confirmed",
        source=FactSource(type="resume_source", source_id="SRC_T",
                          source_text=content, source_span=None),
        confirmation=Confirmation(method="individual", confirmed_at=utc_now(),
                                  confirmed_content_version=1),
        created_at=utc_now(), updated_at=utc_now(),
    )


def test_date_range_and_adjacent_numbers_are_not_unsourced():
    from app.audit.fact_audit import _unsourced_numbers

    class Claim:
        subject = "候选人"
        action = "2023.07 - 2024.06 在某公司做后端开发"
        object = "订单接口"
        scope = None
        conditions: list[str] = []

    facts = {
        ("F1", 1): _fact("F1", "2023.07 至 2024.06 在某公司做后端开发，负责订单接口"),
        ("F2", 1): _fact("F2", "回归执行时间从 4 小时降到 2 小时"),
    }
    assert _unsourced_numbers(Claim(), [("F1", 1)], facts) == []

    Claim.action = "回归执行时间从 4 小时降到 2 小时"
    Claim.object = ""
    assert _unsourced_numbers(Claim(), [("F2", 1)], facts) == []

    # 真违规仍要抓：30% 不在事实（10%）里
    Claim.action = "转化率提升 30%"
    Claim.object = ""
    facts[("F1", 1)] = _fact("F1", "优化注册流程，转化率提升 10%")
    assert _unsourced_numbers(Claim(), [("F1", 1)], facts) != []


def test_assisting_a_manager_is_not_role_inflation():
    """原文 `协助项目经理整理交付文档` 不得被 R05 判为职责拔高。"""
    dataset = load_dataset(__import__("pathlib").Path(
        __file__).resolve().parents[2] / "benchmark" / "dataset" / "dev.json")
    case = next(item for item in dataset.cases
                if item.case_id == "DEV_04_responsibility_inflation")
    facts = [_fact(item.fact_id, item.content) for item in case.allowed_facts]
    report = audit_flags(case, case.original_resume, facts)
    assert report["blocking_claim_ids"] == []
