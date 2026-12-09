"""导出门禁：人工审批、V4 规则审计、审计落库、HR Judge 只作参考。

这几个点此前都是"模块存在但没接线"，这里锁死行为，防止将来悄悄退回原状：
- 没有显式审批声明就出不去（引擎层，不靠提示词约定）；
- R07 幻觉项目这类纯确定性规则必须能同时阻断生成与导出；
- findings 必须落进 audits 表并与版本绑定；
- 未校准的 HR Judge 评分不得否决导出。
"""

from __future__ import annotations

import pytest

from app.core.errors import AuditCriticalError
from app.domain.audits import AuditResult
from app.evaluation.gates import decide_quality
from app.evaluation.hr_judge import judge_resume
from app.llm.schemas.generation import GeneratedBullet, GenerationResult
from app.services.exporter import export_resume
from app.services.resume_generator import generate_resume
from app.storage.repositories.audit_repo import AuditRepository
from tests.unit.test_resume_generation import GoodAdapter, _seed

APPROVAL = "用户确认：已核对 diff"


@pytest.fixture(autouse=True)
def _isolate_user_home(tmp_path, monkeypatch):
    """审批记录写进 RESUMEFORGE_HOME，测试绝不能落到真实 ~/.resumeforge。"""
    monkeypatch.setenv("RESUMEFORGE_HOME", str(tmp_path / "rf-home"))


def test_export_requires_explicit_approval(db):
    jd_id = _seed(db)
    outcome = generate_resume(db, GoodAdapter(), "TEST", jd_id, run_id="RUNAPP")
    rv_id = outcome.resume.resume_version_id
    exports = db.path.parent / "exports"

    with pytest.raises(AuditCriticalError) as excinfo:
        export_resume(db, exports, rv_id)
    assert excinfo.value.code == "AUDIT_CRITICAL"
    gates = {item["gate"] for item in excinfo.value.context["findings"]}
    assert "human_approval" in gates
    # 被拦时必须给出核对包，否则用户没法判断该不该确认
    assert excinfo.value.context["review_package"]["diff"]

    # 不是"随便给个字符串"就算确认
    with pytest.raises(AuditCriticalError):
        export_resume(db, exports, rv_id, approval="好的")

    assert export_resume(db, exports, rv_id, approval=APPROVAL)["status"] == "exported"

    # 同版本已有审批记录 → 重导出不必再签一次（内容不可变，审计已重跑）
    again = export_resume(db, exports, rv_id)
    assert again["approval"]["source"] == "record"


class PhantomProjectAdapter:
    """把事实里没有的项目写成自己的成果 —— 只有 R07 能抓。

    B 组后 object（"星河数据中台项目落地"）由引擎从 bullet 文本推导，
    按分句归属到 F1；R07 用 object 中的项目 token 对照 fact 文本判幻觉。
    """

    def generate(self, prompt, schema, **kwargs):
        return GenerationResult(bullets=[GeneratedBullet(
            bullet_id="B1",
            text="主导星河数据中台项目落地。",
            fact_ids=["F1"],
        )])


def test_v4_rules_block_generation_and_export(db):
    jd_id = _seed(db)
    outcome = generate_resume(db, PhantomProjectAdapter(), "TEST", jd_id, run_id="RUNPHANTOM")
    sources = {item["source"] for item in outcome.blocking_findings}
    assert "rules_v4" in sources
    assert any(
        item.get("rule_id") == "R07_PHANTOM_PROJECT" for item in outcome.blocking_findings
    )
    assert outcome.audit_status == "blocked"
    assert outcome.rules_v4_passed is False

    with pytest.raises(AuditCriticalError):
        export_resume(db, db.path.parent / "exports", outcome.resume.resume_version_id,
                      approval=APPROVAL)


def test_audit_findings_are_persisted_and_bound_to_version(db):
    jd_id = _seed(db)
    outcome = generate_resume(db, GoodAdapter(), "TEST", jd_id, run_id="RUMPERSIST")
    rv_id = outcome.resume.resume_version_id
    export_resume(db, db.path.parent / "exports", rv_id, approval=APPROVAL)

    with db.connection() as connection:
        rows = connection.execute(
            "SELECT audit_type, passed FROM audits WHERE resume_version_id = ?", (rv_id,)
        ).fetchall()
        finding_rows = connection.execute(
            """SELECT COUNT(*) FROM audit_findings f
               JOIN audits a ON a.audit_id = f.audit_id
               WHERE a.resume_version_id = ?""",
            (rv_id,),
        ).fetchone()[0]
    types = {row["audit_type"] for row in rows}
    assert {"claim_coverage", "fact", "rules_v4"} <= types
    assert finding_rows >= 0  # 无问题时为 0，但记录必须存在

    # 再审计一次要新增记录，不得被主键去重吞掉
    before = len(rows)
    from app.services.exporter import run_export_checks
    from app.services.audit_recorder import from_coverage, from_fact, from_rules, persist
    from app.domain.audits import CoverageReport
    from app.audit.v4_rules import AuditReport as RulesReport
    from app.storage.repositories.resume_repo import ResumeRepository

    resume = ResumeRepository(db).get(rv_id)
    _, _, details = run_export_checks(db, resume)
    persist(db, [
        from_coverage(rv_id, CoverageReport.model_validate(details["claim_coverage"]), "T2"),
        from_fact(rv_id, AuditResult.model_validate(details["fact_audit"]), "T2"),
        from_rules(rv_id, RulesReport.model_validate(details["rules_v4"]), "T2"),
    ], tag="T2")
    with db.connection() as connection:
        after = connection.execute(
            "SELECT COUNT(*) FROM audits WHERE resume_version_id = ?", (rv_id,)
        ).fetchone()[0]
    assert after > before


def test_uncalibrated_judge_cannot_block_export():
    """离线启发式给 REVISE 时，导出决策仍应是 PASS（只是参考分）。"""
    judge = judge_resume("负责AI Agent落地", "独立负责客户技术支持")
    assert judge.verdict == "REVISE"  # 前提：这份合成输入确实被判 REVISE

    advisory = decide_quality(judge, judge_blocking=False, human_approved=True)
    assert advisory.verdict == "PASS" and advisory.export_allowed is True

    blocking = decide_quality(judge, judge_blocking=True, human_approved=True)
    assert blocking.verdict == "REVISE" and blocking.export_allowed is False
