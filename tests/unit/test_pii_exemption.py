"""隐私字段豁免测试：手机号/邮箱不应被当成"必须提取"的锚点（PRD 7.9.3）。"""

from __future__ import annotations

from app.audit.source_coverage import audit_source_coverage
from app.services.resume_parser import build_resume_source
from tests.conftest import make_fact

CONTACT_LINE = "**姓名**：张三 | **手机**：139-0000-0000 | **邮箱**：zhangsan@example.com"


def test_contact_info_is_exempted_not_missing():
    source = build_resume_source("SRC_TEST", "resume.md", "md", CONTACT_LINE)
    fact = make_fact("负责客户技术支持", CONTACT_LINE)
    report = audit_source_coverage(source, [fact])

    assert [item for item in report.items if item.status == "missing"] == []
    assert any(item.status == "exempted" for item in report.items)
    assert report.passed is True


def test_exemption_does_not_hide_business_numbers():
    """同一句里既有联系方式又有业务数字时，业务数字仍必须被覆盖。"""
    text = "**手机**：139-0000-0000；管理20+ KA客户"
    source = build_resume_source("SRC_TEST", "resume.md", "md", text)
    fact = make_fact("负责客户支持", text)
    report = audit_source_coverage(source, [fact])

    missing = {item.missing_concept for item in report.missing_items}
    assert "20+" in missing
    numbers = {item.missing_concept for item in report.missing_items}
    assert "182" not in numbers and "6775" not in numbers


def test_plain_number_is_not_treated_as_phone():
    source = build_resume_source("SRC_TEST", "resume.md", "md", "服务20家客户")
    fact = make_fact("负责客户支持", "服务20家客户")
    report = audit_source_coverage(source, [fact])

    assert not any(item.status == "exempted" for item in report.items)
    assert any(item.missing_concept == "20家" for item in report.missing_items)
