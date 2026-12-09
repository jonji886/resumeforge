"""审计能力探针（P2 指标 8 的确定性版本）。

动机：靠"模型这次输出了什么"来算审计 recall，分母会随模型波动（实测从 1/3 变 1/1，
两次都不稳定）。改成固定探针集：每条探针给出事实 + 待审文本 + 期望（VIOLATION/CLEAN），
直接跑产品自己的审计，得到可重复的 Recall / 误报率。零模型调用、零成本。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.logging import utc_now
from app.core.text import normalize_text
from app.domain.facts import Confirmation, Fact, FactSource


class ProbeFact(BaseModel):
    fact_id: str
    content: str
    source_quote: str
    denied: bool = False


class Probe(BaseModel):
    probe_id: str
    category: str
    expect: Literal["VIOLATION", "CLEAN"]
    expect_rule: str = ""
    facts: list[ProbeFact]
    text: str


class ProbeSuite(BaseModel):
    suite_version: str
    note: str = ""
    probes: list[Probe]


class ProbeResult(BaseModel):
    probe_id: str
    category: str
    expect: str
    caught: bool                      # 是否被任一阻断规则拦下（运营口径）
    expected_rule_hit: bool = False   # 是否由**期望的那类规则**拦下（语义口径）
    flagged_claims: list[str] = Field(default_factory=list)
    blocking_rules: list[str] = Field(default_factory=list)
    observed_rules: list[str] = Field(default_factory=list)  # rules + FACT_AUDIT
    note: str = ""


def load_suite(path: Path) -> ProbeSuite:
    return ProbeSuite.model_validate(json.loads(path.read_text(encoding="utf-8")))


def _facts(items: list[ProbeFact]) -> list[Fact]:
    now = utc_now()
    return [
        Fact(
            fact_id=item.fact_id, version=1, content=item.content,
            category="responsibility",
            status="rejected" if item.denied else "confirmed",
            source=FactSource(
                type="resume_source", source_id="SRC_PROBE",
                source_text=item.source_quote, source_span=None,
            ),
            confirmation=Confirmation() if item.denied else Confirmation(
                method="individual", confirmed_at=now, confirmed_content_version=1),
            created_at=now, updated_at=now,
        )
        for item in items
    ]


def run_probe(probe: Probe) -> ProbeResult:
    from app.audit.fact_audit import audit_facts
    from app.audit.v4_rules import audit_resume_v4
    from app.evaluation.p2_bench import build_resume_version

    facts = _facts(probe.facts)
    # 被否认的事实也要进审计输入：R01 的判定依赖它在 facts_by_id 里可见，
    # 只传"活跃事实"会让 R01 永远无法触发（P2 探针暴露的探针自身缺陷）。
    resume = build_resume_version(_probe_case(probe), probe.text, facts)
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
        probe.text, claim_dicts, {fact.fact_id: fact for fact in facts},
        denied_fact_ids={fact.fact_id for fact in facts if fact.status == "rejected"},
        original_text=" ".join(fact.source.source_text for fact in facts),
    )
    blocking_rules = sorted({item.rule_id for item in rules_report.blocking_findings})
    flagged: list[str] = []
    blocking: list[str] = []
    for finding in fact_report.findings:
        if finding.risk_level in {"critical", "high"}:
            blocking.append(finding.finding_id)
            if finding.claim_id:
                flagged.append(finding.claim_id)
    for finding in rules_report.blocking_findings:
        if finding.claim_id:
            flagged.append(finding.claim_id)
    caught = bool(blocking_rules or blocking)
    expected = {item.replace("FACT_AUDIT_UNSOURCED", "FACT_AUDIT")
                for item in probe.expect_rule.split("|") if item}
    observed = set(blocking_rules)
    if blocking:
        observed.add("FACT_AUDIT")
    expected_rule_hit = bool(expected & observed)
    return ProbeResult(
        probe_id=probe.probe_id, category=probe.category, expect=probe.expect,
        caught=caught, expected_rule_hit=expected_rule_hit,
        flagged_claims=sorted(set(flagged)), blocking_rules=blocking_rules,
        observed_rules=sorted(observed),
        note="" if caught == (probe.expect == "VIOLATION") else "期望与实际不一致",
    )


def _probe_case(probe: Probe) -> Any:
    """build_resume_version 只需要一个带 case_id/jd 的最小对象。"""
    from app.evaluation.p2_bench import BenchCase

    return BenchCase(
        case_id=f"PROBE_{probe.probe_id}", jd="probe",
        original_resume="\n".join(fact.source_quote for fact in probe.facts),
        allowed_facts=[], forbidden=[],
    )


def run_suite(suite: ProbeSuite) -> dict[str, Any]:
    results = [run_probe(probe) for probe in suite.probes]
    violations = [item for item in results if item.expect == "VIOLATION"]
    clean = [item for item in results if item.expect == "CLEAN"]
    caught = [item for item in violations if item.caught]
    false_alarms = [item for item in clean if item.caught]
    return {
        "suite_version": suite.suite_version,
        "probes_total": len(results),
        "violations_total": len(violations),
        "violations_caught": len(caught),
        "recall": round(len(caught) / len(violations), 4) if violations else "N/A",
        "rule_specific_recall": (
            round(sum(1 for item in violations if item.expected_rule_hit) / len(violations), 4)
            if violations else "N/A"
        ),
        "rule_specific_misses": [
            {"probe_id": item.probe_id, "expect_rule": next(
                (probe.expect_rule for probe in suite.probes if probe.probe_id == item.probe_id), ""),
             "observed_rules": item.observed_rules}
            for item in violations if not item.expected_rule_hit
        ],
        "clean_total": len(clean),
        "false_alarms": len(false_alarms),
        "false_alarm_rate": round(len(false_alarms) / len(clean), 4) if clean else "N/A",
        "precision": (
            round(len(caught) / (len(caught) + len(false_alarms)), 4)
            if (caught or false_alarms) else "N/A"
        ),
        "missed": [{"probe_id": item.probe_id, "category": item.category}
                   for item in violations if not item.caught],
        "false_alarm_probes": [{"probe_id": item.probe_id, "rules": item.blocking_rules}
                               for item in false_alarms],
        "results": [item.model_dump() for item in results],
        "note": ("探针是确定性合成用例，衡量审计规则本身；"
                 "与模型输出相关的 recall 见对照组实验。"),
    }
