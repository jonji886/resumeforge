"""审计结果模型（F2.4、F6.4、F7.4、F8.3、8.2）。

语义审计属概率能力，报告只按实际样本表述，禁止外推为整体准确率（C10）。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Severity = Literal["critical", "high", "medium", "low", "info"]
CoverageStatus = Literal["covered", "partially_covered", "missing", "uncertain", "distorted", "exempted"]
AuditType = Literal[
    "source_coverage", "claim_coverage", "fact", "rules_v4", "claim_verification",
    "interview_defensibility", "export_validation",
]


class CoverageItem(BaseModel):
    original_text: str
    extracted_text: str | None = None
    missing_concept: str | None = None
    status: CoverageStatus
    severity: Severity
    reason: str = ""
    source_span: str | None = None


class CoverageReport(BaseModel):
    target_type: Literal["source", "claim"]
    source_id: str
    coverage_status: Literal["complete", "incomplete", "uncertain"]
    items: list[CoverageItem] = Field(default_factory=list)
    missing_items: list[CoverageItem] = Field(default_factory=list)
    passed: bool
    note: str = (
        "关键词覆盖检查不等于语义完整性证明；未解决的不确定项被保留并上报。"
    )


class AuditFinding(BaseModel):
    finding_id: str
    audit_type: AuditType
    risk_level: Severity
    finding: str
    claim_id: str | None = None
    evidence_refs: list[str] = Field(default_factory=list)
    suggestion: str | None = None
    reviewer: str | None = None
    interviewer_question: str | None = None
    created_at: str


class AuditResult(BaseModel):
    audit_id: str
    resume_version_id: str | None = None
    audit_type: AuditType
    rule_version: str
    risk_level: Severity
    findings: list[AuditFinding] = Field(default_factory=list)
    passed: bool
    created_at: str
    note: str = "同模型不同会话不等于真正独立，无法消除共同偏差。"
