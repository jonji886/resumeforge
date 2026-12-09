"""审计结果落库（F2.4/F6.4/F7.4）：把每轮审计的 findings 与简历版本绑定。

之前只把 `audit_status` 一个字符串写进 `resume_versions`，详细 findings 出了
CLI 就丢，事后无法回答"这份简历当时被哪几条规则判过"。这里把确定性审计与
Reviewer 审计统一转成 `AuditResult` 落进 `audits` / `audit_findings`。

约定：
- audit_id 带命令标签与时间戳，同一版本多次审计保留历史，不覆盖；
- 只写入结构化结果，不写入原始简历全文（那是 resume_sources 的职责）。
"""

from __future__ import annotations

from typing import Any

from app.core.logging import utc_now
from app.domain.audits import AuditFinding, AuditResult, CoverageReport
from app.storage.database import Database
from app.storage.repositories.audit_repo import AuditRepository

_SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}


def _worst(level: str, current: str) -> str:
    return level if _SEVERITY_RANK.get(level, 0) > _SEVERITY_RANK.get(current, 0) else current


def from_coverage(resume_version_id: str, report: CoverageReport, tag: str) -> AuditResult:
    findings = [
        AuditFinding(
            finding_id=f"{resume_version_id}_{tag}_CC{index:03d}",
            audit_type="claim_coverage",
            risk_level=item.severity,
            finding=item.reason or f"覆盖状态 {item.status}",
            evidence_refs=[item.original_text] if item.original_text else [],
            suggestion=item.missing_concept,
            created_at=utc_now(),
        )
        for index, item in enumerate(report.missing_items, 1)
    ]
    risk = "info"
    for finding in findings:
        risk = _worst(finding.risk_level, risk)
    return AuditResult(
        audit_id=f"AUD_{resume_version_id}_{tag}_CC",
        resume_version_id=resume_version_id,
        audit_type="claim_coverage",
        rule_version="claim_coverage_v1",
        risk_level=risk,
        findings=findings,
        passed=report.passed,
        created_at=utc_now(),
        note="确定性覆盖检查；不代表语义保真证明。",
    )


def from_rules(resume_version_id: str, report: Any, tag: str) -> AuditResult:
    findings = [
        AuditFinding(
            finding_id=f"{resume_version_id}_{tag}_{item.rule_id}",
            audit_type="rules_v4",
            risk_level=item.severity.lower(),
            finding=f"[{item.rule_id}] {item.detail}",
            claim_id=item.claim_id,
            evidence_refs=[item.evidence] if item.evidence else [],
            suggestion=item.suggestion or None,
            created_at=utc_now(),
        )
        for item in report.findings
    ]
    risk = "info"
    for finding in findings:
        risk = _worst(finding.risk_level, risk)
    return AuditResult(
        audit_id=f"AUD_{resume_version_id}_{tag}_RULES",
        resume_version_id=resume_version_id,
        audit_type="rules_v4",
        rule_version="v4_rules_v1",
        risk_level=risk,
        findings=findings,
        passed=not report.blocked,
        created_at=utc_now(),
        note="R01–R11 纯确定性规则，无模型参与。",
    )


def from_fact(resume_version_id: str, report: AuditResult, tag: str) -> AuditResult:
    """Fact Audit 本身已返回 AuditResult，这里只补版本号与唯一编号前缀。"""
    return report.model_copy(update={
        "audit_id": f"AUD_{resume_version_id}_{tag}_FACT",
        "resume_version_id": resume_version_id,
    })


def from_verification(resume_version_id: str, report: Any, tag: str) -> AuditResult:
    """Claim 核验报告 → 审计记录。PARTIAL 记为 medium（修复信号），不阻断。"""
    severity = {"CONTRADICTED": "critical", "UNSUPPORTED": "high",
                "PARTIALLY_SUPPORTED": "medium", "SUPPORTED": "info"}
    findings = [
        AuditFinding(
            finding_id=f"{resume_version_id}_{tag}_CV{index:03d}",
            audit_type="claim_verification",
            risk_level=severity.get(item.verdict, "medium"),
            finding=f"[{item.verdict}] {item.reason}",
            claim_id=item.claim_id,
            evidence_refs=[item.evidence] if item.evidence else [],
            created_at=utc_now(),
        )
        for index, item in enumerate(getattr(report, "items", []), 1)
    ]
    risk = "info"
    for finding in findings:
        risk = _worst(finding.risk_level, risk)
    blocked = any(item.verdict in {"CONTRADICTED", "UNSUPPORTED"}
                  for item in getattr(report, "items", []))
    return AuditResult(
        audit_id=f"AUD_{resume_version_id}_{tag}_CV",
        resume_version_id=resume_version_id,
        audit_type="claim_verification",
        rule_version="claim_verifier_v1",
        risk_level=risk,
        findings=findings,
        passed=not blocked,
        created_at=utc_now(),
        note=getattr(report, "note", "") or "逐条 Claim 核验；概率能力，不承诺 100%。",
    )


def persist(
    db: Database,
    results: list[AuditResult | None],
    tag: str,
) -> list[dict[str, Any]]:
    """写入全部非空审计结果，返回落库摘要（供 CLI 输出）。"""
    repo = AuditRepository(db)
    stored: list[dict[str, Any]] = []
    stamp = utc_now().replace(":", "").replace("-", "")[:15]
    for result in results:
        if result is None:
            continue
        # 同一版本反复审计要能看出"哪一次"，所以 id 带时间戳；只用 INSERT OR IGNORE
        # 会因主键重复静默丢弃历史，等于没留痕。
        unique = result.model_copy(update={
            "audit_id": f"{result.audit_id}_{tag}_{stamp}_{len(stored) + 1}"
        })
        repo.save(unique)
        stored.append({
            "audit_id": unique.audit_id,
            "audit_type": unique.audit_type,
            "passed": unique.passed,
            "risk_level": unique.risk_level,
            "finding_count": len(unique.findings),
        })
    return stored
