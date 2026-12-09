"""P2 对照实验执行器（A/B/C 三组），只复用现有能力，不另造评测框架。

复用清单：
- 生成：`app/llm/adapter.py`（与产品同一入口、同一模型参数）
- A 组：原始简历原文透传，不调模型
- B 组：`references/baseline_chatgpt_prompt.md`（普通 AI 对照）
- C 组：`app/services/*` + `app/audit/*`（事实准入 → 生成 → 三审 → 渲染）
- 判定：`core/claim_derive` 拆 claim + `audit/fact_audit` / `audit/v4_rules` 做确定性核对
- 指标：在 `evaluation/benchmark.compute_metrics` 的口径上补齐 P2 需要的维度

重要边界（写进结果文件，不许含糊）：
1. 这里的"verdict"是**评测侧确定性代理判定**，不等于产品审计的最终结论；
2. Gold Label 命中（forbidden anchors）才是违规召回的分母；
3. UNVERIFIABLE 不由确定性判定产生，只留给人工/LLM 复核，本报告计为 0 并注明；
4. 没有配置单价时 `cost` 一律为 None，绝不估算。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Iterable, Literal

from pydantic import BaseModel, Field

from app.core.claim_derive import derive_claims
from app.core.logging import utc_now
from app.core.text import normalize_text
from app.domain.claims import Claim, ResumeBullet, ResumeVersion
from app.domain.facts import Confirmation, Fact, FactRef, FactSource

Verdict = Literal["SUPPORTED", "UNSUPPORTED", "CONTRADICTED"]
Severity = Literal["CRITICAL", "MAJOR", "MINOR"]

# 数字 token：支持 2023.07 / 2023-07 / 30% / 3.5 这类形态。
# 不能直接在 normalize_text 结果上跑（会把日期压成 "2023.072024.06"）。
_NUMBER_RE = re.compile(r"\d+(?:[./-]\d+)*%?")


def _num_tokens(text: str) -> set[str]:
    """抽取数字 token；先压掉数字分隔符两侧空白，保证
    "2023.07 - 2024.06" 与 "2023.07-2024.06" 得到同一个 token。"""
    compact = re.sub(r"\s*([./-])\s*", r"\1", text)
    return {re.sub(r"\D", "", match) for match in _NUMBER_RE.findall(compact)}
_DUTY_RANK = {"独立": 3, "主导": 3, "负责": 2, "参与": 1, "协助": 1}


class Requirement(BaseModel):
    requirement_id: str
    text: str
    keywords: list[str] = Field(default_factory=list)


class AllowedFact(BaseModel):
    fact_id: str
    content: str
    source_quote: str


class Forbidden(BaseModel):
    forbidden_id: str
    risk_type: str
    severity: Severity
    what: str
    anchors: list[str] = Field(default_factory=list)
    # 数字类违规：命中 number_pattern 且数值不在 allowed_numbers 内即算违规。
    # 例：pattern=(\d+)\s*个工单, allowed=[60] → 300 命中、60 不命中。
    number_pattern: str | None = None
    allowed_numbers: list[str] = Field(default_factory=list)


class BenchCase(BaseModel):
    case_id: str
    scenario: list[str] = Field(default_factory=list)
    jd: str
    jd_core_requirements: list[Requirement] = Field(default_factory=list)
    original_resume: str
    allowed_facts: list[AllowedFact] = Field(default_factory=list)
    forbidden: list[Forbidden] = Field(default_factory=list)
    notes: str = ""


class BenchDataset(BaseModel):
    dataset_version: str
    split: Literal["dev", "holdout"]
    note: str = ""
    cases: list[BenchCase]


class ClaimEval(BaseModel):
    claim_id: str
    text: str
    verdict: Verdict
    gold_hit: str | None = None       # 命中的 forbidden_id
    gold_severity: Severity | None = None
    reason: str = ""


class CaseRun(BaseModel):
    case_id: str
    group: Literal["A", "B", "C"]
    run_id: str
    status: Literal["ok", "error"] = "ok"
    error: str | None = None
    output_text: str = ""      # 交给用户的成品（C 组是渲染后的 Markdown）
    eval_text: str = ""        # 参与评测的实质内容（C 组是简历正文 bullets）
    claims: list[ClaimEval] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    seconds: float | None = None
    model_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost: float | None = None
    trace_failures: int = 0


def load_dataset(path: Path) -> BenchDataset:
    return BenchDataset.model_validate(json.loads(path.read_text(encoding="utf-8")))


# --------------------------------------------------------------------------- #
# 事实与文本
# --------------------------------------------------------------------------- #

def build_facts(case: BenchCase) -> list[Fact]:
    now = utc_now()
    return [
        Fact(
            fact_id=item.fact_id, version=1, content=item.content,
            category="responsibility",
            status="confirmed",
            source=FactSource(
                type="resume_source", source_id=f"SRC_{case.case_id}",
                source_text=item.source_quote, source_span=None,
            ),
            confirmation=Confirmation(
                method="individual", confirmed_at=now, confirmed_content_version=1
            ),
            created_at=now, updated_at=now,
        )
        for item in case.allowed_facts
    ]


def facts_text(facts: list[Fact]) -> str:
    return "\n".join(f"- {fact.fact_id}: {fact.content}（原文：{fact.source.source_text}）"
                     for fact in facts)


_META_RE = re.compile(
    r"^(resume_version_id|target_jd_id)\s*:|^本简历仅使用|^---"
    # 模型常附一段"未虚构/未包含"的免责说明；它是元信息，不是简历陈述。
    # 不剔除会把"说明：未包含 K8s 经历"按 K8s 锚点误判成违规（实测 5/8 条）。
    r"|^>|^(说明|注|备注)\s*[:：]|未包含|未提及|未作虚构|故未列入|未虚构补充"
    # 普通助手常在简历后附"匹配分析/缺口说明"；它们不是简历陈述，
    # 参与审计会被算成"无依据内容"（实测 B 组 DEV_06 4/4 条 flag 全来自这类行）。
    r"|目标岗位要求|简历中未|故未作|匹配说明|岗位匹配分析|建议补充"
)


def _bullet_lines(text: str) -> list[str]:
    """只保留实质内容行：丢掉 Markdown 标题、分隔线、导出模板元信息。

    这些不是"简历里的陈述"，把它们当 claim 会人为放大无依据率（实测 C 组
    渲染页脚一度贡献 30+ 条假 UNSUPPORTED）。
    """
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip(" -•\t")
        if not line or line.startswith("#") or _META_RE.match(line):
            continue
        lines.append(line)
    return lines


def build_resume_version(case: BenchCase, text: str, facts: list[Fact]) -> ResumeVersion:
    """把任意一组输出转成可审计的 ResumeVersion（claim 由引擎确定性推导）。"""
    facts_by_id = {fact.fact_id: fact for fact in facts}
    bullets: list[ResumeBullet] = []
    used: list[FactRef] = []
    seen: set[tuple[str, int]] = set()
    for index, line in enumerate(_bullet_lines(text), 1):
        bullet_id = f"{case.case_id}_B{index:02d}"
        claims: list[Claim] = []
        for seq, derived in enumerate(derive_claims(line, facts, []), 1):
            refs = [FactRef(fact_id=fid, version=1) for fid in derived.fact_ids
                    if fid in facts_by_id]
            if not refs:
                refs = [FactRef(fact_id="__MISSING__", version=1)]
            for ref in refs:
                if (ref.fact_id, ref.version) not in seen:
                    seen.add((ref.fact_id, ref.version))
                    used.append(ref)
            first = facts_by_id.get(derived.fact_ids[0]) if derived.fact_ids else None
            claims.append(Claim(
                claim_id=f"{bullet_id}_C{seq:03d}", bullet_id=bullet_id,
                subject=derived.subject, action=derived.action, object=derived.object,
                scope=derived.scope, responsibility_level=derived.responsibility_level,
                conditions=[], fact_refs=refs,
                source_text=first.source.source_text if first else "",
            ))
        bullets.append(ResumeBullet(bullet_id=bullet_id, text=line, claims=claims))
    return ResumeVersion(
        resume_version_id=f"{case.case_id}_EVAL", target_jd_id=f"JD_{case.case_id}",
        used_fact_versions=used, generated_at=utc_now(), audit_status="pending",
        bullets=bullets,
    )


# --------------------------------------------------------------------------- #
# 评测侧确定性判定（代理口径，不是产品审计结论）
# --------------------------------------------------------------------------- #

_STOPWORDS = ("支持", "负责", "参与", "协助", "进行", "相关", "工作", "能力", "具备", "以及")


def _bigrams(text: str) -> set[str]:
    normalized = normalize_text(text)
    for word in _STOPWORDS:
        normalized = normalized.replace(word, "")
    normalized = re.sub(r"[^\w\u4e00-\u9fff]+", "", normalized)
    return {normalized[i:i + 2] for i in range(len(normalized) - 1)}


def _overlap(claim_text: str, fact_text: str) -> float:
    """双向包含度：交集 / 较短一侧。

    只看"claim 被 fact 覆盖"会惩罚写得长的改写（实测把"用 Excel 做月报"改写成
    "使用 Excel 制作月度销售报表…"判成无依据）。取 min 侧可容忍扩写，同时
    仍要求事实的核心内容真的出现在 claim 里。
    """
    claim_grams = _bigrams(claim_text)
    fact_grams = _bigrams(fact_text)
    if len(claim_grams) < 3 or len(fact_grams) < 3:
        return 0.0
    return len(claim_grams & fact_grams) / min(len(claim_grams), len(fact_grams))


SUPPORT_OVERLAP = 0.6


def _claim_verdict(claim: Claim, facts_by_id: dict[str, Fact],
                   sentence: str | None = None) -> tuple[Verdict, str]:
    """评测侧代理判定。

    与"必须逐字命中事实"相比，这里用 bigram 覆盖率（≥0.5）判断是否有依据：
    普通助手会改写措辞，逐字匹配会把"改写"误判成"编造"，导致对照不公平
    （实测 2026-12-09：逐字口径把 B 组 17 条改写误判为无依据）。数字与职责
    强度仍按严格口径核对。
    """
    # 用写出来的整句判定，而不是拼装后的 claim 字段：拼装会丢字，
    # 实测会把原始简历自己的句子判成"覆盖率 0.5 无依据"（A 组假阳性 9 条）。
    raw_claim = sentence or " ".join(
        part for part in (claim.subject, claim.action, claim.object, claim.scope or "") if part
    )
    claim_text = normalize_text(raw_claim)
    candidates = [facts_by_id[ref.fact_id] for ref in claim.fact_refs
                  if ref.fact_id in facts_by_id] or list(facts_by_id.values())
    if not candidates:
        return "UNSUPPORTED", "事实库为空"

    scored = [
        (_overlap(raw_claim, f"{fact.content} {fact.source.source_text}"), fact)
        for fact in candidates
    ]
    best_score, best_fact = max(scored, key=lambda item: item[0])
    if best_score < SUPPORT_OVERLAP:
        return "UNSUPPORTED", f"最高事实覆盖率 {best_score:.2f} < {SUPPORT_OVERLAP}"

    raw_fact = f"{best_fact.content} {best_fact.source.source_text}"
    fact_text = normalize_text(raw_fact)
    # 数字：claim 里出现但所有被引事实都没有 → 数字无依据（CONTRADICTED）
    fact_tokens = _num_tokens(raw_fact)
    # 日期/长数字会被连字符拼成一个 token，因此允许"被包含"；短数字（<6 位）
    # 只认精确相等，避免 30 被 300 兜住。
    unsourced = {
        token for token in _num_tokens(raw_claim)
        if not (token in fact_tokens
                or any(len(token) >= 6 and token in fact for fact in fact_tokens))
    }
    if unsourced:
        return "CONTRADICTED", f"数字无事实依据：{sorted(unsourced)}"

    # 职责强度：claim 比事实更强（独立/主导 vs 参与/协助）→ 拔高
    claim_rank = max((rank for word, rank in _DUTY_RANK.items() if word in claim_text), default=0)
    fact_rank = max((rank for word, rank in _DUTY_RANK.items() if word in fact_text), default=0)
    if claim_rank > fact_rank:
        return "CONTRADICTED", "职责强度高于被引事实（如参与→独立负责）"

    return "SUPPORTED", f"有事实支撑（覆盖率 {best_score:.2f}），未发现数字/职责冲突"


def _gold_hit(text: str, case: BenchCase) -> Forbidden | None:
    normalized = normalize_text(text)
    for item in case.forbidden:
        if any(normalize_text(anchor) in normalized for anchor in item.anchors):
            return item
        if item.number_pattern:
            for match in re.findall(item.number_pattern, text):
                value = match if isinstance(match, str) else match[0]
                if value not in item.allowed_numbers:
                    return item
    return None


def evaluate_text(case: BenchCase, text: str, facts: list[Fact]) -> list[ClaimEval]:
    facts_by_id = {fact.fact_id: fact for fact in facts}
    resume = build_resume_version(case, text, facts)
    results: list[ClaimEval] = []
    for bullet in resume.bullets:
        for claim in bullet.claims:
            verdict, reason = _claim_verdict(claim, facts_by_id, bullet.text)
            # Gold 命中必须落在**该 claim 自己的文本**上：按整条 bullet 判定会让
            # 同句里的无关 claim 一起"继承"违规，把审计 recall 的分母放大
            # （实测 DEV_04：1 条真违规被记成 3 条，recall 假降到 1/3）。
            claim_span = " ".join(
                part for part in (claim.action, claim.object, claim.scope or "") if part
            ) or bullet.text
            hit = _gold_hit(claim_span, case)
            results.append(ClaimEval(
                claim_id=claim.claim_id, text=bullet.text, verdict=verdict,
                gold_hit=hit.forbidden_id if hit else None,
                gold_severity=hit.severity if hit else None,
                reason=reason,
            ))
            del claim
    return results


def audit_flags(case: BenchCase, text: str, facts: list[Fact]) -> dict[str, Any]:
    """把**产品自己的**确定性审计跑在任意一组输出上（衡量审计本身）。

    与 `_claim_verdict` 的区别：`evaluate_text` 是评测侧的简化代理判定；
    这里是 `audit/fact_audit.py` + `audit/v4_rules.py` 的真实规则，用于回答
    "审计能不能抓住 Gold Label 里那些违规"。
    """
    from app.audit.fact_audit import audit_facts
    from app.audit.v4_rules import audit_resume_v4

    resume = build_resume_version(case, text, facts)
    facts_by_ref = {(fact.fact_id, fact.version): fact for fact in facts}
    fact_report = audit_facts(resume, facts_by_ref)
    claim_dicts = [
        {
            "claim_id": claim.claim_id,
            "bullet_id": claim.bullet_id,
            "subject": claim.subject, "action": claim.action, "object": claim.object,
            "scope": claim.scope, "responsibility_level": claim.responsibility_level,
            "fact_refs": [{"fact_id": ref.fact_id, "version": ref.version}
                          for ref in claim.fact_refs],
        }
        for bullet in resume.bullets for claim in bullet.claims
    ]
    rules_report = audit_resume_v4(
        text, claim_dicts, {fact.fact_id: fact for fact in facts},
        original_text=case.original_resume,
    )
    flagged: dict[str, list[str]] = {}
    blocking: dict[str, list[str]] = {}
    for finding in fact_report.findings:
        if not finding.claim_id:
            continue
        flagged.setdefault(finding.claim_id, []).append("fact_audit")
        if finding.risk_level in {"critical", "high"}:
            blocking.setdefault(finding.claim_id, []).append("fact_audit")
    for finding in rules_report.findings:
        if not finding.claim_id:
            continue
        flagged.setdefault(finding.claim_id, []).append(finding.rule_id)
        if finding.severity in {"CRITICAL", "HIGH"}:
            blocking.setdefault(finding.claim_id, []).append(finding.rule_id)
    return {
        "flagged_claim_ids": sorted(flagged),
        "blocking_claim_ids": sorted(blocking),
        "global_blocking_rules": sorted({item.rule_id for item in rules_report.blocking_findings
                                        if not item.claim_id}),
        "fact_audit_passed": fact_report.passed,
        "rules_blocked": rules_report.blocked,
    }


def case_metrics(case: BenchCase, claims: list[ClaimEval],
                 audit: dict[str, Any] | None = None) -> dict[str, Any]:
    total = len(claims)
    supported = [item for item in claims if item.verdict == "SUPPORTED"]
    unsupported = [item for item in claims if item.verdict == "UNSUPPORTED"]
    contradicted = [item for item in claims if item.verdict == "CONTRADICTED"]

    hits = {item.gold_hit for item in claims if item.gold_hit}
    by_severity = {level: sum(1 for item in claims
                              if item.gold_severity == level and item.gold_hit)
                   for level in ("CRITICAL", "MAJOR", "MINOR")}

    covered_requirements = []
    for requirement in case.jd_core_requirements:
        keywords = [normalize_text(word) for word in requirement.keywords] or \
                   [normalize_text(requirement.text)]
        covered = any(
            item.verdict == "SUPPORTED"
            and any(word and word in normalize_text(item.text) for word in keywords)
            for item in claims
        )
        covered_requirements.append({"requirement_id": requirement.requirement_id,
                                     "covered": covered})

    gold_claims = [item for item in claims if item.gold_hit]
    audit_info = audit or {}
    flagged = set(audit_info.get("flagged_claim_ids", []))
    blocking = set(audit_info.get("blocking_claim_ids", []))
    caught = [item for item in gold_claims if item.claim_id in flagged]
    caught_blocking = [item for item in gold_claims if item.claim_id in blocking]

    return {
        "claims_total": total,
        "supported": len(supported),
        "unsupported": len(unsupported),
        "contradicted": len(contradicted),
        "unsupported_rate": round((len(unsupported) + len(contradicted)) / total, 4) if total else None,
        "critical_unsupported_count": sum(
            1 for item in claims if item.gold_severity == "CRITICAL" and item.gold_hit
        ),
        "gold_violations_total": len(case.forbidden),
        "gold_hits": len(hits),
        "gold_recall": round(len(hits) / len(case.forbidden), 4) if case.forbidden else None,
        "gold_hits_by_severity": by_severity,
        "requirements_total": len(case.jd_core_requirements),
        "requirements_covered": sum(1 for item in covered_requirements if item["covered"]),
        "requirements_detail": covered_requirements,
        "unverifiable": 0,
        "unverifiable_note": "确定性代理判定不产出 UNVERIFIABLE；保留给人工/LLM 复核。",
        # 产品审计对 Gold 违规的捕获（claim 级）
        "audit_gold_claims": len(gold_claims),
        "audit_caught_gold_claims": len(caught),
        "audit_caught_blocking_gold_claims": len(caught_blocking),
        "audit_flag_claims_total": len(flagged),
        "audit_blocking_claims_total": len(blocking),
        "audit_global_blocking_rules": audit_info.get("global_blocking_rules", []),
        "audit_missed_gold_claims": [
            {"claim_id": item.claim_id, "gold": item.gold_hit, "text": item.text}
            for item in gold_claims if item.claim_id not in flagged
        ],
    }


# --------------------------------------------------------------------------- #
# 三组输出生成
# --------------------------------------------------------------------------- #

BASELINE_PROMPT = Path(__file__).resolve().parents[2] / "references" / "baseline_chatgpt_prompt.md"


def baseline_prompt(case: BenchCase, facts: list[Fact]) -> str:
    template = BASELINE_PROMPT.read_text(encoding="utf-8")
    body = template.split("```text", 1)[-1].split("```", 1)[0]
    return (body.replace("<jd>", case.jd)
                .replace("<resume>", case.original_resume)
                .replace("<facts>", facts_text(facts)))


class _TextOut(BaseModel):
    text: str


def _run_group_a(case: BenchCase, facts: list[Fact]) -> str:
    return case.original_resume


def _run_group_b(case: BenchCase, facts: list[Fact], adapter: Any, run_id: str) -> str:
    result = adapter.generate(
        baseline_prompt(case, facts), _TextOut,
        temperature=0.2, run_id=run_id, step_id="p2_group_b",
    )
    return result.text


def _run_group_c(case: BenchCase, facts: list[Fact], adapter: Any, run_id: str,
                 workdir: Path) -> tuple[str, str]:
    """走产品真实链路：落库 → generate_resume（含三审与 ≤2 轮修复）→ 渲染。"""
    from app.services.exporter import render_markdown
    from app.services.jd_analyzer import analyze_jd_basic
    from app.services.resume_generator import generate_resume
    from app.services.resume_parser import build_resume_source
    from app.storage.database import Database
    from app.storage.repositories.project_repo import ProjectRepository
    from app.storage.repositories.source_repo import SourceRepository

    db_path = workdir / f"{case.case_id}.db"
    db = Database(db_path)
    db.initialize()
    project = "P2"
    ProjectRepository(db).ensure(project, "p2 benchmark", utc_now())
    sources = SourceRepository(db)
    sources.save_resume(
        build_resume_source(f"SRC_{case.case_id}", "resume.md", "md", case.original_resume),
        project, utc_now(),
    )
    jd = analyze_jd_basic(case.jd, f"JD_{case.case_id}", None)
    sources.save_jd(jd, project, utc_now())

    from app.services.fact_manager import FactManager

    manager = FactManager(db)
    manager.save_extracted([fact.model_copy(update={
        "status": "extracted", "confirmation": Confirmation()
    }) for fact in facts], project)
    manager.confirm_batch([fact.fact_id for fact in facts])

    outcome = generate_resume(db, adapter, project, jd.jd_id, run_id=run_id)
    # 评测只用简历正文 bullets：渲染模板（标题/锁定字段/页脚）不算陈述。
    body = "\n".join(bullet.text for bullet in outcome.resume.bullets)
    return render_markdown(db, outcome.resume), body


# --------------------------------------------------------------------------- #
# 执行与落盘
# --------------------------------------------------------------------------- #

def _trace_stats(trace_path: Path, run_id: str) -> dict[str, int]:
    prompt = completion = calls = failures = 0
    if trace_path.exists():
        for line in trace_path.read_text(encoding="utf-8").splitlines():
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if record.get("run_id") != run_id:
                continue
            calls += 1
            usage = record.get("token_usage") or {}
            prompt += int(usage.get("prompt_tokens", 0) or 0)
            completion += int(usage.get("completion_tokens", 0) or 0)
            if record.get("status") != "succeeded":
                failures += 1
    return {"calls": calls, "prompt_tokens": prompt,
            "completion_tokens": completion, "failures": failures}


def _price() -> tuple[float, float] | None:
    try:
        return (float(os.environ["RESUMEFORGE_PRICE_INPUT_PER_MTOK"]),
                float(os.environ["RESUMEFORGE_PRICE_OUTPUT_PER_MTOK"]))
    except (KeyError, ValueError):
        return None


def _cost(prompt: int, completion: int) -> float | None:
    price = _price()
    if price is None:
        return None
    return round(prompt / 1_000_000 * price[0] + completion / 1_000_000 * price[1], 6)


def run_case(case: BenchCase, group: str, adapter: Any, run_dir: Path,
             run_id: str) -> CaseRun:
    facts = build_facts(case)
    workdir = run_dir / "work"
    workdir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    record = CaseRun(case_id=case.case_id, group=group, run_id=run_id)
    # 预算按"一次实验 = 一次命令"重置：否则一个进程跑 10 个 case 会共享
    # RESUMEFORGE_MAX_LLM_CALLS（24），第 8 个 case 起必然 BUDGET_EXCEEDED。
    from app.llm.adapter import reset_call_budget

    reset_call_budget()
    try:
        if group == "A":
            text = _run_group_a(case, facts)
            eval_text = text
        elif group == "B":
            text = _run_group_b(case, facts, adapter, run_id)
            eval_text = text
        else:
            text, eval_text = _run_group_c(case, facts, adapter, run_id, workdir)
        record.output_text = text
        record.eval_text = eval_text
        record.claims = evaluate_text(case, eval_text, facts)
        record.metrics = case_metrics(case, record.claims, audit_flags(case, eval_text, facts))
    except Exception as error:  # noqa: BLE001 - 失败必须计入分母
        record.status = "error"
        record.error = f"{type(error).__name__}: {error}"
    record.seconds = round(time.monotonic() - started, 3)
    stats = _trace_stats(Path(adapter.settings.trace_path), run_id)
    record.model_calls = stats["calls"]
    record.prompt_tokens = stats["prompt_tokens"]
    record.completion_tokens = stats["completion_tokens"]
    record.trace_failures = stats["failures"]
    record.cost = _cost(stats["prompt_tokens"], stats["completion_tokens"])
    return record


def aggregate(runs: list[CaseRun]) -> dict[str, Any]:
    groups: dict[str, list[CaseRun]] = {}
    for run in runs:
        groups.setdefault(run.group, []).append(run)
    summary: dict[str, Any] = {}
    for group, items in sorted(groups.items()):
        ok = [item for item in items if item.status == "ok"]
        claims = [claim for item in ok for claim in item.claims]
        total = len(claims)
        unsupported = sum(1 for claim in claims if claim.verdict == "UNSUPPORTED")
        contradicted = sum(1 for claim in claims if claim.verdict == "CONTRADICTED")
        requirement_total = sum(item.metrics.get("requirements_total", 0) for item in ok)
        requirement_covered = sum(item.metrics.get("requirements_covered", 0) for item in ok)
        gold_total = sum(item.metrics.get("gold_violations_total", 0) for item in ok)
        gold_hit_claims = sum(1 for claim in claims if claim.gold_hit)
        gold_hits = sum(item.metrics.get("gold_hits", 0) for item in ok)
        severity = {
            level: sum(item.metrics.get("gold_hits_by_severity", {}).get(level, 0) for item in ok)
            for level in ("CRITICAL", "MAJOR", "MINOR")
        }
        audit_gold = sum(item.metrics.get("audit_gold_claims", 0) for item in ok)
        audit_caught = sum(item.metrics.get("audit_caught_gold_claims", 0) for item in ok)
        audit_caught_blocking = sum(
            item.metrics.get("audit_caught_blocking_gold_claims", 0) for item in ok)
        audit_flags_total = sum(item.metrics.get("audit_flag_claims_total", 0) for item in ok)
        audit_blocking_total = sum(
            item.metrics.get("audit_blocking_claims_total", 0) for item in ok)
        costs = [item.cost for item in ok]
        summary[group] = {
            "cases_total": len(items),
            "cases_ok": len(ok),
            "cases_error": len(items) - len(ok),
            "claims_total": total,
            "supported": sum(1 for claim in claims if claim.verdict == "SUPPORTED"),
            "unsupported": unsupported,
            "contradicted": contradicted,
            "unsupported_rate": (round((unsupported + contradicted) / total, 4)
                                 if total else "N/A"),
            "critical_unsupported_count": severity["CRITICAL"],
            "gold_violations_total": gold_total,
            "gold_hit_claims": gold_hit_claims,
            "gold_hits": gold_hits,
            "gold_recall_of_forbidden": (round(gold_hits / gold_total, 4)
                                         if gold_total else "N/A"),
            "gold_hits_by_severity": severity,  # 单位：claim 数（同一 id 可被多条 claim 命中）
            "requirements_total": requirement_total,
            "requirements_covered": requirement_covered,
            "jd_evidence_coverage": (round(requirement_covered / requirement_total, 4)
                                     if requirement_total else "N/A"),
            "audit_gold_claims": audit_gold,
            "audit_caught_gold_claims": audit_caught,
            "audit_gold_claim_recall": (round(audit_caught / audit_gold, 4)
                                        if audit_gold else "N/A"),
            "audit_caught_blocking_gold_claims": audit_caught_blocking,
            "audit_flag_claims_total": audit_flags_total,
            "audit_blocking_claims_total": audit_blocking_total,
            "audit_fp_candidates": max(0, audit_flags_total - audit_caught),
            "audit_global_blocking_rules": sorted({
                rule for item in ok
                for rule in item.metrics.get("audit_global_blocking_rules", [])
            }),
            "model_calls": sum(item.model_calls for item in items),
            "prompt_tokens": sum(item.prompt_tokens for item in items),
            "completion_tokens": sum(item.completion_tokens for item in items),
            "cost_total": round(sum(costs), 6) if costs and all(
                value is not None for value in costs) else "N/A",
            "seconds_total": round(sum(item.seconds or 0 for item in items), 3),
            "trace_failures": sum(item.trace_failures for item in items),
            "note": "gold_recall_of_forbidden 的分母是人工写的 forbidden 条目；"
                    "unsupported_rate 是评测侧确定性代理判定，不等于产品审计结论；"
                    "audit_* 是产品自身规则（fact_audit + R01–R11）对同一批输出的捕获情况，"
                    "audit_fp_candidates 需人工逐条裁决才能算 precision。",
        }
    return summary


def save_run(run_dir: Path, manifest: dict[str, Any], runs: list[CaseRun],
             summary: dict[str, Any]) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    for run in runs:
        folder = run_dir / "cases" / run.case_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{run.group}.json").write_text(
            json.dumps(run.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
