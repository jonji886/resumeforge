"""Source Coverage 确定性层测试（F2）与 10 个提取对抗样本。"""

from __future__ import annotations

import pytest

from app.audit.source_coverage import audit_source_coverage
from app.domain.audits import CoverageItem
from app.services.resume_parser import build_resume_source
from tests.conftest import load_extraction_fixtures, make_fact

FIXTURES = load_extraction_fixtures()


@pytest.mark.parametrize("case", FIXTURES, ids=[case["name"] for case in FIXTURES])
def test_extraction_adversarial_cases(case):
    assert len(FIXTURES) == 10
    source = build_resume_source("SRC_TEST", "resume.md", "md", case["resume_text"])
    fact = make_fact(case["extracted_content"], case["resume_text"])
    report = audit_source_coverage(source, [fact])

    missing = {item.missing_concept for item in report.missing_items}
    for concept in case["expect_missing"]:
        assert concept in missing, f"{case['name']} 未检出 {concept}"
    assert report.passed is case["expect_passed"]
    assert report.note  # 局限声明必须保留


def test_empty_source_text_is_high_severity():
    source = build_resume_source("SRC_TEST", "resume.md", "md", "独立负责客户支持")
    fact = make_fact("负责客户支持", "")
    report = audit_source_coverage(source, [fact])
    assert any(
        item.severity == "high" and "source_text" in item.reason for item in report.items
    )
    assert report.passed is False


def test_chinese_and_arabic_numbers_are_equivalent():
    source = build_resume_source("SRC_TEST", "resume.md", "md", "服务二十家客户")
    fact = make_fact("服务20家客户", "服务二十家客户")
    report = audit_source_coverage(source, [fact])
    assert report.passed is True
    assert [item.missing_concept for item in report.missing_items] == []


def test_missing_source_span_is_kept_as_uncertain():
    source = build_resume_source("SRC_TEST", "resume.md", "md", "负责客户支持")
    fact = make_fact("负责客户支持", "负责客户支持")
    fact.source.source_span = None
    report = audit_source_coverage(source, [fact])
    uncertain = [item for item in report.items if item.status == "uncertain"]
    assert uncertain
    assert isinstance(uncertain[0], CoverageItem)
