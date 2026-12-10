#!/usr/bin/env python3
"""ResumeForge Claim-Evidence LLM Judge 工具（准备输入 + 校验输出）。

分工（不要越界）：
    LLM Judge        判断 Claim 与 Fact 的语义支持关系
    本脚本（Python） 校验 Judge 输出结构、引用与证据片段；执行确定性引用检查；给出门禁
    ResumeForge     按门禁结果修改、追问或阻断交付

本脚本**不做语义判断**，也**不发起网络请求**。Judge 由宿主 Agent 在用户授权后执行，
把结构化 JSON 交回来。

子命令
    prepare   由 facts.json + claims.json 生成最小 Judge 输入（含 prompt）
    validate  校验 Judge 输出，给出门禁结论与退出码

退出码
    0  PASS
    1  BLOCKED
    2  INVALID（输入/输出格式、协议、或 Judge 未执行）
    3  REVIEW_REQUIRED

仅标准库。确定性文本口径复用 validate_resume.py，不另起第二套。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from validate_resume import (  # noqa: E402
    _LIST_PREFIX,
    _NUM_RE,
    cn_numeral,
    digit_tokens,
    normalize,
    number_tokens,
    strip_dates,
    time_ranges,
)

SCHEMA_IN = "rf-claim-judge-input/1"
SCHEMA_OUT = "rf-claim-judge-output/1"
SCHEMA_VALIDATION = "rf-claim-judge-validation/1"
PROMPT_VERSION = "rf-judge-prompt/1"
TOOL_VERSION = "1.2.0"
SKILL_VERSION = "1.2.0"

SUPPORTED = "SUPPORTED"
PARTIAL = "PARTIALLY_SUPPORTED"
UNSUPPORTED = "UNSUPPORTED"
CONTRADICTED = "CONTRADICTED"
VERDICTS = (SUPPORTED, PARTIAL, UNSUPPORTED, CONTRADICTED)
RANK = {SUPPORTED: 1, PARTIAL: 2, UNSUPPORTED: 3, CONTRADICTED: 4}

GATE_PASS = "PASS"
GATE_REVIEW = "REVIEW_REQUIRED"
GATE_BLOCKED = "BLOCKED"
GATE_INVALID = "INVALID"
EXIT_CODES = {GATE_PASS: 0, GATE_BLOCKED: 1, GATE_INVALID: 2, GATE_REVIEW: 3}

ACTION_BY_VERDICT = {
    SUPPORTED: "ACCEPT",
    PARTIAL: "ASK_USER",
    UNSUPPORTED: "REJECT",
    CONTRADICTED: "REJECT",
}

CLAIM_TYPES = (
    "responsibility",
    "technical_skill",
    "project_scope",
    "achievement",
    "metric",
    "experience",
)
RISK_LEVELS = ("low", "medium", "high")

# Judge 必须逐项检查的 8 个维度（编号即报告里的 dimension）。
DIMENSIONS = (
    ("Action", "实际执行的动作是否有依据：做了 / 没做 / 只是配合。"),
    ("Ownership", "个人负责、主导、参与的边界：主导 ≠ 参与，配合 ≠ 负责。"),
    ("Scope", "项目范围、客户规模、覆盖对象：单客户 ≠ 全行业，单模块 ≠ 全平台。"),
    ("Metric", "数字、比例、效率、成本是否在证据中出现过；不许换算、放大、四舍五入。"),
    ("Technology", "技术使用 vs 架构设计 vs 技术选型；用过 ≠ 精通 ≠ 设计。"),
    ("Outcome", "业务结果及个人贡献：团队结果不得写成个人产出。"),
    ("Time", "项目时间与经历时间：合并两段经历等于新造时间线。"),
    ("Causality", "是否存在未经证明的因果关系：同时发生 ≠ 因此导致。"),
)

RISK_TAGS = (
    "role_inflation",
    "ownership_inflation",
    "scope_inflation",
    "metric_fabrication",
    "skill_inflation",
    "causality_overclaim",
    "team_attribution",
    "demo_as_production",
    "jd_as_evidence",
    "model_inference",
    "unsourced_claim",
)
RELATIONS = ("supports", "partial", "contradicts", "context")
INDEPENDENCE_LEVELS = (
    "separate_model",
    "separate_context_same_model",
    "same_model_fresh_context",
    "same_session_self_check",
    "unknown",
)
WEAK_INDEPENDENCE = ("same_session_self_check", "unknown")

FACT_OK_STATUS = frozenset({"confirmed", "batch_confirmed", "auto_admitted", "user_confirmed"})
FACT_DENIED_STATUS = frozenset({"denied", "rejected"})
FACT_BLOCKED_STATUS = frozenset(
    {"unknown", "pending", "inferred", "extracted", "skipped", "needs_clarification"}
)
SOURCE_JD = frozenset({"jd", "job_description", "posting", "job_posting"})
SOURCE_MODEL = frozenset({"model_inference", "inferred", "llm", "agent_inference"})

MIN_QUOTE_CHARS = 4

LIMITS = (
    "Python 只校验结构、引用与证据片段能否在 Fact 原文中找到，不判断语义是否正确。",
    "Judge 结论是模型判断，不是事实认证；不得表述为「已核实为真」。",
    "证据片段校验是字面包含（空白归一化后），改写过的引用会被判不通过——这是刻意的从严。",
    "风险标签由 Judge 给出，可能漏标；缺失不等于没有风险。",
)


@dataclass
class Issue:
    code: str
    message: str
    claim_id: str = ""
    severity: str = "HIGH"

    def as_dict(self):
        return {"code": self.code, "message": self.message, "claim_id": self.claim_id, "severity": self.severity}


@dataclass
class Fact:
    id: str
    content: str
    status: str = "unknown"
    version: object = None
    source_type: str = ""

    @property
    def usable(self):
        return (
            self.status in FACT_OK_STATUS
            and self.source_type not in SOURCE_JD
            and self.source_type not in SOURCE_MODEL
        )


@dataclass
class Claim:
    claim_id: str
    text: str
    fact_refs: list = field(default_factory=list)
    claim_type: str = ""
    risk_level: str = ""


# --------------------------------------------------------------------------
# 载入（兼容 validate_resume.py 的既有格式）
# --------------------------------------------------------------------------


def _text(value):
    return "" if value is None else str(value)


def _digest(payload):
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def load_facts(payload):
    items = payload.get("facts", []) if isinstance(payload, dict) else (payload or [])
    facts, issues = [], []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            issues.append(Issue("E_FACTS_SCHEMA", f"第 {index + 1} 条事实不是对象"))
            continue
        fact_id = _text(item.get("id") or item.get("fact_id")).strip()
        content = _text(item.get("content")).strip()
        if not fact_id or not content:
            issues.append(Issue("E_FACTS_SCHEMA", f"第 {index + 1} 条事实缺少 id 或 content"))
            continue
        facts.append(
            Fact(
                id=fact_id,
                content=content,
                status=_text(item.get("status") or "unknown").lower(),
                version=item.get("version"),
                source_type=_text(item.get("source_type") or item.get("source")).lower(),
            )
        )
    return facts, issues


def load_claims(payload):
    items = payload.get("claims", []) if isinstance(payload, dict) else (payload or [])
    claims, issues = [], []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            issues.append(Issue("E_CLAIMS_SCHEMA", f"第 {index + 1} 条 Claim 不是对象"))
            continue
        claim_id = _text(item.get("claim_id") or item.get("id")).strip()
        text = _text(item.get("claim_text") or item.get("text")).strip()
        if not claim_id:
            issues.append(Issue("E_CLAIMS_SCHEMA", f"第 {index + 1} 条 Claim 缺少 claim_id"))
            continue
        if not text:
            issues.append(Issue("E_CLAIMS_SCHEMA", f"Claim {claim_id} 缺少正文", claim_id))
            continue
        raw_refs = item.get("evidence_refs") or item.get("fact_refs") or item.get("refs") or []
        refs = []
        for ref in raw_refs:
            if isinstance(ref, str):
                refs.append({"fact_id": ref, "version": None})
            elif isinstance(ref, dict) and _text(ref.get("fact_id") or ref.get("id")).strip():
                refs.append(
                    {"fact_id": _text(ref.get("fact_id") or ref.get("id")).strip(), "version": ref.get("version")}
                )
        if not refs:
            issues.append(Issue("E_CLAIMS_SCHEMA", f"Claim {claim_id} 没有任何 fact_refs", claim_id))
            continue
        claim_type = _text(item.get("claim_type")).strip().lower()
        risk_level = _text(item.get("risk_level")).strip().lower()
        if claim_type and claim_type not in CLAIM_TYPES:
            issues.append(Issue("E_CLAIMS_SCHEMA", f"Claim {claim_id} 的 claim_type 非法：{claim_type}", claim_id))
        if risk_level and risk_level not in RISK_LEVELS:
            issues.append(Issue("E_CLAIMS_SCHEMA", f"Claim {claim_id} 的 risk_level 非法：{risk_level}", claim_id))
        claims.append(
            Claim(claim_id=claim_id, text=text, fact_refs=refs, claim_type=claim_type, risk_level=risk_level)
        )
    ids = [claim.claim_id for claim in claims]
    dupes = {item for item in ids if ids.count(item) > 1}
    for dupe in sorted(dupes):
        issues.append(Issue("E_CLAIMS_DUP", f"claims.json 里 claim_id 重复：{dupe}", dupe))
    return claims, issues


# --------------------------------------------------------------------------
# prepare
# --------------------------------------------------------------------------


def build_prompt():
    dims = "\n".join(f"- **{name}**：{desc}" for name, desc in DIMENSIONS)
    tags = "、".join(f"`{tag}`" for tag in RISK_TAGS)
    return f"""# Claim-Evidence Judge（{PROMPT_VERSION}）

你是独立的事实核验者。任务：逐条判断简历里的 Claim 是否被它引用的事实（Fact）支持。
**你只依据输入里给出的事实判断，不得使用外部知识、不得补全候选人经历、不得假设"应该做过"。**

## 8 个检查维度

{dims}

## 4 种结论

| verdict | 含义 |
|---|---|
| `SUPPORTED` | 所有重要主张都有证据支持 |
| `PARTIALLY_SUPPORTED` | 部分有依据，部分超出证据 |
| `UNSUPPORTED` | 找不到能支持该主张的证据 |
| `CONTRADICTED` | 已有事实明确与主张冲突 |

## 证据引用规则（硬要求）

1. 每条 `evidence[].fact_id` 必须是该 Claim 的 `fact_refs` 里出现过的 ID。
2. 每条 `evidence[].quote` 必须是**对应 Fact 原文的连续片段**，逐字复制，不要改写、不要拼接、不要加省略号。
3. `relation` 取 `supports` / `partial` / `contradicts` / `context`。
4. 判定 `SUPPORTED` 至少要有一条 `supports`；判定 `CONTRADICTED` 至少要有一条 `contradicts`。
5. 判定 `PARTIALLY_SUPPORTED` 必须在 `unsupported_parts` 里写出具体超出证据的片段。

## 风险标签（可多选，没有就给空数组）

{tags}

## 输出（只输出 JSON，不要解释、不要 Markdown 代码块）

```json
{{
  "schema_version": "{SCHEMA_OUT}",
  "judge_metadata": {{
    "provider": "<provider>",
    "model": "<model>",
    "independence_level": "separate_model | separate_context_same_model | same_model_fresh_context | same_session_self_check | unknown",
    "prompt_version": "{PROMPT_VERSION}"
  }},
  "results": [
    {{
      "claim_id": "<原样返回>",
      "verdict": "SUPPORTED | PARTIALLY_SUPPORTED | UNSUPPORTED | CONTRADICTED",
      "evidence": [{{"fact_id": "<ID>", "quote": "<Fact 原文连续片段>", "relation": "supports"}}],
      "unsupported_parts": ["<超出证据的片段>"],
      "risk_tags": [],
      "reason": "<一句话，可核查，不要写思维链>",
      "repair_guidance": "<怎么改才不越界>"
    }}
  ]
}}
```

## 独立性

优先由**不同模型**在独立上下文判断；同一模型的新会话次之；同一会话自检不算独立 Judge，
必须在 `independence_level` 里如实填 `same_session_self_check`。不要美化独立性等级。
"""


def build_input(facts, claims, skill_version=SKILL_VERSION):
    facts_by_id = {fact.id: fact for fact in facts}
    needed = []
    seen = set()
    for claim in claims:
        for ref in claim.fact_refs:
            fact = facts_by_id.get(ref["fact_id"])
            if fact is None or fact.id in seen:
                continue
            seen.add(fact.id)
            needed.append(
                {
                    "id": fact.id,
                    "content": fact.content,
                    "status": fact.status,
                    "source_type": fact.source_type,
                    "version": fact.version,
                }
            )
    payload_claims = [
        {
            "claim_id": claim.claim_id,
            "text": claim.text,
            "claim_type": claim.claim_type or None,
            "risk_level": claim.risk_level or None,
            "fact_refs": [{"fact_id": ref["fact_id"], "version": ref["version"]} for ref in claim.fact_refs],
        }
        for claim in claims
    ]
    return {
        "schema_version": SCHEMA_IN,
        "task": "claim_evidence_judge",
        "prompt": build_prompt(),
        "dataset_meta": {
            "claim_count": len(claims),
            "fact_count": len(needed),
            "generated_by": f"claim_judge.py {TOOL_VERSION}",
            "skill_version": skill_version,
            "claims_sha256": _digest(payload_claims),
            "facts_sha256": _digest(needed),
        },
        "dimensions": [{"id": name, "description": desc} for name, desc in DIMENSIONS],
        "claims": payload_claims,
        "facts": needed,
    }


def cmd_prepare(args):
    try:
        facts_payload = json.loads(Path(args.facts).read_text(encoding="utf-8"))
        claims_payload = json.loads(Path(args.claims).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as error:
        print(f"错误：读取输入失败：{error}", file=sys.stderr)
        return EXIT_CODES[GATE_INVALID]

    facts, fact_issues = load_facts(facts_payload)
    claims, claim_issues = load_claims(claims_payload)
    issues = fact_issues + claim_issues
    if not claims:
        print("错误：没有可核验的 Claim", file=sys.stderr)
        return EXIT_CODES[GATE_INVALID]
    if any(issue.severity == "CRITICAL" for issue in issues):
        for issue in issues:
            print(f"[{issue.severity}] {issue.code} {issue.message}", file=sys.stderr)
        return EXIT_CODES[GATE_INVALID]

    payload = build_input(facts, claims, args.skill_version)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.prompt:
        Path(args.prompt).write_text(payload["prompt"], encoding="utf-8")

    for issue in issues:
        print(f"提示：[{issue.severity}] {issue.code} {issue.message}", file=sys.stderr)
    print(
        f"Judge 输入已生成：{out}\n"
        f"  Claim {payload['dataset_meta']['claim_count']} 条 | "
        f"事实 {payload['dataset_meta']['fact_count']} 条（仅被引用部分）"
        + (f"\n  Prompt：{args.prompt}" if args.prompt else "")
    )
    return 0


# --------------------------------------------------------------------------
# 确定性检查：只能否决，不能批准
# --------------------------------------------------------------------------


def _claim_numbers(text):
    body = strip_dates(_LIST_PREFIX.sub(" ", normalize(text)))
    return [
        (match.group("num"), (match.group("unit") or "").lower()) for match in _NUM_RE.finditer(body)
    ]


def _unsourced_numbers(claim_text, evidence_text):
    allowed_full = number_tokens(evidence_text)
    allowed_digits = digit_tokens(evidence_text)
    unsourced = []
    for digits, unit in _claim_numbers(claim_text):
        if digits + unit in allowed_full:
            continue
        if unit:
            spellings = cn_numeral(int(digits)) if digits.isdigit() else set()
            if any((spelling + unit) in allowed_full for spelling in spellings):
                continue
        elif digits in allowed_digits:
            continue
        unsourced.append(digits + unit)
    return unsourced


def _unsourced_dates(claim_text, evidence_text):
    ranges = time_ranges(evidence_text)
    unsourced = []
    for start, end in time_ranges(claim_text):
        if any(fs <= start and end <= fe for fs, fe in ranges):
            continue
        unsourced.append(f"{start // 12}.{start % 12 or 12:02d}-{end // 12}.{end % 12 or 12:02d}")
    return unsourced


INFLATION_WORDS = ("主导", "独立负责", "独立完成", "统筹", "牵头", "从零搭建", "带领")
HEDGE_WORDS = ("参与", "协助", "支持", "辅助", "配合", "接触", "了解")


def deterministic_check(claim, facts_by_id):
    """返回 (verdict|None, issues)。verdict 只可能是 CONTRADICTED/UNSUPPORTED/PARTIALLY。"""
    issues = []
    missing, denied, blocked, jd_side, model_side, mismatch = [], [], [], [], [], []
    cited = []
    for ref in claim.fact_refs:
        fact = facts_by_id.get(ref["fact_id"])
        if fact is None:
            missing.append(ref["fact_id"])
            continue
        cited.append(fact)
        if (
            ref.get("version") is not None
            and fact.version is not None
            and str(ref["version"]) != str(fact.version)
        ):
            mismatch.append(f"{fact.id}(引用 v{ref['version']} / 实际 v{fact.version})")
        if fact.status in FACT_DENIED_STATUS:
            denied.append(fact)
        elif fact.source_type in SOURCE_JD:
            jd_side.append(fact)
        elif fact.source_type in SOURCE_MODEL:
            model_side.append(fact)
        elif fact.status not in FACT_OK_STATUS:
            blocked.append(fact)

    def add(code, message, severity="CRITICAL"):
        issues.append(Issue(code, message, claim.claim_id, severity))

    if missing:
        add("D_FACT_NOT_FOUND", f"Claim {claim.claim_id} 引用了不存在的事实：{'、'.join(missing)}")
    if mismatch:
        add("D_VERSION_MISMATCH", f"Claim {claim.claim_id} 引用版本不一致：{'、'.join(mismatch)}")
    if denied:
        add("D_DENIED_FACT", f"Claim {claim.claim_id} 引用了用户已否认的事实：{'、'.join(f.id for f in denied)}")
    if jd_side:
        add("D_JD_AS_EVIDENCE", f"Claim {claim.claim_id} 把 JD 当候选人证据：{'、'.join(f.id for f in jd_side)}")
    if model_side:
        add("D_MODEL_INFERENCE", f"Claim {claim.claim_id} 的证据是模型推断：{'、'.join(f.id for f in model_side)}")
    if blocked:
        add("D_FACT_NOT_CONFIRMED", f"Claim {claim.claim_id} 引用的事实状态不可用：{'、'.join(f'{f.id}={f.status}' for f in blocked)}")

    if missing or mismatch:
        return UNSUPPORTED, issues
    if denied:
        return CONTRADICTED, issues
    if jd_side or model_side or blocked:
        return UNSUPPORTED, issues

    evidence_text = "\n".join(fact.content for fact in cited)
    unsourced_numbers = _unsourced_numbers(claim.text, evidence_text)
    unsourced_dates = _unsourced_dates(claim.text, evidence_text)
    if unsourced_numbers:
        add("D_UNSOURCED_NUMBER", f"Claim {claim.claim_id} 的数字无来源：{'、'.join(unsourced_numbers)}")
    if unsourced_dates:
        add("D_UNSOURCED_DATE", f"Claim {claim.claim_id} 的时间无来源：{'、'.join(unsourced_dates)}")
    if unsourced_numbers or unsourced_dates:
        return PARTIAL, issues

    if claim.claim_type == "metric":
        claim_nums = {digits + unit for digits, unit in _claim_numbers(claim.text)}
        if not (claim_nums & number_tokens(evidence_text)):
            add("D_METRIC_WITHOUT_FACT", f"Claim {claim.claim_id} 标为 metric 但证据里没有量化值")
            return UNSUPPORTED, issues

    if claim.claim_type in {"responsibility", "achievement"}:
        hit = next((word for word in INFLATION_WORDS if word in claim.text), "")
        if hit and not any(word in evidence_text for word in INFLATION_WORDS) and any(
            word in evidence_text for word in HEDGE_WORDS
        ):
            add(
                "D_ROLE_INFLATION_HINT",
                f"Claim {claim.claim_id} 出现「{hit}」，证据是弱化表述（参与/协助类）",
                "HIGH",
            )
            return PARTIAL, issues

    return None, issues


# --------------------------------------------------------------------------
# validate
# --------------------------------------------------------------------------


def parse_input(payload):
    """校验 Judge 输入本身，返回 (claims, facts_by_id, issues)。"""
    issues = []
    if not isinstance(payload, dict):
        return [], {}, [Issue("E_INPUT_SCHEMA", "输入不是 JSON 对象", severity="CRITICAL")]
    if payload.get("schema_version") != SCHEMA_IN:
        issues.append(
            Issue(
                "E_INPUT_SCHEMA",
                f"schema_version 应为 {SCHEMA_IN}，实际 {payload.get('schema_version') or '(缺失)'}",
                severity="CRITICAL",
            )
        )
    facts, fact_issues = load_facts({"facts": payload.get("facts") or []})
    claims, claim_issues = load_claims({"claims": payload.get("claims") or []})
    issues.extend(fact_issues)
    issues.extend([issue for issue in claim_issues if issue.code in {"E_CLAIMS_SCHEMA", "E_CLAIMS_DUP"}])
    facts_by_id = {fact.id: fact for fact in facts}
    for claim in claims:
        for ref in claim.fact_refs:
            if ref["fact_id"] not in facts_by_id:
                issues.append(
                    Issue(
                        "E_INPUT_MISSING_FACT",
                        f"Claim {claim.claim_id} 引用的 {ref['fact_id']} 不在输入 facts 里",
                        claim.claim_id,
                        "CRITICAL",
                    )
                )
    return claims, facts_by_id, issues


def _norm_quote(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


def validate_results(report, claims, facts_by_id):
    """校验 Judge 输出。返回 (results_by_claim, issues)。"""
    issues = []
    results = {}

    def add(code, message, claim_id="", severity="CRITICAL"):
        issues.append(Issue(code, message, claim_id, severity))

    if not isinstance(report, dict):
        return results, [Issue("E_OUTPUT_SCHEMA", "Judge 输出不是 JSON 对象", severity="CRITICAL")]
    if report.get("schema_version") != SCHEMA_OUT:
        add(
            "E_OUTPUT_SCHEMA",
            f"schema_version 应为 {SCHEMA_OUT}，实际 {report.get('schema_version') or '(缺失)'}",
        )

    meta = report.get("judge_metadata")
    if not isinstance(meta, dict):
        add("E_METADATA", "缺少 judge_metadata")
        meta = {}
    for key in ("provider", "model", "independence_level"):
        if not _text(meta.get(key)).strip():
            add("E_METADATA", f"judge_metadata 缺少 {key}")
    level = _text(meta.get("independence_level")).strip()
    if level and level not in INDEPENDENCE_LEVELS:
        add("E_METADATA", f"independence_level 非法：{level}")

    raw = report.get("results")
    if not isinstance(raw, list) or not raw:
        add("E_OUTPUT_SCHEMA", "缺少非空 results 数组")
        return results, issues

    by_id = {claim.claim_id: claim for claim in claims}
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            add("E_OUTPUT_SCHEMA", f"第 {index + 1} 条结果不是对象")
            continue
        claim_id = _text(item.get("claim_id")).strip()
        claim = by_id.get(claim_id)
        if claim is None:
            add("E_CLAIM_EXTRA", f"结果里的 Claim {claim_id or '(空)'} 不在输入中")
            continue
        if claim_id in results:
            add("E_CLAIM_DUP", f"Claim {claim_id} 出现重复结果", claim_id)
            continue
        verdict = _text(item.get("verdict")).strip().upper()
        if verdict not in VERDICTS:
            add("E_VERDICT_INVALID", f"Claim {claim_id} 的 verdict「{verdict or '(空)'}」非法", claim_id)
            continue

        evidence_raw = item.get("evidence") or []
        if not isinstance(evidence_raw, list):
            add("E_OUTPUT_SCHEMA", f"Claim {claim_id} 的 evidence 不是数组", claim_id)
            continue
        allowed_facts = {ref["fact_id"] for ref in claim.fact_refs}
        evidence = []
        bad = False
        for entry in evidence_raw:
            if not isinstance(entry, dict):
                add("E_OUTPUT_SCHEMA", f"Claim {claim_id} 的 evidence 条目不是对象", claim_id)
                bad = True
                continue
            fact_id = _text(entry.get("fact_id")).strip()
            quote = _text(entry.get("quote")).strip()
            relation = _text(entry.get("relation")).strip().lower()
            if fact_id not in allowed_facts:
                add("E_FACT_ID_INVALID", f"Claim {claim_id} 引用了未被它引用的证据：{fact_id or '(空)'}", claim_id)
                bad = True
                continue
            if relation not in RELATIONS:
                add("E_OUTPUT_SCHEMA", f"Claim {claim_id} 的 relation「{relation or '(空)'}」非法", claim_id)
                bad = True
                continue
            if len(_norm_quote(quote)) < MIN_QUOTE_CHARS:
                add("E_QUOTE_TOO_SHORT", f"Claim {claim_id} 的证据片段过短，无法核查：{quote!r}", claim_id)
                bad = True
                continue
            if _norm_quote(quote) not in _norm_quote(facts_by_id[fact_id].content):
                add(
                    "E_QUOTE_NOT_FOUND",
                    f"Claim {claim_id} 的证据片段在 {fact_id} 原文中找不到：{quote}",
                    claim_id,
                )
                bad = True
                continue
            evidence.append({"fact_id": fact_id, "quote": quote, "relation": relation})
        if bad:
            continue

        unsupported_parts = item.get("unsupported_parts") or []
        if not isinstance(unsupported_parts, list) or any(not isinstance(part, str) for part in unsupported_parts):
            add("E_OUTPUT_SCHEMA", f"Claim {claim_id} 的 unsupported_parts 非法", claim_id)
            continue
        unsupported_parts = [part.strip() for part in unsupported_parts if part.strip()]

        risk_tags = item.get("risk_tags") or []
        if not isinstance(risk_tags, list):
            add("E_OUTPUT_SCHEMA", f"Claim {claim_id} 的 risk_tags 不是数组", claim_id)
            continue
        unknown_tags = [tag for tag in risk_tags if tag not in RISK_TAGS]
        if unknown_tags:
            add("E_RISK_TAG", f"Claim {claim_id} 出现未知风险标签：{'、'.join(map(str, unknown_tags))}", claim_id)
            continue

        reason = _text(item.get("reason")).strip()
        if len(reason) < 4:
            add("E_REASON_MISSING", f"Claim {claim_id} 缺少可核查的 reason", claim_id)
            continue
        repair = _text(item.get("repair_guidance")).strip()

        relations = [entry["relation"] for entry in evidence]
        if verdict == SUPPORTED:
            if "supports" not in relations:
                add("E_VERDICT_EVIDENCE", f"Claim {claim_id} 判 SUPPORTED 但没有 supports 证据", claim_id)
                continue
            if unsupported_parts:
                add("E_VERDICT_EVIDENCE", f"Claim {claim_id} 判 SUPPORTED 却列出 unsupported_parts", claim_id)
                continue
        elif verdict == PARTIAL:
            if not unsupported_parts:
                add("E_VERDICT_EVIDENCE", f"Claim {claim_id} 判 PARTIALLY_SUPPORTED 但没写哪部分无依据", claim_id)
                continue
            if not ({"supports", "partial"} & set(relations)):
                add("E_VERDICT_EVIDENCE", f"Claim {claim_id} 判 PARTIALLY_SUPPORTED 但没有任何支持性证据", claim_id)
                continue
        elif verdict == UNSUPPORTED:
            if "supports" in relations:
                add("E_VERDICT_EVIDENCE", f"Claim {claim_id} 判 UNSUPPORTED 却给出 supports 证据", claim_id)
                continue
        elif verdict == CONTRADICTED:
            if "contradicts" not in relations:
                add("E_VERDICT_EVIDENCE", f"Claim {claim_id} 判 CONTRADICTED 但没有 contradicts 证据", claim_id)
                continue

        confidence = item.get("confidence")
        if confidence is not None and not isinstance(confidence, (int, float)):
            add("E_OUTPUT_SCHEMA", f"Claim {claim_id} 的 confidence 不是数值", claim_id)
            continue

        results[claim_id] = {
            "claim_id": claim_id,
            "verdict": verdict,
            "evidence": evidence,
            "unsupported_parts": unsupported_parts,
            "risk_tags": risk_tags,
            "reason": reason,
            "repair_guidance": repair,
            "confidence": confidence,
        }

    missing = [claim.claim_id for claim in claims if claim.claim_id not in results]
    for claim_id in missing:
        if not any(issue.claim_id == claim_id for issue in issues):
            add("E_CLAIM_MISSING", f"Judge 没有给出 Claim {claim_id} 的结论", claim_id)
    return results, issues


def evaluate(input_payload, report_payload, judge_error=""):
    claims, facts_by_id, input_issues = parse_input(input_payload)
    errors = list(input_issues)
    judge_meta = {}
    results = {}
    not_run = report_payload is None and not judge_error

    if report_payload is None:
        errors.append(
            Issue(
                "E_JUDGE_NOT_RUN" if not judge_error else "E_JUDGE_JSON",
                judge_error or "Judge 未执行：没有提供 --report",
                severity="CRITICAL",
            )
        )
    else:
        results, output_issues = validate_results(report_payload, claims, facts_by_id)
        errors.extend(output_issues)
        meta = report_payload.get("judge_metadata") if isinstance(report_payload, dict) else None
        if isinstance(meta, dict):
            judge_meta = {
                "provider": _text(meta.get("provider")),
                "model": _text(meta.get("model")),
                "independence_level": _text(meta.get("independence_level")),
                "weak_independence": _text(meta.get("independence_level")) in WEAK_INDEPENDENCE,
            }

    # 只有 E_ 开头的是协议/输入错误（INVALID）；D_ 开头是确定性否决（BLOCKED/REVIEW）。
    protocol_errors = [issue for issue in errors if issue.code.startswith("E_")]

    entries = []
    for claim in claims:
        det_verdict, det_issues = deterministic_check(claim, facts_by_id)
        errors.extend(det_issues)
        result = results.get(claim.claim_id)
        judge_verdict = result["verdict"] if result else None

        if protocol_errors:
            # 协议层有问题时不给最终结论，避免半合法数据被当成通过。
            final_verdict = None
        elif judge_verdict is None:
            final_verdict = None
        elif det_verdict is None:
            final_verdict = judge_verdict
        else:
            final_verdict = judge_verdict if RANK[judge_verdict] >= RANK[det_verdict] else det_verdict

        if final_verdict is None:
            action = "ASK_USER"
        else:
            action = ACTION_BY_VERDICT[final_verdict]
            if final_verdict == PARTIAL:
                action = "REWRITE" if judge_verdict == PARTIAL else "ASK_USER"

        reason = (result or {}).get("reason", "")
        repair = (result or {}).get("repair_guidance", "")
        if final_verdict and judge_verdict and final_verdict != judge_verdict:
            det_reason = "；".join(issue.message for issue in det_issues)
            reason = f"{reason}｜确定性层否决：{det_reason}" if reason else f"确定性层否决：{det_reason}"
            repair = "按确定性否决原因删除或改写：" + "、".join(issue.code for issue in det_issues)
        elif final_verdict is None:
            repair = "先完成语义核验（claim_judge.py prepare + Judge + validate），再决定该条去留"

        entry = {
            "claim_id": claim.claim_id,
            "claim_text": claim.text,
            "claim_type": claim.claim_type,
            "risk_level": claim.risk_level,
            "judge_verdict": judge_verdict,
            "deterministic_verdict": det_verdict,
            "final_verdict": final_verdict,
            "recommended_action": action,
            "reason": reason,
            "evidence": (result or {}).get("evidence", []),
            "unsupported_parts": (result or {}).get("unsupported_parts", []),
            "risk_tags": (result or {}).get("risk_tags", []),
            "repair_guidance": repair,
            "deterministic_issues": [issue.code for issue in det_issues],
        }
        if det_verdict and judge_verdict and RANK[det_verdict] > RANK[judge_verdict]:
            entry["override"] = f"确定性层把 {judge_verdict} 压到 {det_verdict}"
        elif det_verdict and judge_verdict is None:
            entry["override"] = f"无 Judge 结论，仅确定性结论 {det_verdict}"
        entries.append(entry)

    counts = {verdict: 0 for verdict in VERDICTS}
    for entry in entries:
        if entry["final_verdict"]:
            counts[entry["final_verdict"]] += 1

    fatal = protocol_errors
    if fatal:
        gate = GATE_INVALID
    elif counts[CONTRADICTED] or counts[UNSUPPORTED]:
        gate = GATE_BLOCKED
    elif counts[PARTIAL]:
        gate = GATE_REVIEW
    elif counts[SUPPORTED] == len(entries) and entries:
        gate = GATE_PASS
    else:
        gate = GATE_INVALID

    verification = "NOT RUN" if not_run else ("INVALID" if fatal else "RUN")

    return {
        "schema_version": SCHEMA_VALIDATION,
        "tool_version": TOOL_VERSION,
        "gate": gate,
        "exit_code": EXIT_CODES[gate],
        "llm_semantic_verification": verification,
        "counts": counts,
        "claims": entries,
        "judge": judge_meta,
        "issues": [issue.as_dict() for issue in _dedupe(errors)],
        "limits": list(LIMITS),
    }


def _dedupe(issues):
    seen, out = set(), []
    for issue in issues:
        key = (issue.code, issue.claim_id, issue.message)
        if key in seen:
            continue
        seen.add(key)
        out.append(issue)
    return out


def render_text(report, input_path="", report_path=""):
    lines = [
        f"ResumeForge Claim Judge 校验 | {report['schema_version']} | 工具 {report['tool_version']}",
        f"输入：{input_path or '(未提供)'} | Judge 输出：{report_path or '(未提供)'}",
        f"结论：{report['gate']}（exit {report['exit_code']}） | 语义核验：{report['llm_semantic_verification']}",
    ]
    counts = " | ".join(f"{name} {count}" for name, count in report["counts"].items() if count)
    lines.append("计数：" + (counts if counts else "无"))
    judge = report.get("judge") or {}
    if judge:
        lines.append(
            f"Judge：{judge.get('provider') or '?'} / {judge.get('model') or '?'} | "
            f"独立性 {judge.get('independence_level') or 'unknown'}"
        )
        if judge.get("weak_independence"):
            lines.append("注意：本次 Judge 不是独立评审（同会话自检/未知），不得表述为独立模型验证。")
    for claim in report["claims"]:
        verdict = claim["final_verdict"] or "NO_VERDICT"
        lines.append(f"[{verdict}] {claim['claim_id']} {claim['claim_text'][:50]}")
        if claim.get("override"):
            lines.append(f"    {claim['override']}")
        if claim.get("reason"):
            lines.append(f"    理由：{claim['reason']}")
        if claim.get("unsupported_parts"):
            lines.append("    无依据部分：" + "；".join(claim["unsupported_parts"]))
        if claim.get("risk_tags"):
            lines.append("    风险标签：" + "、".join(claim["risk_tags"]))
        if claim.get("repair_guidance"):
            lines.append("    修改建议：" + claim["repair_guidance"])
        lines.append(f"    建议动作：{claim['recommended_action']}")
    issues = report.get("issues") or []
    if issues:
        lines.append("问题：")
        for issue in issues:
            lines.append(f"  [{issue['severity']}] {issue['code']} {issue['message']}")
    return "\n".join(lines)


def cmd_validate(args):
    try:
        input_payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as error:
        print(f"错误：读取 Judge 输入失败：{error}", file=sys.stderr)
        return EXIT_CODES[GATE_INVALID]

    report_payload = None
    judge_error = ""
    if args.report:
        try:
            report_payload = json.loads(Path(args.report).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as error:
            judge_error = f"Judge 输出无法解析：{error}"
            report_payload = None

    result = evaluate(input_payload, report_payload, judge_error)
    payload_text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(payload_text, encoding="utf-8")
    print(payload_text if args.json else render_text(result, args.input, args.report or ""))
    return result["exit_code"]


def main(argv=None):
    parser = argparse.ArgumentParser(description="ResumeForge Claim-Evidence LLM Judge（本地、无网络）")
    parser.add_argument("--version", action="version", version=f"claim_judge {TOOL_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    prepare = sub.add_parser("prepare", help="生成 Judge 输入")
    prepare.add_argument("--facts", required=True)
    prepare.add_argument("--claims", required=True)
    prepare.add_argument("--output", required=True, help="输出的 judge_input.json")
    prepare.add_argument("--prompt", help="另存 prompt 为 markdown")
    prepare.add_argument("--skill-version", default=SKILL_VERSION)
    prepare.set_defaults(func=cmd_prepare)

    validate = sub.add_parser("validate", help="校验 Judge 输出")
    validate.add_argument("--input", required=True, help="prepare 生成的 judge_input.json")
    validate.add_argument("--report", help="Judge 输出的 judge_output.json；不提供即视为未执行")
    validate.add_argument("--output", help="校验结论 JSON")
    validate.add_argument("--json", action="store_true")
    validate.set_defaults(func=cmd_validate)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
