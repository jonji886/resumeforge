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

# 追问答案入库时的 FactCategory 映射（与 interview engine._SECTIONS 同域，
# 只用于事实分类展示，不参与准入判定）。
_GAP_TO_CATEGORY = {
    "responsibility": "responsibility",
    "technical_capability": "technical_skill",
    "business_scenario": "project_experience",
    "project_scale": "metric",
    "business_result": "business_result",
    "personal_contribution": "responsibility",
    "education": "work_experience",
    "experience": "work_experience",
}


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


def _import_resume(db, settings, project: str, text: str, origin: str,
                   source_id: str | None = None) -> tuple[int, dict[str, Any]]:
    """analyze-resume 分支的核心（C12 单一实现，pipeline 复用同一路径）。"""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    sources = SourceRepository(db)
    manager = FactManager(db)

    # 确定性短路（缓存复用的第一道闸）：同内容已导入 → 不调 LLM、不重复入库。
    # 是否沿用这份材料由 Skill 层拿本结果向用户确认，引擎不做决定。
    prior = sources.find_resume_by_hash(project, text)
    if prior is not None:
        return 0, {
            "status": "unchanged",
            "source_id": prior.source_id,
            "content_sha256": digest[:16],
            "next_action": "材料未变化。继续前向用户确认：是否沿用这份已导入简历。",
        }

    sid = source_id or _new_id("SRC")
    file_name = Path(origin).name if origin != "inline" else "inline.md"
    source = build_resume_source(sid, file_name,
                                 "md" if file_name.endswith((".md", ".markdown")) else "txt",
                                 text)
    sources.save_resume(source, project, utc_now())

    # 进度写 stderr：stdout 必须保持纯 JSON 协议（企业契约）。
    def _progress(done: int, total: int) -> None:
        print(f"提取进度 {done}/{total} 段", file=sys.stderr, flush=True)

    facts = extract_facts(source, LLMAdapter(settings=settings), on_progress=_progress)
    summary = manager.import_facts(facts, project)
    report = audit_source_coverage(source, facts)
    stale = manager.stale_candidates(project, text, sid)
    admitted = len(summary["auto_admitted"])
    blocked = summary["gate_blocked"]
    payload = {
        "status": "conflict" if summary["conflicts"] else "extracted",
        "source_id": sid,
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
    }
    if summary["conflicts"]:
        return 1, payload
    return (0 if report.passed else 3), payload


def _import_jd(db, project: str, text: str, origin: str,
               jd_id: str | None = None) -> tuple[int, dict[str, Any]]:
    """analyze-jd 分支的核心（C12 单一实现，pipeline 复用同一路径）。"""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    sources = SourceRepository(db)
    existing_row = sources.find_jd_by_hash(project, text)
    if existing_row is not None:
        return 0, {
            "status": "unchanged",
            "jd_id": existing_row["jd_id"],
            "imported_at": existing_row.get("created_at"),
            "content_sha256": digest[:16],
            "next_action": "该 JD 已导入过。是否复用请向用户确认，禁止静默沿用旧 JD。",
        }
    new_id = jd_id or _new_id("JD")
    jd = analyze_jd_basic(text, new_id, origin if origin != "inline" else None)
    sources.save_jd(jd, project, utc_now())
    return 0, {
        "status": "extracted",
        "jd_id": new_id,
        "content_sha256": digest[:16],
        "requirement_count": len(jd.requirements),
        "requirements": [item.model_dump() for item in jd.requirements],
    }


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


def _run_verification(db, settings, resume, args) -> Any:
    """逐条 Claim 核验（--verify）：需要裁判模型，未配置时显式失败（C10）。"""
    from app.audit.verifier_llm import audit_resume_version

    return audit_resume_version(db, resume, settings, run_id=f"verify_{resume.resume_version_id}")


def _verification_state(db, settings, resume, requested: bool):
    """统一返回 (report, state)：未请求=NOT_RUN，执行失败=ERROR（阻断，不是通过）。"""
    from app.audit.claim_verifier import verification_status
    from app.core.errors import MODEL_UNAVAILABLE

    if not requested:
        return None, verification_status()
    if not settings.reviewer_configured:
        return None, {
            "status": "ERROR",
            "reason": "裁判模型未配置（需要 RESUMEFORGE_REVIEWER_LLM_* 三项），"
                      "Claim 核验无法执行；不等同于核验通过",
            "blocked": True,
            "code": MODEL_UNAVAILABLE,
        }
    try:
        report = _run_verification(db, settings, resume, None)
    except ResumeForgeError as error:
        return None, verification_status(
            None, requested=True, error=f"{error.code}: {error.message}"
        )
    return report, verification_status(report)


def _audit_results(db, resume, details: dict, tag: str) -> list:
    """把 run_export_checks 的 details 转成可落库的 AuditResult 列表。"""
    from app.audit.claim_verifier import VerificationReport
    from app.audit.v4_rules import AuditReport as RulesReport
    from app.domain.audits import AuditResult, CoverageReport
    from app.services.audit_recorder import (
        from_coverage, from_fact, from_rules, from_verification,
    )

    rv_id = resume.resume_version_id
    results = [
        from_coverage(rv_id, CoverageReport.model_validate(details["claim_coverage"]), tag),
        from_fact(rv_id, AuditResult.model_validate(details["fact_audit"]), tag),
        from_rules(rv_id, RulesReport.model_validate(details["rules_v4"]), tag),
    ]
    if details.get("claim_verification"):
        results.append(from_verification(
            rv_id, VerificationReport.model_validate(details["claim_verification"]), tag
        ))
    return results


def _semantic_result(payload: dict, tag: str):
    from app.domain.audits import AuditResult

    return AuditResult.model_validate(payload)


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
                         help="按状态过滤：extracted/pending/confirmed/batch_confirmed/"
                              "auto_admitted/inferred/rejected")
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

    pipeline_cmd = subparsers.add_parser(
        "pipeline", help="一键导入：analyze-resume + analyze-jd + gaps + interview build（A1 砍回合）")
    pipeline_cmd.add_argument("--resume", required=True, help="简历文件路径或 --text 的文本")
    pipeline_cmd.add_argument("--jd", required=True, help="JD 文件路径或 --text 的文本")
    pipeline_cmd.add_argument("--resume-inline", action="store_true",
                              help="--resume 参数按内联文本解释（默认按文件路径）")
    pipeline_cmd.add_argument("--jd-inline", action="store_true",
                              help="--jd 参数按内联文本解释（默认按文件路径）")
    pipeline_cmd.add_argument("--project", default="default")
    pipeline_cmd.add_argument("--resume-id", default=None,
                              help="用户确认沿用已导入简历时直接指定 source_id（跳过重复导入）")
    pipeline_cmd.add_argument("--jd-id", default=None,
                              help="用户确认沿用已导入 JD 时直接指定 jd_id（跳过重复导入）")

    gaps_cmd = subparsers.add_parser("gaps", help="缺口识别（F3.1 确定性版）")
    gaps_cmd.add_argument("--jd", required=True, help="analyze-jd 返回的 jd_id")
    gaps_cmd.add_argument("--project", default="default")

    interview_cmd = subparsers.add_parser(
        "interview", help="追问会话（结构化问题卡数据源，供 Skill 渲染界面）")
    interview_sub = interview_cmd.add_subparsers(dest="interview_action", required=True)
    iv_build = interview_sub.add_parser("build", help="按当前缺口生成追问问题并落盘会话")
    iv_build.add_argument("--jd", required=True)
    iv_build.add_argument("--project", default="default")
    iv_build.add_argument("--session", default=None,
                          help="追加到已有会话（默认新建，已问过的 requirement 不重复）")
    iv_next = interview_sub.add_parser("next", help="取当前应问的一个问题（含进度与示例）")
    iv_next.add_argument("--session", required=True)
    iv_questions = interview_sub.add_parser(
        "questions", help="一次取回本轮全部待答问题（批量渲染问题卡，A2 砍回合）")
    iv_questions.add_argument("--session", required=True)
    iv_answer_batch = interview_sub.add_parser(
        "answer-batch", help="批量记录回答并把 answered 项确定性入库（A2 砍回合）")
    iv_answer_batch.add_argument("--session", required=True)
    iv_answer_batch.add_argument("--json", required=True,
                                 help='JSON 数组：[{"question_id":"...","answer":"用户原文或null"}]，'
                                      "answer 原文一字不改，禁止代拟")
    iv_answer_batch.add_argument("--project", default="default")
    iv_answer = interview_sub.add_parser("answer", help="记录回答（确定性分类，禁止代填）")
    iv_answer.add_argument("--session", required=True)
    iv_answer.add_argument("--question", required=True)
    iv_answer.add_argument("--text", default=None,
                           help="用户回答原文；空/缺省 = skipped。禁止 Agent 代拟")
    iv_progress = interview_sub.add_parser("progress", help="会话进度与逐题状态")
    iv_progress.add_argument("--session", required=True)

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
    audit_run.add_argument("--verify", action="store_true",
                           help="追加逐条 Claim 核验（需配置裁判模型，结论可阻断导出）")

    report_cmd = subparsers.add_parser("report", help="F10.2 导出（MD+JSON，静态 HTML 属 Phase 3）")
    report_sub = report_cmd.add_subparsers(dest="report_action", required=True)
    report_export = report_sub.add_parser("export")
    report_export.add_argument("resume_version_id")
    report_export.add_argument("--project", default="default")
    report_export.add_argument("--approve", default=None,
                               help='人工审批声明，须含"确认/同意/approve"，如 "用户确认：已核对 diff"')
    report_export.add_argument("--verify", action="store_true",
                               help="追加逐条 Claim 核验（需配置裁判模型，结论可阻断导出）")

    status = subparsers.add_parser("status", help="查看当前事实与流程状态")
    status.add_argument("--project", default="default")

    ping = subparsers.add_parser("llm-check", help="自检主模型与裁判模型端点是否可用")
    ping.add_argument("--role", choices=["main", "reviewer", "all"], default="all")

    doctor = subparsers.add_parser(
        "doctor", help="环境自检：Python/依赖/配置/数据库/端点/导出目录（默认不联网、不显示密钥）")
    doctor.add_argument("--check-model", action="store_true",
                        help="额外做一次真实模型连通性探测（会产生费用，默认关闭）")
    return parser


def _doctor(args) -> int:
    """环境体检（P1-1）：默认不发送任何简历/JD，不打印密钥，只做本地检查。

    退出码：0 = READY / READY_WITH_WARNINGS；1 = 存在 FAIL（NOT_READY）。
    """
    import importlib.util
    import tempfile

    checks: list[dict[str, Any]] = []

    def add(name: str, status: str, detail: str) -> None:
        checks.append({"check": name, "status": status, "detail": detail})

    # 1. Python
    version = ".".join(str(part) for part in sys.version_info[:3])
    add("Python", "PASS" if sys.version_info >= (3, 11) else "FAIL",
        f"{version}（要求 >= 3.11）")

    # 2. 必需依赖
    missing = [name for name in ("pydantic", "pydantic_settings", "httpx")
               if importlib.util.find_spec(name) is None]
    add("Dependencies", "FAIL" if missing else "PASS",
        f"缺少：{', '.join(missing)}（pip install -r requirements.txt）" if missing
        else "pydantic / pydantic-settings / httpx 均已安装")

    # 3. 配置文件
    from app.core.config import PROJECT_ROOT

    env_file = PROJECT_ROOT / ".env"
    add("Config File", "PASS" if env_file.exists() else "WARN",
        str(env_file) if env_file.exists()
        else "未找到 .env（若用环境变量配置可忽略；可 cp .env.example .env）")

    # 4. Settings 本身能否解析
    try:
        from app.core.config import get_settings

        get_settings.cache_clear()
        settings = get_settings()
    except Exception as error:  # noqa: BLE001
        add("Settings", "FAIL", f"配置无法解析：{type(error).__name__}: {error}")
        return _emit_doctor(checks)
    add("Settings", "PASS", f"data_dir={settings.data_dir}")

    # 5. 数据目录可写
    data_dir = settings.data_dir
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=data_dir, prefix=".doctor-", delete=True):
            pass
        add("Data Directory", "PASS", f"{data_dir} 可读写")
    except OSError as error:
        add("Data Directory", "FAIL", f"{data_dir} 不可写：{error}")

    # 6. 数据库
    try:
        db = Database(settings.resolved_db_path)
        db.initialize()
        with db.connection() as connection:
            tables = connection.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
            ).fetchone()[0]
        add("Database", "PASS", f"{settings.resolved_db_path}（{tables} 张表）")
    except Exception as error:  # noqa: BLE001
        add("Database", "FAIL", f"{settings.resolved_db_path} 不可用：{type(error).__name__}: {error}")

    # 7. 主模型端点（不显示 Key）
    endpoint_ok = bool(settings.llm_base_url and settings.llm_api_key and settings.llm_model)
    add("Model Endpoint", "PASS" if endpoint_ok else "WARN",
        f"{settings.llm_base_url} · {settings.llm_model}"
        + ("" if settings.llm_api_key else " · API Key 未配置")
        if settings.llm_base_url else "未配置 RESUMEFORGE_LLM_BASE_URL（analyze-resume / resume generate 无法运行）")
    add("API Key", "PASS" if settings.llm_api_key else "WARN",
        "已配置（内容不显示）" if settings.llm_api_key else "未配置")

    # 8. 裁判模型
    add("Reviewer", "PASS" if settings.reviewer_configured else "WARN",
        f"{settings.reviewer_llm_base_url} · {settings.reviewer_llm_model}"
        if settings.reviewer_configured
        else "未配置（--semantic / --verify 不可用；确定性审计不受影响）")

    # 9. 本地模式
    if settings.local_only:
        add("Local Only", "PASS", "已开启：模型请求只允许本机 loopback 端点")
    else:
        add("Local Only", "WARN",
            "未开启：若使用云端模型，与本机模型的材料离开本机，属预期行为")

    # 10. 导出目录
    exports = settings.data_dir / "exports"
    try:
        exports.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=exports, prefix=".doctor-", delete=True):
            pass
        add("Export Directory", "PASS", f"{exports} 可写")
    except OSError as error:
        add("Export Directory", "FAIL", f"{exports} 不可写：{error}")

    # 11. 可选解析依赖
    optional = {name: importlib.util.find_spec(module) is not None
                for name, module in (("pypdf", "pypdf"), ("python-docx", "docx"))}
    installed = [name for name, ok in optional.items() if ok]
    add("Optional Parsers", "PASS" if installed else "WARN",
        f"已安装：{', '.join(installed)}（支持 PDF/DOCX 输入）" if installed
        else "未安装 pypdf / python-docx（DOCX/PDF 输入不可用，请转 Markdown/TXT）")

    # 12. 可选：真实连通性探测（会花钱，默认关闭）
    if getattr(args, "check_model", False):
        if not endpoint_ok:
            add("Model Connectivity", "WARN", "端点未配置，跳过探测")
        else:
            from app.llm.schemas.health import HealthPing

            try:
                adapter = LLMAdapter(settings=settings)
                adapter.generate("只回 JSON：{\"ok\": true, \"note\": \"pong\"}",
                                 HealthPing, temperature=0, max_retries=0,
                                 step_id="doctor_check_model")
                add("Model Connectivity", "PASS",
                    f"{adapter.base_url} · {adapter.model} 响应正常")
            except ResumeForgeError as error:
                add("Model Connectivity", "FAIL", f"{error.code}: {error.message}")

    return _emit_doctor(checks)


def _emit_doctor(checks: list[dict[str, Any]]) -> int:
    statuses = {item["status"] for item in checks}
    result = ("NOT_READY" if "FAIL" in statuses
              else "READY_WITH_WARNINGS" if "WARN" in statuses else "READY")
    _emit({
        "status": result.lower(),
        "result": result,
        "checks": checks,
        "counts": {level: sum(1 for item in checks if item["status"] == level)
                   for level in ("PASS", "WARN", "FAIL")},
        "note": "doctor 默认不发送简历/JD、不显示密钥；--check-model 才做一次真实请求。",
    })
    return 1 if "FAIL" in statuses else 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # doctor 必须在建库/建目录之前跑：环境本身坏了也要能体检并给出可读结果。
    if args.command == "doctor":
        try:
            return _doctor(args)
        except Exception as error:  # noqa: BLE001
            _emit({"status": "error", "code": "INTERNAL_ERROR",
                   "message": f"{type(error).__name__}: {error}"})
            return 1
    settings = get_settings()
    settings.ensure_dirs()
    db = Database(settings.resolved_db_path)
    db.initialize()
    project_repo = ProjectRepository(db)

    try:
        if args.command in {"analyze-resume", "analyze-jd", "pipeline"}:
            project_repo.ensure(args.project, args.project, utc_now())

        if args.command == "pipeline":
            from app.services.gap_analyzer import NOTE as GAP_NOTE
            from app.services.gap_analyzer import identify_gaps
            from app.interview.engine import InterviewSession, build_questions, save_session
            from app.interview.engine import session_progress as iv_progress

            def _material(value: str, is_text: bool, what: str) -> tuple[str, str]:
                if is_text:
                    if not value.strip():
                        raise ResumeForgeError(INPUT_REQUIRED, f"{what}：内联文本为空")
                    return value, "inline"
                return _read_input(argparse.Namespace(text=None, path=value), what)

            resume_text, resume_origin = _material(args.resume, args.resume_inline, "简历")
            jd_text, jd_origin = _material(args.jd, args.jd_inline, "JD")
            digest_r = hashlib.sha256(resume_text.encode("utf-8")).hexdigest()
            digest_j = hashlib.sha256(jd_text.encode("utf-8")).hexdigest()
            sources = SourceRepository(db)

            reuse_source_id = args.resume_id
            reuse_jd_id = args.jd_id
            # R2 缓存确认：pipeline 不替用户决定沿用。命中哈希且调用方未带
            # --resume-id/--jd-id 确认参数时，一次性收集全部需确认的材料后短路，
            # Skill 层一轮问清；确认后带 id 重跑（因哈希命中零 LLM 调用）。
            needs: dict[str, Any] = {}
            if reuse_source_id is None:
                prior = sources.find_resume_by_hash(args.project, resume_text)
                if prior is not None:
                    needs["resume"] = {"source_id": prior.source_id,
                                       "content_sha256": digest_r[:16]}
            if reuse_jd_id is None:
                prior_jd = sources.find_jd_by_hash(args.project, jd_text)
                if prior_jd is not None:
                    needs["jd"] = {"jd_id": prior_jd["jd_id"],
                                   "imported_at": prior_jd.get("created_at"),
                                   "content_sha256": digest_j[:16]}
            if needs:
                hints = []
                if "resume" in needs:
                    hints.append(f"简历沿用请带 --resume-id {needs['resume']['source_id']}")
                if "jd" in needs:
                    hints.append(f"JD 沿用请带 --jd-id {needs['jd']['jd_id']}")
                _emit({
                    "status": "needs_confirmation",
                    "needs_confirmation": needs,
                    "next_action": "以下材料此前已导入，向用户确认是否沿用；"
                                   "确认沿用则带对应 id 参数重跑 pipeline（零 LLM 调用），"
                                   "提供新材料则去掉该 id 照常导入。" + "；".join(hints),
                })
                return 0

            # 已确认沿用路径：给定 id 的材料不重导
            if reuse_source_id is not None:
                manager = FactManager(db)
                admitted_n = len(manager.admissible_facts(args.project))
                resume_step = {"status": "reused", "source_id": reuse_source_id,
                               "admissible_count": admitted_n}
                r_code = 0
            else:
                r_code, resume_step = _import_resume(db, settings, args.project,
                                                     resume_text, resume_origin)
            if r_code == 1:
                _emit({"status": "error", "code": "FACT_CONFLICT",
                       "stage": "resume", "detail": resume_step})
                return 1
            jd_step: dict[str, Any]
            if reuse_jd_id is not None:
                jd_step = {"status": "reused", "jd_id": reuse_jd_id}
            else:
                _, jd_step = _import_jd(db, args.project, jd_text, jd_origin)

            jd = sources.get_jd(jd_step["jd_id"])
            if jd is None:
                raise ResumeForgeError("INVALID_JD", f"JD {jd_step['jd_id']} 不存在")
            manager = FactManager(db)
            gaps = identify_gaps(manager.admissible_facts(args.project),
                                 manager.list_facts(args.project, statuses=["extracted", "pending"]),
                                 jd)
            session = None
            if gaps:
                questions = build_questions(gaps, jd.requirements)
                session = InterviewSession(session_id=_new_id("IVS"), questions=questions)
                save_session(session)
            _emit({
                "status": "ready" if gaps else "no_gaps",
                "resume": resume_step,
                "jd": jd_step,
                "gap_count": len(gaps),
                "gaps": [g.model_dump() for g in gaps],
                "session_id": session.session_id if session else None,
                "interview_progress": iv_progress(session) if session else None,
                "gap_note": GAP_NOTE,
                "coverage_warning": (
                    "简历原文覆盖审计未通过（见 resume.coverage_status / missing_items）；"
                    "生成前建议先处理，否则缺口清单可能不完整。"
                    if r_code == 3 else None
                ),
                "next_action": (
                    f"interview questions --session {session.session_id} 一次取回全部问题渲染问题卡。"
                    if session else
                    "无缺口，可直接 resume generate --jd " + jd_step["jd_id"]
                ),
            })
            return 0

        if args.command == "analyze-resume":
            text, origin = _read_input(args, "简历")
            code, payload = _import_resume(db, settings, args.project, text, origin,
                                           args.source_id)
            _emit(payload)
            return code

        if args.command == "analyze-jd":
            text, origin = _read_input(args, "JD")
            code, payload = _import_jd(db, args.project, text, origin, args.jd_id)
            _emit(payload)
            return code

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

        if args.command == "interview":
            from app.interview.engine import (
                InterviewSession, build_questions, load_session, next_question,
                record_answer, round_questions, save_session, session_progress,
            )
            from app.services.gap_analyzer import identify_gaps
            from app.storage.repositories.source_repo import SourceRepository as _SR

            if args.interview_action == "build":
                jd = _SR(db).get_jd(args.jd)
                if jd is None:
                    raise ResumeForgeError("INVALID_JD", f"JD {args.jd} 不存在，请先 analyze-jd")
                manager = FactManager(db)
                admissible = manager.admissible_facts(args.project)
                pending_facts = manager.list_facts(args.project, statuses=["extracted", "pending"])
                gaps = identify_gaps(admissible, pending_facts, jd)
                if args.session:
                    try:
                        session = load_session(args.session)
                    except FileNotFoundError:
                        raise ResumeForgeError("SESSION_NOT_FOUND",
                                               f"追问会话 {args.session} 不存在")
                    questions = build_questions(gaps, jd.requirements,
                                                already_asked=session.asked_requirement_ids)
                    session.questions.extend(questions)
                else:
                    questions = build_questions(gaps, jd.requirements)
                    session = InterviewSession(
                        session_id=_new_id("IVS"), questions=questions)
                save_session(session)
                _emit({
                    "session_id": session.session_id,
                    "new_question_count": len(questions),
                    "total_questions": len(session.questions),
                    "progress": session_progress(session),
                    "next_action": "interview questions 一次取回本轮问题渲染问题卡，回答走 answer-batch（原文入库）；用户要求一题一答时才用 next/answer。",
                })
                return 0

            try:
                session = load_session(args.session)
            except FileNotFoundError:
                raise ResumeForgeError("SESSION_NOT_FOUND",
                                       f"追问会话 {args.session} 不存在，请先 interview build")
            if args.interview_action == "next":
                question = next_question(session)
                save_session(session)
                remaining = sum(1 for q in session.questions if q.status == "pending")
                _emit({
                    "session_id": session.session_id,
                    "question": question.model_dump() if question else None,
                    "progress": session_progress(session),
                    "note": None if question else (
                        "追问已达轮次上限或无待答问题，可进入生成。" if not remaining else
                        f"仍有 {remaining} 个缺口因轮次容量未问到，将按现有事实生成并在"
                        "审计报告中标注为未追问缺口。"),
                })
                return 0
            if args.interview_action == "questions":
                batch = round_questions(session)
                save_session(session)
                _emit({
                    "session_id": session.session_id,
                    "questions": [q.model_dump() for q in batch],
                    "progress": session_progress(session),
                    "note": (None if batch else
                             ("追问已达轮次上限或无待答问题，可进入生成。" if not
                              any(q.status == "pending" for q in session.questions) else
                              f"仍有 {sum(1 for q in session.questions if q.status == 'pending')}"
                              " 个缺口因轮次容量（2 轮 × 每轮 3 题）未问到，将按现有事实"
                              "生成并在审计报告中标注为未追问缺口；可先生成，再针对残留"
                              "缺口单独补充追问。")),
                    "next_action": (
                        "一次性渲染全部问题卡；用户作答走 answer-batch，"
                        "回答原文一字不改。" if batch else None),
                })
                return 0
            if args.interview_action == "answer-batch":
                try:
                    items = json.loads(args.json)
                except ValueError as error:
                    raise ResumeForgeError("INPUT_REQUIRED",
                                           f"--json 不是合法 JSON: {error}") from error
                if not isinstance(items, list) or not items:
                    raise ResumeForgeError("INPUT_REQUIRED",
                                           "--json 必须是非空数组 [{question_id, answer}]")
                from app.domain.facts import Fact, FactSource
                from app.services.resume_parser import build_resume_source

                manager = FactManager(db)
                sources_repo = SourceRepository(db)
                # 追问回答作为独立材料行登记（facts.source_id 外键需要，
                # 同时保留"来自追问而非简历原文"的可追溯性）。
                if sources_repo.get_resume(session.session_id) is None:
                    sources_repo.save_resume(
                        build_resume_source(session.session_id, "interview_answers.txt",
                                            "txt", "（追问回答材料，逐题登记）"),
                        args.project, utc_now())
                results: list[dict[str, Any]] = []
                for item in items:
                    qid = item.get("question_id")
                    raw_answer = item.get("answer")
                    try:
                        question = record_answer(session, qid, raw_answer)
                    except ValueError:
                        results.append({"question_id": qid, "status": "INVALID_ID",
                                        "note": "问题不存在（会话可能已被并行修改），跳过"})
                        continue
                    entry: dict[str, Any] = {
                        "question_id": qid,
                        "requirement_id": question.requirement_id,
                        "status": question.status,
                    }
                    if question.status == "answered" and question.answer:
                        text = question.answer
                        fact_id = (f"{session.session_id}.{qid}.F"
                                   f"{hashlib.sha1(text.encode('utf-8')).hexdigest()[:8].upper()}")
                        now = utc_now()
                        fact = Fact(
                            fact_id=fact_id, version=1, content=text,
                            category=_GAP_TO_CATEGORY.get(question.gap_type,
                                                           "responsibility"),
                            status="extracted",
                            source=FactSource(
                                type="user_confirmation",
                                source_id=session.session_id,
                                source_text=text,  # 用户口述原文即底稿（C4：备查）
                                source_span=f"追问回答:{question.requirement_id}",
                            ),
                            created_at=now, updated_at=now,
                        )
                        try:
                            # import_facts 一步完成 created → extract_gate 机检
                            # → auto_admitted/pending（C2' 零人工口径）。
                            summary = manager.import_facts([fact], args.project)
                            entry["fact_id"] = fact_id
                            if summary["auto_admitted"]:
                                entry["fact_status"] = "auto_admitted"
                            elif summary["gate_blocked"]:
                                entry["fact_status"] = "pending"
                                entry["gate_violations"] = summary["gate_blocked"][0]["violations"]
                            elif summary["deduped"]:
                                entry["fact_status"] = "deduped"
                            elif summary["conflicts"]:
                                entry["fact_status"] = "conflict"
                        except ResumeForgeError as error:
                            entry["fact_status"] = "error"
                            entry["fact_error"] = {"code": error.code,
                                                   "message": error.message}
                        # 答案入库后原样保留在会话（record_answer 已存 answer 字段），
                        # 不因为入库失败而回滚问题状态——状态与事实分离（C8）。
                    results.append(entry)
                save_session(session)
                facts_now = len(manager.admissible_facts(args.project))
                _emit({
                    "session_id": session.session_id,
                    "results": results,
                    "progress": session_progress(session),
                    "admissible_count": facts_now,
                    "next_action": (
                        "如仍有 pending 问题：interview questions 取下一轮；"
                        "全部处理完可直接 resume generate。"
                        if session_progress(session)["pending"] else
                        "追问全部处理完毕，可直接 resume generate。"),
                })
                return 0
            if args.interview_action == "answer":
                try:
                    question = (record_answer(session, args.question, args.text)
                                if args.text is not None
                                else record_answer(session, args.question, None))
                except ValueError as error:
                    raise ResumeForgeError("QUESTION_NOT_FOUND", str(error))
                save_session(session)
                _emit({
                    "session_id": session.session_id,
                    "question_id": question.question_id,
                    "status": question.status,
                    "progress": session_progress(session),
                    "next_action": (
                        "把本回答原文走 facts update/重新导入入库（note 保留原始回答）。"
                        if question.status == "answered" else
                        "该回答未入库（回避/跳过/模糊），禁止代拟补全。"
                        "needs_clarification 可追问，单题上限 2 次。"
                    ),
                })
                return 0
            if args.interview_action == "progress":
                _emit({
                    "session_id": session.session_id,
                    "progress": session_progress(session),
                    "questions": [q.model_dump() for q in session.questions],
                })
                return 0
            raise ResumeForgeError("INPUT_REQUIRED", f"未知 interview 子命令: {args.interview_action}")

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
                "rules_v4_passed": outcome.rules_v4_passed,
                "budget_exhausted": outcome.budget_exhausted,
                "blocking_findings": outcome.blocking_findings,
                "audit_summary": {
                    "claim_coverage": "PASS" if outcome.claim_coverage_passed else "FAIL",
                    "fact_audit": "PASS" if outcome.fact_audit_passed else "FAIL",
                    "rules_v4": "PASS" if outcome.rules_v4_passed else "FAIL",
                    # 生成阶段不跑 Claim 核验与 HR 评审：如实标 NOT_RUN，禁止说成通过。
                    "claim_verification": {
                        "status": "NOT_RUN",
                        "reason": "生成阶段不执行逐条核验；导出时可加 --verify（需裁判模型）",
                        "blocked": False,
                    },
                },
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
            from app.services.audit_recorder import from_coverage, from_fact, from_rules, persist
            from app.services.exporter import run_export_checks
            from app.storage.repositories.resume_repo import ResumeRepository

            resume = ResumeRepository(db).get(args.resume_version_id)
            if resume is None:
                raise ResumeForgeError("INVALID_RESUME", f"简历版本 {args.resume_version_id} 不存在")
            verification, v_state = _verification_state(
                db, settings, resume, getattr(args, "verify", False)
            )
            blocking, gate_failures, details = run_export_checks(
                db, resume, verification, v_state
            )
            tag = f"AUDIT{_new_id('R')[-4:]}"
            stored = persist(db, _audit_results(db, resume, details, tag), tag=tag)
            payload = {
                "resume_version_id": args.resume_version_id,
                "passed": not gate_failures,
                "gate_failures": gate_failures,
                "blocking_findings": blocking,
                "audit_summary": details["audit_summary"],
                "audits": details,
                "audit_records": stored,
                "note": "审计结果已落库并与该简历版本绑定；audits 表保留历史。"
                        "claim_verification 的 NOT_RUN / SKIPPED / ERROR 均不等于通过。",
            }
            if args.semantic:
                semantic = _run_semantic(
                    db, settings, resume, resume.target_jd_id, args.resume_version_id
                )
                payload["semantic_audit"] = semantic
                persist(db, [_semantic_result(semantic, tag)], tag=tag)
            _emit(payload)
            return 0 if not gate_failures else 3

        if args.command == "report" and args.report_action == "export":
            from app.audit.claim_verifier import verification_status
            from app.services.exporter import export_resume
            from app.storage.repositories.resume_repo import ResumeRepository

            verification, v_state = None, None
            if getattr(args, "verify", False):
                resume = ResumeRepository(db).get(args.resume_version_id)
                if resume is None:
                    raise ResumeForgeError("INVALID_RESUME",
                                           f"简历版本 {args.resume_version_id} 不存在")
                verification, v_state = _verification_state(db, settings, resume, True)
                if v_state.get("status") == "ERROR":
                    # 请求了核验却跑不了：阻断导出并给出明确原因，不当作通过。
                    raise AuditCriticalError(
                        [{
                            "gate": "claim_verification_error",
                            "detail": v_state["reason"],
                        }],
                        extra={"claim_verification": v_state},
                        message="Claim 核验执行失败，禁止导出",
                    )
            else:
                v_state = verification_status()

            _emit(export_resume(
                db, settings.data_dir / "exports", args.resume_version_id,
                approval=args.approve, verification=verification,
                verification_meta=v_state,
            ))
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
