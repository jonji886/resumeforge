"""CLI（F11.2）。所有命令只调用 Core Engine 服务层（C12）。

企业级 Skill 输入契约：校验全部走**确定性脚本拦截**（文件存在性、大小、
格式、空输入、重复导入短路、调用预算），不依赖提示词约束模型行为。
输出统一带 schema_version 供 Skill 侧版本协商。

静态 HTML 报告属 Phase 3。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.audit.source_coverage import audit_source_coverage
from app.core.config import get_settings
from app.core.errors import (
    BUDGET_EXCEEDED, FACT_CONFLICT, FILE_NOT_FOUND, INPUT_REQUIRED,
    INPUT_TOO_LARGE, UNSUPPORTED_FORMAT, AuditCriticalError, ResumeForgeError,
    UnsupportedFormatError,
)
from app.core.logging import utc_now
from app.llm.adapter import LLMAdapter
from app.services.document_parser import DOCUMENT_SUFFIXES, parse_document_text
from app.services.fact_extractor import extract_facts
from app.services.fact_manager import FactManager
from app.services.jd_analyzer import analyze_jd_basic
from app.services.resume_parser import SUPPORTED_SUFFIXES, build_resume_source, parse_resume_file
from app.storage.database import Database
from app.storage.repositories import ProjectRepository, SourceRepository, WorkflowRepository

SCHEMA_VERSION = "rf-cli/2"
MAX_INPUT_BYTES = 512 * 1024  # 512KB：超限拒绝，防止整站导出被灌进简历管道


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:8].upper()}"


def _emit(payload: dict[str, Any]) -> None:
    payload.setdefault("schema_version", SCHEMA_VERSION)
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _read_input(args, what: str) -> tuple[str, str]:
    """输入预检（确定性拦截）：路径或 --text 二选一；返回 (文本, 来源描述)。"""
    inline = getattr(args, "text", None)
    path_arg = getattr(args, "path", None)
    if inline is not None and path_arg is not None:
        raise ResumeForgeError(INPUT_REQUIRED, f"{what}：--text 与文件路径只能二选一")
    if inline is not None:
        if not inline.strip():
            raise ResumeForgeError(INPUT_REQUIRED, f"{what}：--text 内容为空")
        if len(inline.encode("utf-8")) > MAX_INPUT_BYTES:
            raise ResumeForgeError(INPUT_TOO_LARGE, f"{what}：inline 文本超过 {MAX_INPUT_BYTES} 字节上限")
        return inline, "inline"
    if not path_arg:
        raise ResumeForgeError(INPUT_REQUIRED, f"{what}：必须提供文件路径或 --text")
    path = Path(path_arg).expanduser()
    if not path.exists():
        raise ResumeForgeError(FILE_NOT_FOUND, f"{what}：文件不存在 {path}", {"path": str(path)})
    if not path.is_file():
        raise ResumeForgeError(FILE_NOT_FOUND, f"{what}：路径不是文件 {path}")
    size = path.stat().st_size
    if size > MAX_INPUT_BYTES:
        raise ResumeForgeError(INPUT_TOO_LARGE,
                               f"{what}：文件 {size} 字节，超过上限 {MAX_INPUT_BYTES}", {"size": size})
    if path.suffix.lower() not in DOCUMENT_SUFFIXES:
        raise ResumeForgeError(UNSUPPORTED_FORMAT,
                               f"{what}：格式 {path.suffix or '(无扩展名)'} 不支持，请转为 Markdown / TXT")
    try:
        text = parse_document_text(path)
    except UnsupportedFormatError as error:
        raise ResumeForgeError(UNSUPPORTED_FORMAT, f"{what}：{error.message}") from error
    if not text.strip():
        raise ResumeForgeError(INPUT_REQUIRED, f"{what}：文件内容为空 {path}")
    return text, str(path)


def _run_semantic(db, settings, resume, jd_id: str, run_id: str) -> dict[str, Any]:
    """Reviewer 语义审计：独立输入组装（C6）；裁判模型未配置时显式失败（C10）。"""
    from app.audit.semantic import audit_semantic
    from app.services.fact_manager import FactManager as _FM
    from app.storage.repositories.source_repo import SourceRepository as _SR

    jd = _SR(db).get_jd(jd_id)
    if jd is None:
        raise ResumeForgeError("INVALID_JD", f"JD {jd_id} 不存在")
    manager = _FM(db)
    facts_by_ref = {}
    for bullet in resume.bullets:
        for claim in bullet.claims:
            for ref in claim.fact_refs:
                if (ref.fact_id, ref.version) not in facts_by_ref:
                    fact = manager.repo.get(ref.fact_id, ref.version)
                    if fact is not None:
                        facts_by_ref[(ref.fact_id, ref.version)] = fact
    source_text = ""
    for fact in facts_by_ref.values():
        source = _SR(db).get_resume(fact.source.source_id)
        if source is not None:
            source_text = source.raw_text
            break
    result = audit_semantic(resume, facts_by_ref, jd, source_text,
                            settings=settings, run_id=run_id)
    return result.model_dump()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="resumeforge", description="ResumeForge 命令行入口")
    subparsers = parser.add_subparsers(dest="command", required=True)

    item = subparsers.add_parser("analyze-resume", help="解析简历并提取事实（幂等：同内容重跑不重复入库）")
    item.add_argument("path", nargs="?")
    item.add_argument("--text", default=None, help="直接传入简历文本（与路径二选一）")
    item.add_argument("--project", default="default")
    item.add_argument("--source-id", default=None)

    item = subparsers.add_parser("analyze-jd", help="解析 JD 并分层（同内容重跑返回同一 jd_id）")
    item.add_argument("path", nargs="?")
    item.add_argument("--text", default=None, help="直接传入 JD 文本（与路径二选一）")
    item.add_argument("--project", default="default")
    item.add_argument("--jd-id", default=None)

    facts = subparsers.add_parser("facts", help="事实库操作")
    facts_sub = facts.add_subparsers(dest="action", required=True)
    listing = facts_sub.add_parser("list")
    listing.add_argument("--project", default="default")
    listing.add_argument("--status", default=None,
                         help="按状态过滤：extracted/pending/confirmed/batch_confirmed/inferred/rejected")
    show = facts_sub.add_parser("show")
    show.add_argument("fact_id")
    show.add_argument("--version", type=int, default=None)
    confirm = facts_sub.add_parser("confirm")
    confirm.add_argument("fact_id", nargs="?")
    confirm.add_argument("--batch", action="store_true")
    confirm.add_argument("--project", default="default")
    update = facts_sub.add_parser("update", help="修订事实内容 → 新版本（C8 修复回路入口）")
    update.add_argument("fact_id")
    update.add_argument("--content", required=True)
    update.add_argument("--note", default=None, help="用户口述依据，写入新版本 source_text 备查")
    update.add_argument("--project", default="default")
    reject = facts_sub.add_parser("reject", help="否决事实（永久禁用，C8）")
    reject.add_argument("fact_id")
    reject.add_argument("--project", default="default")
    history = facts_sub.add_parser("history", help="事实全部版本链（C3 旧版本永久可读）")
    history.add_argument("fact_id")

    affected = facts_sub.add_parser("affected", help="反查引用该事实的 Claim/简历版本（重新审计定位）")
    affected.add_argument("fact_id")

    sources_cmd = subparsers.add_parser("sources", help="已导入材料清单（缓存复用的查询前置）")
    sources_cmd.add_argument("--project", default="default")

    gaps_cmd = subparsers.add_parser("gaps", help="缺口识别（F3.1 确定性版）")
    gaps_cmd.add_argument("--jd", required=True, help="analyze-jd 返回的 jd_id")
    gaps_cmd.add_argument("--project", default="default")

    resume_cmd = subparsers.add_parser("resume", help="岗位定制简历生成（F5/F6/F7）")
    resume_sub = resume_cmd.add_subparsers(dest="resume_action", required=True)
    generate = resume_sub.add_parser("generate")
    generate.add_argument("--jd", required=True)
    generate.add_argument("--project", default="default")
    generate.add_argument("--run-id", default=None)
    generate.add_argument("--semantic", action="store_true",
                          help="追加 Reviewer 语义审计（需配置裁判模型）")

    audit_cmd = subparsers.add_parser("audit", help="对已生成简历重新执行审计")
    audit_sub = audit_cmd.add_subparsers(dest="audit_action", required=True)
    audit_run = audit_sub.add_parser("run")
    audit_run.add_argument("resume_version_id")
    audit_run.add_argument("--project", default="default")
    audit_run.add_argument("--semantic", action="store_true")

    report_cmd = subparsers.add_parser("report", help="F10.2 导出（MD+JSON，静态 HTML 属 Phase 3）")
    report_sub = report_cmd.add_subparsers(dest="report_action", required=True)
    report_export = report_sub.add_parser("export")
    report_export.add_argument("resume_version_id")
    report_export.add_argument("--project", default="default")
    report_sub.add_parser("html", help="静态 HTML 审计报告（Phase 3）")

    status = subparsers.add_parser("status", help="查看当前事实与流程状态")
    status.add_argument("--project", default="default")

    ping = subparsers.add_parser("llm-check", help="自检主模型与裁判模型端点是否可用")
    ping.add_argument("--role", choices=["main", "reviewer", "all"], default="all")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    settings.ensure_dirs()
    db = Database(settings.resolved_db_path)
    db.initialize()
    project_repo = ProjectRepository(db)

    try:
        if args.command in {"analyze-resume", "analyze-jd"}:
            project_repo.ensure(args.project, args.project, utc_now())

        if args.command == "analyze-resume":
            text, origin = _read_input(args, "简历")
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            sources = SourceRepository(db)
            manager = FactManager(db)

            # 确定性短路（缓存复用的第一道闸）：同内容已导入 → 不调 LLM、不重复入库。
            # 是否沿用这份材料由 Skill 层拿本结果向用户确认，引擎不做决定。
            prior = sources.find_resume_by_hash(args.project, text)
            if prior is not None:
                _emit({
                    "status": "unchanged",
                    "source_id": prior.source_id,
                    "content_sha256": digest[:16],
                    "next_action": "材料未变化。继续前向用户确认：是否沿用这份已导入简历。",
                })
                return 0

            source_id = args.source_id or _new_id("SRC")
            file_name = Path(origin).name if origin != "inline" else "inline.md"
            source = build_resume_source(source_id, file_name,
                                         "md" if file_name.endswith((".md", ".markdown")) else "txt",
                                         text)
            sources.save_resume(source, args.project, utc_now())
            # 进度写 stderr：stdout 必须保持纯 JSON 协议（企业契约）。
            def _progress(done: int, total: int) -> None:
                print(f"提取进度 {done}/{total} 段", file=sys.stderr, flush=True)

            facts = extract_facts(source, LLMAdapter(settings=settings),
                                  on_progress=_progress)
            summary = manager.import_facts(facts, args.project)
            report = audit_source_coverage(source, facts)
            stale = manager.stale_candidates(args.project, text, source_id)
            admitted = len(summary["auto_admitted"])
            blocked = summary["gate_blocked"]
            _emit({
                "status": "conflict" if summary["conflicts"] else "extracted",
                "source_id": source_id,
                "content_sha256": digest[:16],
                "fact_count": len(facts),
                "auto_admitted_count": admitted,
                "gate_blocked": blocked,
                "gate_note": (
                    f"{admitted} 条事实通过确定性机检自动准入（零人工确认）；"
                    f"{len(blocked)} 条未通过（数字/职责与原文不符），保持 pending "
                    "不进正式简历。如需修正：facts update <id> --content 或 reject；"
                    "缺口会在 gaps 中暴露，由追问流程补齐。"
                ) if (admitted or blocked) else None,
                "import_summary": summary,
                "coverage_status": report.coverage_status,
                "coverage_passed": report.passed,
                "missing_items": [item.model_dump() for item in report.missing_items],
                "stale_from_previous_import": stale,
                "stale_note": (
                    "以下已准入事实来自旧材料且在新简历中找不到原文支撑。"
                    "系统未自动删除（C8）：作废走 facts reject，修订走 facts update"
                    "（修订后自动重跑机检）。"
                ) if stale else None,
                "next_action": (
                    "无需人工确认事实。可直接进入：analyze-jd → gaps → resume generate。"
                    if not summary["conflicts"] else
                    "存在 fact_id 跨来源冲突，需人工处置后继续。"
                ),
            })
            if summary["conflicts"]:
                return 1
            return 0 if report.passed else 3

        if args.command == "analyze-jd":
            text, origin = _read_input(args, "JD")
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            sources = SourceRepository(db)
            existing_row = sources.find_jd_by_hash(args.project, text)
            if existing_row is not None:
                _emit({
                    "status": "unchanged",
                    "jd_id": existing_row["jd_id"],
                    "imported_at": existing_row.get("created_at"),
                    "content_sha256": digest[:16],
                    "next_action": "该 JD 已导入过。是否复用请向用户确认，禁止静默沿用旧 JD。",
                })
                return 0
            jd_id = args.jd_id or _new_id("JD")
            jd = analyze_jd_basic(text, jd_id, origin if origin != "inline" else None)
            sources.save_jd(jd, args.project, utc_now())
            _emit({
                "status": "extracted",
                "jd_id": jd_id,
                "content_sha256": digest[:16],
                "requirement_count": len(jd.requirements),
                "requirements": [item.model_dump() for item in jd.requirements],
            })
            return 0

        if args.command == "sources":
            sources = SourceRepository(db)
            resumes = sources.list_resumes(args.project)
            _emit({
                "resumes": resumes,
                "jds": sources.list_jds(args.project),
                "note": "复用以 created_at 与内容哈希为准展示给用户确认；JD 超 30 天必须提醒用户核实是否仍有效。",
            })
            return 0

        if args.command == "facts":
            manager = FactManager(db)
            if args.action == "list":
                statuses = [args.status] if getattr(args, "status", None) else None
                _emit({
                    "facts": [fact.model_dump() for fact in manager.list_facts(args.project, statuses=statuses)],
                })
                return 0
            if args.action == "show":
                _emit(manager.show(args.fact_id, args.version).model_dump())
                return 0
            if args.action == "confirm":
                if args.batch and not args.fact_id:
                    candidates = manager.list_facts(args.project, statuses=["extracted", "pending"])
                    confirmed = manager.confirm_batch([fact.fact_id for fact in candidates])
                else:
                    confirmed = [manager.confirm(args.fact_id, "batch" if args.batch else "individual")]
                _emit({"confirmed": [fact.model_dump() for fact in confirmed]})
                return 0
            if args.action == "update":
                # C8 修复回路（零人工版）：修订 → 新版本 → 立即重跑机检自动准入
                from app.domain.facts import FactSource

                current = manager.show(args.fact_id)
                source_text = args.note or current.source.source_text
                updated, violations = manager.update_and_regate(
                    args.fact_id, args.content,
                    FactSource(
                        type="user_confirmation",
                        source_id=current.source.source_id,
                        source_text=source_text,
                        source_span=current.source.source_span,
                    ),
                )
                _emit({
                    "updated": updated.model_dump(),
                    "auto_admitted": updated.status == "auto_admitted",
                    "gate_violations": violations,
                    "next_actions": (
                        [
                            f"facts affected {args.fact_id} 查看受影响的 Claim 与简历版本",
                            "对该简历版本执行 resume generate / audit run 重新审计",
                        ] if updated.status == "auto_admitted" else [
                            "机检未通过，事实保持 pending（不进正式简历）",
                            "按 gate_violations 再次 facts update 修正，或 facts reject 作废",
                        ]
                    ),
                })
                return 0
            if args.action == "reject":
                rejected = manager.reject(args.fact_id)
                affected_claims = manager.repo.affected_claims(args.fact_id)
                _emit({
                    "rejected": rejected.model_dump(),
                    "affected_claims": affected_claims,
                    "next_actions": (
                        "引用该事实的简历版本重新审计时将触发 C2 阻断；"
                        "需要交付时重新 resume generate。"
                    ),
                })
                return 0
            if args.action == "history":
                versions = []
                for version in range(1, manager.show(args.fact_id).version + 1):
                    fact = manager.repo.get(args.fact_id, version)
                    if fact is not None:
                        versions.append(fact.model_dump())
                _emit({"fact_id": args.fact_id, "versions": versions})
                return 0
            if args.action == "affected":
                claim_ids = manager.repo.affected_claims(args.fact_id)
                rows: list[dict] = []
                if claim_ids:
                    placeholders = ",".join("?" for _ in claim_ids)
                    with db.connection() as connection:
                        rows = [
                            dict(row) for row in connection.execute(
                                f"""SELECT DISTINCT b.resume_version_id, rv.audit_status
                                    FROM resume_bullets b
                                    JOIN claims c ON c.bullet_id = b.bullet_id
                                    JOIN resume_versions rv
                                         ON rv.resume_version_id = b.resume_version_id
                                    WHERE c.claim_id IN ({placeholders})""",
                                claim_ids,
                            ).fetchall()
                        ]
                _emit({
                    "fact_id": args.fact_id,
                    "affected_claims": claim_ids,
                    "affected_resume_versions": rows,
                })
                return 0

        if args.command == "status":
            manager = FactManager(db)
            grouped: dict[str, int] = {}
            for fact in manager.list_facts(args.project, include_rejected=True):
                grouped[fact.status] = grouped.get(fact.status, 0) + 1
            sources = SourceRepository(db)
            from app.storage.repositories.resume_repo import ResumeRepository

            resume_repo = ResumeRepository(db)
            versions: list[dict] = []
            with db.connection() as connection:
                rv_rows = connection.execute(
                    """SELECT resume_version_id, target_jd_id, generated_at, audit_status
                       FROM resume_versions WHERE project_id = ? AND is_archived = 0
                       ORDER BY generated_at DESC LIMIT 5""",
                    (args.project,),
                ).fetchall()
                versions = [dict(row) for row in rv_rows]
            jds = sources.list_jds(args.project)
            ready = grouped.get("confirmed", 0) + grouped.get("batch_confirmed", 0) \
                + grouped.get("auto_admitted", 0)
            blockers: list[str] = []
            if not sources.list_resumes(args.project):
                blockers.append("缺少简历：analyze-resume <resume.md> 或 --text")
            if ready == 0 and not manager.list_facts(args.project, statuses=["pending"]):
                blockers.append("无准入事实：先 analyze-resume 导入简历（导入时自动机检准入，无需人工确认）")
            if not jds:
                blockers.append("缺少 JD：必须向用户索取目标岗位 JD 后 analyze-jd，禁止代拟")
            _emit({
                "project": args.project,
                "facts_by_status": grouped,
                "admissible_count": ready,
                "gate_blocked_count": grouped.get("pending", 0),
                "resumes": sources.list_resumes(args.project),
                "jds": jds,
                "recent_resume_versions": versions,
                "runs": WorkflowRepository(db).list_runs(args.project),
                "pipeline_ready": not blockers,
                "blockers": blockers,
                "phase": "Phase 2",
            })
            return 0

        if args.command == "llm-check":
            from app.core.errors import MODEL_UNAVAILABLE
            from app.llm.schemas.health import HealthPing

            roles = ["main", "reviewer"] if args.role == "all" else [args.role]
            results = []
            for role in roles:
                entry: dict[str, Any] = {"role": role}
                try:
                    adapter = LLMAdapter(settings=settings, role=role)
                    entry.update({"base_url": adapter.base_url, "model": adapter.model})
                    started = time.monotonic()
                    reply = adapter.generate(
                        "只回 JSON：{\"ok\": true, \"note\": \"pong\"}",
                        HealthPing,
                        temperature=0,
                        max_retries=0,
                        step_id=f"llm_check_{role}",
                    )
                    entry.update({
                        "status": "ok",
                        "latency_ms": int((time.monotonic() - started) * 1000),
                        "reply_ok": getattr(reply, "ok", None),
                    })
                except (ResumeForgeError, ValueError) as error:
                    code = getattr(error, "code", MODEL_UNAVAILABLE)
                    entry.update({
                        "status": "error",
                        "code": code,
                        "message": getattr(error, "message", str(error)),
                    })
                results.append(entry)
            _emit({"results": results})
            return 0 if all(item["status"] == "ok" for item in results) else 1

        if args.command == "gaps":
            from app.services.gap_analyzer import NOTE as GAP_NOTE
            from app.services.gap_analyzer import identify_gaps
            from app.storage.repositories.source_repo import SourceRepository as _SR

            manager = FactManager(db)
            jd = _SR(db).get_jd(args.jd)
            if jd is None:
                raise ResumeForgeError("INVALID_JD", f"JD {args.jd} 不存在，请先 analyze-jd")
            admissible = manager.admissible_facts(args.project)
            pending = manager.list_facts(args.project, statuses=["extracted", "pending"])
            gaps = identify_gaps(admissible, pending, jd)
            _emit({
                "jd_id": args.jd,
                "gap_count": len(gaps),
                "gaps": [gap.model_dump() for gap in gaps],
                "note": GAP_NOTE,
            })
            return 0

        if args.command == "resume" and args.resume_action == "generate":
            from app.services.resume_generator import generate_resume

            adapter = LLMAdapter(settings=settings)
            run_id = args.run_id or _new_id("RUN")
            outcome = generate_resume(
                db, adapter, args.project, args.jd, run_id=run_id
            )
            payload: dict[str, Any] = {
                "status": "generated",
                "resume_version_id": outcome.resume.resume_version_id,
                "run_id": run_id,
                "rounds_used": outcome.rounds_used,
                "audit_status": outcome.audit_status,
                "claim_coverage_passed": outcome.claim_coverage_passed,
                "fact_audit_passed": outcome.fact_audit_passed,
                "budget_exhausted": outcome.budget_exhausted,
                "blocking_findings": outcome.blocking_findings,
                "bullets": [
                    {
                        "bullet_id": bullet.bullet_id,
                        "text": bullet.text,
                        "claims": [claim.model_dump() for claim in bullet.claims],
                    }
                    for bullet in outcome.resume.bullets
                ],
                "disclaimer": "输出只表示用户已确认的事实被使用（C4）。",
            }
            if args.semantic:
                payload["semantic_audit"] = _run_semantic(
                    db, settings, outcome.resume, args.jd, run_id
                )
            _emit(payload)
            return 0 if not outcome.blocking_findings else 3

        if args.command == "audit" and args.audit_action == "run":
            from app.services.exporter import run_export_checks
            from app.storage.repositories.resume_repo import ResumeRepository

            resume = ResumeRepository(db).get(args.resume_version_id)
            if resume is None:
                raise ResumeForgeError("INVALID_RESUME", f"简历版本 {args.resume_version_id} 不存在")
            blocking, gate_failures, details = run_export_checks(db, resume)
            payload = {
                "resume_version_id": args.resume_version_id,
                "passed": not gate_failures,
                "gate_failures": gate_failures,
                "blocking_findings": blocking,
                "audits": details,
            }
            if args.semantic:
                payload["semantic_audit"] = _run_semantic(
                    db, settings, resume, resume.target_jd_id, args.resume_version_id
                )
            _emit(payload)
            return 0 if not gate_failures else 3

        if args.command == "report" and args.report_action == "export":
            from app.services.exporter import export_resume

            _emit(export_resume(db, settings.data_dir / "exports", args.resume_version_id))
            return 0

        phase = {"report": "Phase 3"}[args.command]
        _emit({"status": "not_implemented", "phase": phase, "command": args.command})
        return 2
    except AuditCriticalError as error:
        # F10.2：门禁失败返回独立退出码，供 Skill/CI 区分"审计阻断"与"运行错误"
        _emit({"status": "blocked", **error.to_dict()})
        return 4
    except ResumeForgeError as error:
        _emit({"status": "error", **error.to_dict()})
        return 1
    except Exception as error:  # noqa: BLE001
        # 企业契约：任何未预期异常也必须以结构化 JSON 退出，杜绝 traceback 外泄
        _emit({
            "status": "error",
            "code": "INTERNAL_ERROR",
            "message": f"{type(error).__name__}: {error}",
            "next_action": "此错误非预期。请把本 JSON 原样反馈给维护者，不要重试写操作。",
        })
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
