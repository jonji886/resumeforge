"""Phase 1 节点：每个节点是独立函数，不依赖状态机实现（PRD 7.4）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from app.audit.source_coverage import audit_source_coverage
from app.core.errors import FACT_NOT_CONFIRMED, ResumeForgeError
from app.core.logging import utc_now
from app.services.fact_extractor import extract_facts
from app.services.fact_manager import FactManager
from app.services.jd_analyzer import analyze_jd_basic
from app.services.resume_parser import parse_resume_file
from app.storage.database import Database
from app.storage.repositories.source_repo import SourceRepository

Node = Callable[[dict[str, Any]], dict[str, Any]]


def build_phase1_nodes(db: Database, adapter: Any) -> dict[str, Node]:
    sources = SourceRepository(db)
    facts_service = FactManager(db)

    def parse_resume(context: dict[str, Any]) -> dict[str, Any]:
        source = parse_resume_file(Path(context["resume_path"]), context["source_id"])
        sources.save_resume(source, context["project_id"], utc_now())
        return {"source_id": source.source_id}

    def extract(context: dict[str, Any]) -> dict[str, Any]:
        source = sources.get_resume(context["source_id"])
        if source is None:
            raise ResumeForgeError(FACT_NOT_CONFIRMED, "原始简历不存在，请先执行解析")
        facts = extract_facts(source, adapter, run_id=context["run_id"])
        facts_service.save_extracted(facts, context["project_id"])
        return {"fact_ids": [fact.fact_id for fact in facts]}

    def coverage(context: dict[str, Any]) -> dict[str, Any]:
        source = sources.get_resume(context["source_id"])
        if source is None:
            raise ResumeForgeError(FACT_NOT_CONFIRMED, "原始简历不存在")
        facts = [facts_service.show(fact_id) for fact_id in context["fact_ids"]]
        report = audit_source_coverage(source, facts)
        return {
            "coverage_passed": report.passed,
            "coverage_status": report.coverage_status,
            "coverage_missing": [item.missing_concept or "" for item in report.missing_items],
        }

    def build_facts(context: dict[str, Any]) -> dict[str, Any]:
        if not context.get("coverage_passed"):
            raise ResumeForgeError(
                FACT_NOT_CONFIRMED,
                "Source Coverage 检出高严重度遗漏，需重新提取或用户确认后才能建库",
            )
        facts = facts_service.list_facts(context["project_id"], statuses=["extracted"])
        return {"initial_fact_count": len(facts)}

    def analyze_jd(context: dict[str, Any]) -> dict[str, Any]:
        path = Path(context["jd_path"])
        if path.suffix.lower() not in {".md", ".markdown", ".txt"}:
            raise ResumeForgeError(FACT_NOT_CONFIRMED, "JD 格式暂不支持，请转为 Markdown / TXT")
        jd = analyze_jd_basic(path.read_text(encoding="utf-8"), context["jd_id"], str(path))
        sources.save_jd(jd, context["project_id"], utc_now())
        return {"jd_id": jd.jd_id, "requirement_count": len(jd.requirements)}

    return {
        "parse_resume": parse_resume,
        "extract_facts": extract,
        "source_coverage": coverage,
        "build_initial_facts": build_facts,
        "analyze_jd": analyze_jd,
    }


def build_phase2_nodes(db: Database, adapter: Any) -> dict[str, Node]:
    """Phase 2 节点：生成、审计、导出（⑨–⑮）。业务逻辑全部复用服务层（C12）。"""

    def identify_gaps_node(context: dict[str, Any]) -> dict[str, Any]:
        from app.services.gap_analyzer import identify_gaps
        from app.storage.repositories.source_repo import SourceRepository as SR

        jd = SR(db).get_jd(context["jd_id"])
        if jd is None:
            raise ResumeForgeError(FACT_NOT_CONFIRMED, "JD 不存在，请先执行 analyze_jd")
        manager = FactManager(db)
        admissible = manager.admissible_facts(context["project_id"])
        pending = manager.list_facts(context["project_id"], statuses=["extracted", "pending"])
        gaps = identify_gaps(admissible, pending, jd)
        return {"gap_ids": [gap.gap_id for gap in gaps]}

    def generate_node(context: dict[str, Any]) -> dict[str, Any]:
        from app.services.resume_generator import generate_resume

        outcome = generate_resume(
            db, adapter, context["project_id"], context["jd_id"],
            run_id=context["run_id"],
        )
        return {
            "resume_version_id": outcome.resume.resume_version_id,
            "generation_audit_status": outcome.audit_status,
            "generation_rounds": outcome.rounds_used,
            "generation_blocking": outcome.blocking_findings,
        }

    def claim_coverage_node(context: dict[str, Any]) -> dict[str, Any]:
        from app.audit.claim_coverage import audit_claim_coverage
        from app.storage.repositories.resume_repo import ResumeRepository

        resume = ResumeRepository(db).get(context["resume_version_id"])
        if resume is None:
            raise ResumeForgeError(FACT_NOT_CONFIRMED, "简历版本不存在")
        manager = FactManager(db)
        facts_by_ref = {}
        for ref in resume.used_fact_versions:
            fact = manager.repo.get(ref.fact_id, ref.version)
            if fact is not None:
                facts_by_ref[(ref.fact_id, ref.version)] = fact
        report = audit_claim_coverage(resume, facts_by_ref)
        return {
            "claim_coverage_passed": report.passed,
            "claim_coverage_status": report.coverage_status,
        }

    def fact_audit_node(context: dict[str, Any]) -> dict[str, Any]:
        from app.audit.fact_audit import audit_facts
        from app.storage.repositories.resume_repo import ResumeRepository

        resume = ResumeRepository(db).get(context["resume_version_id"])
        if resume is None:
            raise ResumeForgeError(FACT_NOT_CONFIRMED, "简历版本不存在")
        manager = FactManager(db)
        facts_by_ref = {}
        for ref in resume.used_fact_versions:
            fact = manager.repo.get(ref.fact_id, ref.version)
            if fact is not None:
                facts_by_ref[(ref.fact_id, ref.version)] = fact
        result = audit_facts(resume, facts_by_ref)
        return {
            "fact_audit_passed": result.passed,
            "fact_audit_risk": result.risk_level,
        }

    def export_gate_node(context: dict[str, Any]) -> dict[str, Any]:
        from app.services.exporter import run_export_checks
        from app.storage.repositories.resume_repo import ResumeRepository

        if not context.get("claim_coverage_passed") or not context.get("fact_audit_passed"):
            raise ResumeForgeError(
                FACT_NOT_CONFIRMED, "确定性审计未通过，禁止导出（F10.2）"
            )
        resume = ResumeRepository(db).get(context["resume_version_id"])
        if resume is None:
            raise ResumeForgeError(FACT_NOT_CONFIRMED, "简历版本不存在")
        blocking, gate_failures, _ = run_export_checks(db, resume)
        if gate_failures:
            raise ResumeForgeError(
                FACT_NOT_CONFIRMED, f"导出门禁失败：{[g['gate'] for g in gate_failures]}"
            )
        return {"export_allowed": True}

    return {
        "identify_gaps": identify_gaps_node,
        "generate_resume": generate_node,
        "claim_coverage": claim_coverage_node,
        "fact_audit": fact_audit_node,
        "export_gate": export_gate_node,
    }
