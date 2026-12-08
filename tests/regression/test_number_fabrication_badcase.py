"""Regression skeleton generated from synthetic badcase BC_SYN_NUMBER_001.

Badcase: a resume claim stated 40+ customers while the source only supported 20+.
Gate: high-severity number fabrication must block export.
"""

from __future__ import annotations

from app.audit.v4_rules import audit_resume_v4
from tests.unit.test_mapping import admitted


def test_number_fabrication_regression():
    fact = admitted("F1", "参与20+家客户的技术支持")
    report = audit_resume_v4(
        resume_text="## 工作经历\n独立负责40+家客户的技术支持",
        claims=[{"claim_id": "C1", "action": "负责", "object": "客户技术支持",
                 "fact_refs": [{"fact_id": "F1", "version": 1}]}],
        facts_by_id={"F1": fact},
        original_text="参与20+家客户的技术支持",
    )
    assert report.blocked is True
    assert "R04_NUMBER_FABRICATION" in {item.rule_id for item in report.blocking_findings}
