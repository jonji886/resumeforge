"""Claim Verifier 的模型接线（V4 Phase 3 的 --verify 路径）。

`app/audit/claim_verifier.py` 只做纯逻辑：白名单 bundle、结论 Schema、门禁判定，
模型作为 callable 从外部注入。这里负责把 Reviewer 端点接成那个 callable，并把
领域对象组装成 bundle。

未配置裁判模型时显式报错，不回退成主模型自审（C10）——同模型核验等于假核验。
"""

from __future__ import annotations

from typing import Any

from app.audit.claim_verifier import (
    VerificationReport, build_verifier_bundle, verify_claims,
)
from app.core.errors import MODEL_UNAVAILABLE, ResumeForgeError
from app.domain.claims import ResumeVersion
from app.domain.facts import Fact
from app.llm.adapter import LLMAdapter
from app.llm.prompts import load_prompt
from app.llm.schemas.verification import ClaimVerdictList
from app.services.fact_manager import FactManager
from app.storage.database import Database
from app.storage.repositories.source_repo import SourceRepository


def build_bundle(
    db: Database, resume: ResumeVersion, facts_by_ref: dict[tuple[str, int], Fact]
) -> dict:
    """组装核验输入：只有材料，没有生成侧解释。

    user_answers 目前没有独立持久化载体（用户补充走 facts.update 的 note），
    如实传空数组，不做伪造。
    """
    sources = SourceRepository(db)
    source_text = ""
    for fact in facts_by_ref.values():
        source = sources.get_resume(fact.source.source_id)
        if source is not None:
            source_text = source.raw_text
            break

    confirmed_facts = [
        {
            "fact_id": fact.fact_id,
            "version": fact.version,
            "status": fact.status,
            "content": fact.content,
            "source_text": fact.source.source_text,
        }
        for fact in facts_by_ref.values()
    ]
    claims = []
    for bullet in resume.bullets:
        for claim in bullet.claims:
            claims.append({
                "claim_id": claim.claim_id,
                "subject": claim.subject,
                "action": claim.action,
                "object": claim.object,
                "scope": claim.scope or "",
                "responsibility_level": claim.responsibility_level or "",
                "fact_refs": [
                    {
                        "fact_id": ref.fact_id,
                        "version": ref.version,
                        "content": (
                            facts_by_ref[(ref.fact_id, ref.version)].content
                            if (ref.fact_id, ref.version) in facts_by_ref else ""
                        ),
                    }
                    for ref in claim.fact_refs
                ],
            })
    return build_verifier_bundle(
        original_resume=source_text,
        confirmed_facts=confirmed_facts,
        user_answers=[],
        claim_map={"claims": claims},
        final_resume="\n".join(bullet.text for bullet in resume.bullets),
    )


def audit_claims(bundle: dict, settings: Any, run_id: str = "manual") -> VerificationReport:
    if settings is not None and not settings.reviewer_configured:
        raise ResumeForgeError(
            MODEL_UNAVAILABLE,
            "裁判模型未配置，Claim 核验拒绝以主模型自审代替（C10）",
        )
    adapter = LLMAdapter(settings=settings, role="reviewer")
    template, version = load_prompt("verify_claims")

    def assemble(payload: dict) -> str:
        prompt = template
        prompt = prompt.replace("{original_resume}", payload["original_resume"][:6000] or "（空）")
        prompt = prompt.replace("{confirmed_facts}", _facts_text(payload["confirmed_facts"]))
        prompt = prompt.replace("{user_answers}", _answers_text(payload["user_answers"]))
        prompt = prompt.replace("{claim_map}", _claims_text(payload["claim_map"]))
        prompt = prompt.replace("{final_resume}", payload["final_resume"][:6000] or "（空）")
        return prompt

    def judge(payload: dict) -> list[dict]:
        result: ClaimVerdictList = adapter.generate(
            assemble(payload),
            ClaimVerdictList,
            prompt_version=version,
            temperature=0.0,
            run_id=run_id,
            step_id="verify_claims",
        )
        return [item.model_dump() for item in result.items]

    return verify_claims(bundle, judge, model_isolated=True)


def _facts_text(facts: list[dict]) -> str:
    if not facts:
        return "（无）"
    return "\n".join(
        f"- {item['fact_id']}@v{item['version']} [{item['status']}]: {item['content']}\n"
        f"  原文引用: {item['source_text']}"
        for item in facts
    )


def _answers_text(answers: list[dict]) -> str:
    if not answers:
        return "（无）"
    return "\n".join(f"- {item}" for item in answers)


def _claims_text(claim_map: dict) -> str:
    claims = claim_map.get("claims", [])
    if not claims:
        return "（无）"
    lines = []
    for item in claims:
        refs = [f"{ref['fact_id']}@v{ref['version']}" for ref in item.get("fact_refs", [])]
        lines.append(
            f"- {item['claim_id']}: 主体={item.get('subject','')} 动作={item.get('action','')} "
            f"对象={item.get('object','')} 范围={item.get('scope') or '-'} "
            f"职责级={item.get('responsibility_level') or '-'} 引用={refs}"
        )
    return "\n".join(lines)


def audit_resume_version(
    db: Database, resume: ResumeVersion, settings: Any, run_id: str = "manual"
) -> VerificationReport:
    """便捷入口：自己收集被引用事实 → 组 bundle → 核验。"""
    manager = FactManager(db)
    facts_by_ref: dict[tuple[str, int], Fact] = {}
    for bullet in resume.bullets:
        for claim in bullet.claims:
            for ref in claim.fact_refs:
                pair = (ref.fact_id, ref.version)
                if pair in facts_by_ref:
                    continue
                fact = manager.repo.get(*pair)
                if fact is not None:
                    facts_by_ref[pair] = fact
    return audit_claims(build_bundle(db, resume, facts_by_ref), settings, run_id=run_id)
