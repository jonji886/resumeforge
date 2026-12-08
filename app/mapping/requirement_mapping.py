"""Deterministic requirement mapping.

No model is trusted to decide matching here. Token overlap is a coarse, auditable
heuristic; TRANSFERABLE always keeps an explicit difference note. MISSING is only
produced from an explicit user denial, never from absence of evidence.
"""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.core.paths import safe_user_path
from app.domain.facts import Fact
from app.domain.jd import JDRequirement

MatchType = Literal["DIRECT", "TRANSFERABLE", "UNKNOWN", "MISSING"]
Priority = Literal["P0", "P1", "P2"]


class RequirementMapping(BaseModel):
    requirement_id: str
    priority: Priority
    match_type: MatchType
    fact_ids: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    difference_note: str = ""
    reason: str

    @model_validator(mode="after")
    def _consistency(self) -> "RequirementMapping":
        if self.match_type == "MISSING" and (self.fact_ids or self.evidence):
            raise ValueError("MISSING 不得携带事实或证据")
        if self.match_type in {"DIRECT", "TRANSFERABLE"} and not self.fact_ids:
            raise ValueError(f"{self.match_type} 必须携带 fact_ids")
        if self.match_type == "TRANSFERABLE" and not self.difference_note:
            raise ValueError("TRANSFERABLE 必须保留能力差异说明，不能写成完全符合")
        if self.match_type == "UNKNOWN" and (self.fact_ids or self.evidence):
            raise ValueError("UNKNOWN 不得伪装成已匹配")
        return self


def priority_of(requirement: JDRequirement) -> Priority:
    return {"high": "P0", "medium": "P1", "low": "P2"}[requirement.importance]


_STOPWORDS = {"负责", "参与", "具备", "熟悉", "掌握", "优先", "经验", "能力", "工作", "相关", "以及", "能够"}


def _tokens(text: str) -> set[str]:
    lowered = text.lower()
    ascii_tokens = {m.group(0) for m in re.finditer(r"[a-z][a-z0-9+#.]*", lowered) if len(m.group(0)) >= 2}
    cjk_tokens: set[str] = set()
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        cjk_tokens.update(run[i:i + 2] for i in range(len(run) - 1))
    return (ascii_tokens | cjk_tokens) - _STOPWORDS


def map_requirements(
    requirements: list[JDRequirement],
    facts: list[Fact],
    denied_requirement_ids: set[str] | None = None,
    denied_fact_ids: set[str] | None = None,
) -> list[RequirementMapping]:
    """Map each requirement to admissible facts only.

    Denied facts are excluded from evidence. UNKNOWN means "not enough information",
    not "does not match".
    """
    denied_requirements = denied_requirement_ids or set()
    denied_facts = denied_fact_ids or set()
    eligible = [
        fact for fact in facts
        if fact.admissible and fact.fact_id not in denied_facts and fact.status != "rejected"
    ]
    mappings: list[RequirementMapping] = []
    for requirement in requirements:
        priority = priority_of(requirement)
        if requirement.requirement_id in denied_requirements:
            mappings.append(RequirementMapping(
                requirement_id=requirement.requirement_id,
                priority=priority,
                match_type="MISSING",
                reason="用户明确确认不具备该经历或能力，才允许标记 MISSING",
            ))
            continue

        req_tokens = _tokens(requirement.requirement_text)
        if not req_tokens:
            mappings.append(RequirementMapping(
                requirement_id=requirement.requirement_id,
                priority=priority,
                match_type="UNKNOWN",
                reason="需求文本无可比对关键词，保持 UNKNOWN，不推断不匹配",
            ))
            continue

        scored: list[tuple[float, Fact]] = []
        for fact in eligible:
            overlap = req_tokens & _tokens(fact.content)
            if not overlap:
                continue
            score = len(overlap) / len(req_tokens)
            scored.append((score, fact))
        if not scored:
            mappings.append(RequirementMapping(
                requirement_id=requirement.requirement_id,
                priority=priority,
                match_type="UNKNOWN",
                reason="未找到可核对的已准入事实；UNKNOWN 不等于不匹配",
            ))
            continue

        score, best = max(scored, key=lambda item: item[0])
        if score >= 0.6 and len(req_tokens & _tokens(best.content)) >= 2:
            mappings.append(RequirementMapping(
                requirement_id=requirement.requirement_id,
                priority=priority,
                match_type="DIRECT",
                fact_ids=[best.fact_id],
                evidence=[best.content],
                reason=f"已准入事实直接覆盖需求（词项覆盖 {score:.2f}）",
            ))
        else:
            mappings.append(RequirementMapping(
                requirement_id=requirement.requirement_id,
                priority=priority,
                match_type="TRANSFERABLE",
                fact_ids=[best.fact_id],
                evidence=[best.content],
                difference_note="仅为可迁移经验，需人工确认能力边界，不得写成完全符合",
                reason=f"部分词项重合（{score:.2f}），能力差异未消除",
            ))
    return mappings


def save_mappings(jd_id: str, mappings: list[RequirementMapping]) -> Path:
    path = safe_user_path(f"mappings/{jd_id}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps([item.model_dump() for item in mappings], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def load_mappings(jd_id: str) -> list[RequirementMapping]:
    path = safe_user_path(f"mappings/{jd_id}.json")
    if not path.exists():
        return []
    return [RequirementMapping.model_validate(item) for item in json.loads(path.read_text(encoding="utf-8"))]
