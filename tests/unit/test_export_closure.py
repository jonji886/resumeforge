"""P0-1 导出闭环：审计状态语义、审批内容绑定、接口契约。

锁死的行为：
- 未执行的审计（NOT_RUN/SKIPPED/ERROR）绝不能被读成 PASS；
- Claim 核验 FAIL / 执行异常 / 必需规则阻断 → 不许写最终文件；
- 审批绑定简历内容指纹，内容一变旧审批立即失效；
- CLI 与导出服务的参数契约一致（此前审查怀疑的 approval/verification 失配）。
"""

from __future__ import annotations

import inspect
import json

import pytest

from app.audit.claim_verifier import ClaimVerification, VerificationReport, verification_status
from app.core.errors import AuditCriticalError, ResumeForgeError
from app.services.exporter import export_resume, run_export_checks
from app.services.resume_generator import generate_resume
from app.storage.repositories.resume_repo import ResumeRepository
from tests.unit.test_resume_generation import GoodAdapter, _seed

APPROVAL = "用户确认：已核对 diff"


@pytest.fixture(autouse=True)
def _isolate_user_home(tmp_path, monkeypatch):
    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "rf-home"))


def _gen(db, run_id: str):
    return generate_resume(db, GoodAdapter(), "TEST", _seed(db), run_id=run_id)


def _report(verdict: str) -> VerificationReport:
    return VerificationReport(
        items=[ClaimVerification(
            claim_id="RV_C001", verdict=verdict, evidence="原文", reason="测试构造",
        )],
        context_fields=["final_resume"],
        note="测试构造",
    )


def test_required_audits_pass_plus_approval_exports(db):
    out = _gen(db, "RUNOK")
    rv_id = out.resume.resume_version_id
    result = export_resume(db, db.path.parent / "exports", rv_id, approval=APPROVAL)
    assert result["status"] == "exported"
    summary = result["audit_summary"]
    assert summary["claim_coverage"] == "PASS"
    assert summary["fact_audit"] == "PASS"
    assert summary["rules_v4"] == "PASS"
    assert summary["human_approval"] == "PASS"
    assert summary["claim_verification"]["status"] == "NOT_RUN"


def test_not_run_verification_is_not_reported_as_pass(db):
    out = _gen(db, "RUNNOTRUN")
    _, _, details = run_export_checks(db, ResumeRepository(db).get(out.resume.resume_version_id))
    state = details["audit_summary"]["claim_verification"]
    assert state["status"] == "NOT_RUN"
    assert "未请求" in state["reason"]


def test_claim_verification_fail_blocks_export(db):
    out = _gen(db, "RUNVERIFYFAIL")
    rv_id = out.resume.resume_version_id
    with pytest.raises(AuditCriticalError) as excinfo:
        export_resume(db, db.path.parent / "exports", rv_id, approval=APPROVAL,
                      verification=_report("CONTRADICTED"))
    gates = {item["gate"] for item in excinfo.value.context["findings"]}
    assert "quality_decision" in gates
    assert not list((db.path.parent / "exports").glob("*.md"))


def test_claim_verification_error_blocks_even_with_approval(db):
    out = _gen(db, "RUNVERIFYERR")
    rv_id = out.resume.resume_version_id
    meta = verification_status(None, requested=True, error="MODEL_UNAVAILABLE: 端点不可达")
    with pytest.raises(AuditCriticalError) as excinfo:
        export_resume(db, db.path.parent / "exports", rv_id, approval=APPROVAL,
                      verification_meta=meta)
    gates = {item["gate"] for item in excinfo.value.context["findings"]}
    assert "claim_verification_error" in gates
    assert not list((db.path.parent / "exports").glob("*.md"))


def test_verification_status_semantics():
    assert verification_status()["status"] == "NOT_RUN"
    assert verification_status(requested=True, skip_reason="按规则跳过")["status"] == "SKIPPED"
    assert verification_status(_report("SUPPORTED"))["status"] == "PASS"
    assert verification_status(_report("UNSUPPORTED"))["status"] == "FAIL"
    assert verification_status(None, requested=True, error="boom")["status"] == "ERROR"


def test_missing_approval_blocks_export(db):
    out = _gen(db, "RUNNOAPPROVAL")
    with pytest.raises(AuditCriticalError) as excinfo:
        export_resume(db, db.path.parent / "exports", out.resume.resume_version_id)
    gates = {item["gate"] for item in excinfo.value.context["findings"]}
    assert "human_approval" in gates
    assert not list((db.path.parent / "exports").glob("*.md"))


def test_approval_invalidated_when_content_changes(db):
    out = _gen(db, "RUNSTALE")
    rv_id = out.resume.resume_version_id
    exports = db.path.parent / "exports"
    export_resume(db, exports, rv_id, approval=APPROVAL)

    # 内容变化（模拟手工改库/重建）→ 旧审批必须失效。
    # 改的是语序而非数字/职责，确保审计仍通过，命中的只能是审批指纹校验。
    with db.connection() as connection:
        connection.execute(
            "UPDATE resume_bullets SET text = ? WHERE resume_version_id = ?",
            ("参与ERP/MES系统集成，独立负责20+家企业客户技术支持。", rv_id),
        )

    with pytest.raises(AuditCriticalError) as excinfo:
        export_resume(db, exports, rv_id)
    gates = {item["gate"] for item in excinfo.value.context["findings"]}
    assert "human_approval" in gates
    detail = json.dumps(excinfo.value.context, ensure_ascii=False)
    assert "指纹不匹配" in detail or "内容已变化" in detail


def test_repeat_export_reuses_approval_for_same_content(db):
    out = _gen(db, "RUNREUSE")
    rv_id = out.resume.resume_version_id
    exports = db.path.parent / "exports"
    export_resume(db, exports, rv_id, approval=APPROVAL)
    again = export_resume(db, exports, rv_id)
    assert again["approval"]["source"] == "record"
    assert again["approval"]["fingerprint_checked"] is True


def test_hr_judge_error_is_recorded_not_faked(db, monkeypatch):
    """评审器异常 → mode=ERROR，不产生分数，也不伪装通过。"""
    import app.services.exporter as exporter_module

    def boom(jd_text, resume_text):
        raise RuntimeError("judge exploded")

    monkeypatch.setattr(exporter_module, "judge_resume", boom)
    out = _gen(db, "RUNJUDGEERR")
    blocking, gate_failures, details = run_export_checks(
        db, ResumeRepository(db).get(out.resume.resume_version_id)
    )
    assert details["hr_review"]["mode"] == "ERROR"
    assert "scores" not in details["hr_review"]
    # 参考评审不可用不阻断事实正确的简历，但决策理由必须写明
    assert gate_failures == []
    assert any("ERROR" in reason for reason in details["quality_decision"]["reasons"])


def test_export_signature_matches_cli_contract():
    params = inspect.signature(export_resume).parameters
    for name in ("approval", "verification", "verification_meta"):
        assert name in params, f"export_resume 缺少参数 {name}"
    assert "kwargs" not in params, "不允许用 **kwargs 掩盖参数契约"
    # CLI 实际调用形式必须能被签名接受（位置 + 关键字）
    inspect.signature(export_resume).bind(db=None, exports_dir=None,
                                          resume_version_id="RV", approval="x",
                                          verification_meta={"status": "NOT_RUN"})


def test_partial_failure_leaves_no_export_file(db, monkeypatch):
    """中途失败（审计阻断）不得留下半成品文件。"""
    from app.services import exporter as exporter_module
    from app.audit import claim_coverage

    def broken(resume, facts_by_ref):
        raise ResumeForgeError("SCHEMA_ERROR", "模拟审计中途失败")

    out = _gen(db, "RUNMIDFAIL")
    monkeypatch.setattr(exporter_module, "audit_claim_coverage", broken)
    exports = db.path.parent / "exports"
    with pytest.raises(ResumeForgeError):
        export_resume(db, exports, out.resume.resume_version_id, approval=APPROVAL)
    assert not list(exports.glob("*")) if exports.exists() else True
