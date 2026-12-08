"""Export claim_map.json: every important claim maps to fact IDs and evidence.

The resume body never displays internal IDs. This file is the machine-readable
bridge between generated text and the candidate fact store.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.core.paths import safe_user_path
from app.domain.claims import ResumeVersion
from app.domain.facts import Fact


def build_claim_map(
    resume: ResumeVersion,
    facts_by_ref: dict[tuple[str, int], Fact],
) -> dict:
    claims: list[dict] = []
    unsupported: list[str] = []
    for bullet in resume.bullets:
        for claim in bullet.claims:
            refs = []
            for ref in claim.fact_refs:
                fact = facts_by_ref.get((ref.fact_id, ref.version))
                refs.append({
                    "fact_id": ref.fact_id,
                    "version": ref.version,
                    "content": fact.content if fact else None,
                    "source_type": fact.source.type if fact else None,
                    "source_id": fact.source.source_id if fact else None,
                    "source_text": fact.source.source_text if fact else None,
                    "source_span": fact.source.source_span if fact else None,
                })
            if any(item["content"] is None for item in refs):
                unsupported.append(claim.claim_id)
            claims.append({
                "claim_id": claim.claim_id,
                "bullet_id": claim.bullet_id,
                "bullet_text": bullet.text,
                "subject": claim.subject,
                "action": claim.action,
                "object": claim.object,
                "scope": claim.scope,
                "responsibility_level": claim.responsibility_level,
                "fact_refs": refs,
            })
    return {
        "schema_version": "rf-claim-map/1",
        "resume_version_id": resume.resume_version_id,
        "claim_count": len(claims),
        "unsupported_claim_ids": unsupported,
        "claims": claims,
        "disclaimer": "Claim map is an internal audit artifact; do not display IDs in the resume body.",
    }


def write_claim_map(resume: ResumeVersion, facts_by_ref: dict[tuple[str, int], Fact]) -> Path:
    path = safe_user_path(f"outputs/{resume.resume_version_id}.claim_map.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(build_claim_map(resume, facts_by_ref), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path
