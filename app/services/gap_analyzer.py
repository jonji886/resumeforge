"""缺口识别（F3.1，确定性启发式版）。

算法：对每条 JD requirement 计算证据覆盖率——英文/数字 token 全词匹配，
中文按字符二元组（bigram）匹配；覆盖率不足即生成 Gap，关联 requirement_id。
- hard_condition 的结论只到 uncertain / insufficient_information，禁止二元判断（F1.3）；
- bonus 无证据不算缺口。

局限（必须随结果输出）：这是词面覆盖判断，不等于语义匹配；词面命中也
可能语义不对应。正式岗位匹配分析（⑧）应在事实确认后进行。
追问生成属对话层职责：本模块只产出结构化 Gap，SKILL/CLI 据此组问题。
"""

from __future__ import annotations

import re

from app.core.text import normalize_text
from app.domain.facts import Fact
from app.domain.jd import Gap, JDRequirement, JDSource

_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#./-]+|[0-9][0-9.+]*[a-zA-Z%]*")
_CN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_NOISE_WORDS = (
    "具备", "优先", "经验", "能力", "要求", "岗位", "职责", "任职", "工作",
    "年以上", "及以上", "以下", "相关", "以及", "其中", "至少", "拥有",
)
# 覆盖率阈值：低于该值判缺口。0.45 是保守取值——宁可多报缺口让用户跳过，
# 不可漏报导致简历静默缺证据（C7 同向原则）。
COVERAGE_THRESHOLD = 0.45


def identify_gaps(admissible: list[Fact], pending: list[Fact], jd: JDSource) -> list[Gap]:
    confirmed_text = normalize_text(" ".join(fact.content for fact in admissible))
    all_fact_text = normalize_text(
        " ".join(fact.content for fact in [*admissible, *pending])
    )
    gaps: list[Gap] = []
    for requirement in jd.requirements:
        if requirement.requirement_type == "bonus":
            continue
        confirmed_coverage = _missing_evidence(requirement.requirement_text, confirmed_text)
        if confirmed_coverage is None:
            continue  # 无可核对证据词，不判缺口
        if confirmed_coverage < 1 - COVERAGE_THRESHOLD:
            continue  # 覆盖率达标（缺失占比低于阈值）
        pending_coverage = _missing_evidence(requirement.requirement_text, all_fact_text)
        backed_by_pending = pending_coverage is not None and pending_coverage < confirmed_coverage
        gaps.append(
            Gap(
                gap_id=f"GAP_{requirement.requirement_id}",
                requirement_id=requirement.requirement_id,
                gap_type=_gap_type(requirement),
                reason=(
                    f"JD 要求在已确认事实中的证据覆盖率 {1 - confirmed_coverage:.0%}"
                    f"（阈值 {COVERAGE_THRESHOLD:.0%}）"
                    + (
                        "；纳入待确认事实后覆盖提升，建议先确认相关事实"
                        if backed_by_pending
                        else "；待确认事实亦无支撑，需要追问补充"
                    )
                ),
                priority=_priority(requirement),
            )
        )
    return gaps


NOTE = (
    "缺口识别为词面覆盖判断，不等于语义匹配结论；"
    "hard_condition 一律保持 insufficient_information，不做二元判定（F1.3）。"
)


def _missing_evidence(text: str, haystack: str) -> float | None:
    """返回 haystack 未覆盖的证据词占比（0=全覆盖，1=全缺失）；无证据词返回 None。"""
    # 枚举"或"结构（P1 真实试跑假缺口根因）：JD"计算机、软件工程、人工智能、
    # 信息管理等相关专业"是**命中任一即满足**，但全 bigram 判定把每个专业名
    # 都当必需项，事实只命中"信息管理"仍被稀释成缺口。识别顿号+等/任一结构，
    # 命中任一完整候选词即视为有支撑（0 缺失）。
    if _is_enumeration(text):
        hay_norm = normalize_text(haystack)
        if any(normalize_text(c) in hay_norm for c in _enum_candidates(text)):
            return 0.0
    haystack_lower = haystack.lower()
    evidence: list[str] = []
    for token in _TOKEN_RE.findall(text):
        token_norm = normalize_text(token)
        if len(token_norm) < 2:
            continue
        evidence.append(token_norm)
    for run in _CN_RE.findall(text):
        for index in range(len(run) - 1):
            bigram = run[index:index + 2]
            if any(noise in bigram for noise in _NOISE_WORDS):
                continue
            evidence.append(bigram)
    evidence = list(dict.fromkeys(evidence))
    if not evidence:
        return None
    missing = sum(1 for item in evidence if item.lower() not in haystack_lower)
    return missing / len(evidence)


_ENUM_TAIL = ("等", "任一", "其中", "之一")


def _is_enumeration(text: str) -> bool:
    """顿号分隔 + 结尾含"等/任一"的并列候选结构。"""
    return "、" in text and any(tail in text for tail in _ENUM_TAIL)


def _enum_candidates(text: str) -> list[str]:
    """抽取枚举候选词：顿号/逗号分段，取每段 ≥2 字的纯中文词（剥掉"等相关专业"尾巴）。"""
    candidates: list[str] = []
    for part in re.split(r"[、，,]", text):
        part = re.sub(r"等.*$", "", part).strip()
        for run in _CN_RE.findall(part):
            if len(run) >= 2 and not any(noise in run for noise in _NOISE_WORDS):
                candidates.append(run)
    return candidates


def _priority(requirement: JDRequirement) -> str:
    if requirement.importance == "high":
        return "high"
    if requirement.requirement_type in {"hard_condition", "core_capability"}:
        return "medium" if requirement.importance == "medium" else "low"
    return "medium" if requirement.importance in {"high", "medium"} else "low"


def _gap_type(requirement: JDRequirement) -> str:
    if requirement.requirement_type == "responsibility":
        return "responsibility"
    text = requirement.requirement_text
    # P1 真实试跑发现：学历/年限类硬条件被归为 technical_capability，追问
    # 话术变成"请说明你与「本科学历」相关的技术/能力"——用户一脸懵。
    if any(word in text for word in ("学历", "本科", "硕士", "博士", "大专", "专业")):
        return "education"
    if re.search(r"\d+\s*年", text) or any(word in text for word in ("年限", "工作年限")):
        return "experience"
    if any(word in text for word in ("团队", "跨部门", "推动", "协调")):
        return "personal_contribution"
    if any(word in text for word in ("提升", "增长", "降本", "营收", "转化")):
        return "business_result"
    if any(word in text for word in ("0到1", "全链路", "亿级", "高并发", "规模")):
        return "project_scale"
    return "technical_capability"
