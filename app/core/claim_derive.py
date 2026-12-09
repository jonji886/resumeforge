"""Bullet 文本 → Claim 原子的确定性推导（B 组核心）。

背景：此前 Claim 拆解由 LLM 输出，是生成阶段最贵的输出 token；而拆解结果
并不进入交付物（render_markdown 只用 bullet.text），只作为审计中间结构。
B 组把拆解改为引擎确定性推导后：

- claim ↔ fact 的对齐审计（fact_audit 职责拔高 / R05-R07 / 数字溯源）**语义
  不变甚至更强**：claim.action/object 现在是 bullet 原文子串，对 claim 的
  核对即对 bullet 的核对，不存在"LLM 拆歪来误导审计"的输入；
- bullet ↔ claim 的"拆解失真"检查（claim_coverage 字段完整性/完备性/配对）
  对推导产物**天然自洽**——这不是漏洞，是构造性事实：失真前提（两份独立
  产物）已不存在。审计重心整体移到 claim↔fact（唯一外部基准）。
  该语义变化记录于 CHANGELOG。

与审计端共用 app/core/clauses.py 的切分/定位/职责词口径（同一实现原则 C12）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core.anchors import (
    QUALIFIERS, QUALIFIER_TO_LEVEL, RESPONSIBILITY_RANK, extract_anchors,
    inside_any, pii_spans,
)
from app.core.clauses import (
    CLAUSE_SPLIT_NO_ENUM, clause_responsibility, found_words,
    longest_common_substring, rank_of, split_clauses,
)
from app.core.text import bigram_overlap, normalize_text
from app.domain.facts import Fact, ResponsibilityLevel

# fact 归属阈值：分句与事实文本的最长公共子串 ≥ 3 个归一化字符才认为相关。
# 低于 3 字（如都含"系统"）不足以支撑引用关系，宁可回落到 bullet 级引用。
MIN_LCS = 3
# LCS 归属失败后的保守回退：改写句与事实的双向 bigram 包含度。
# 阈值偏高 + 要求至少 4 个共同 bigram，避免"都提到系统"这类弱关联也算引用。
FALLBACK_OVERLAP = 0.6
FALLBACK_MIN_SHARED = 4


@dataclass
class DerivedClaim:
    """推导产物；FactRef 绑定（含 __MISSING__ 哨兵）仍由 _bind 负责。"""

    subject: str
    action: str
    object: str
    scope: str | None = None
    responsibility_level: ResponsibilityLevel | None = None
    fact_ids: list[str] = field(default_factory=list)


def derive_claims(
    bullet_text: str,
    facts: list[Fact],
    bullet_fact_ids: list[str],
) -> list[DerivedClaim]:
    """把一条 Bullet 按分句切成 Claim 原子，并做确定性的事实归属。

    facts 传入准入事实对象（含 content/source_text），bullet_fact_ids 是
    LLM 在 bullet 级给出的引用（作为分句无法可靠归属时的回落，保留模型
    的引用意图；无效 id 原样保留，交给审计判 critical，与旧逻辑一致）。
    """
    normalized = normalize_text(bullet_text)
    # 推导端不切顿号（CLAUSE_SPLIT_NO_ENUM）：见 clauses 模块注释——
    # "独立负责 A、B" 是一个职责断言覆盖两个对象，切碎会丢 B 的职责级。
    clauses = [text for _, text in split_clauses(normalized, CLAUSE_SPLIT_NO_ENUM) if text]
    if not clauses:
        clauses = [normalized]
    fact_haystacks = [
        (fact.fact_id, normalize_text(f"{fact.content} {fact.source.source_text}"))
        for fact in facts
    ]
    claims: list[DerivedClaim] = []
    for clause in clauses:
        claims.append(_derive_clause(clause, fact_haystacks, bullet_fact_ids))
    return claims


def _derive_clause(
    clause: str,
    fact_haystacks: list[tuple[str, str]],
    bullet_fact_ids: list[str],
) -> DerivedClaim:
    words = found_words(clause)
    action, obj = _split_action_object(clause, words)
    scope = _clause_scope(clause)
    level = _top_level(words)
    fact_ids = _match_facts(clause, fact_haystacks) or list(bullet_fact_ids)
    return DerivedClaim(
        subject="候选人", action=action, object=obj, scope=scope,
        responsibility_level=level, fact_ids=fact_ids,
    )


def _split_action_object(clause: str, words: list[str]) -> tuple[str, str]:
    """职责词前缀 → action，其余 → object。

    "独立负责20+家客户技术支持" → ("独立负责", "20+家客户技术支持")；
    无限定词或限定词后置导致 object 为空时，object 回落为整个分句
    （保证审计端 subject/action/object 三字段非空的检查不会误报）。
    """
    if not words:
        return clause, clause
    prefix_end = max(clause.find(word) + len(word) for word in words)
    action = clause[:prefix_end]
    obj = clause[prefix_end:]
    if len(obj) < 2:
        return action, clause
    return action, obj


_QUALIFIER_SET = frozenset(QUALIFIERS)


def _clause_scope(clause: str) -> str | None:
    """分句内的数量/日期锚点（PII 内豁免、限定词剔除），作为 Claim scope。

    限定词已在 action/responsibility_level 中表达，塞进 scope 会让
    fact_audit 的数字扫描域混入非数字噪声（无害但违背字段语义）。
    """
    spans = pii_spans(clause)
    anchors = [
        anchor for anchor, start, end in extract_anchors(clause)
        if anchor not in _QUALIFIER_SET and not inside_any(start, end, spans)
    ]
    return " ".join(anchors) if anchors else None


def _top_level(words: list[str]) -> ResponsibilityLevel | None:
    """命中词的最高 rank → level；职位短语按 lead（与审计端同规则）。"""
    if not words:
        return None
    best_word = max(words, key=rank_of)
    best_rank = rank_of(best_word)
    if best_rank < 0:
        return None
    if best_word in QUALIFIER_TO_LEVEL:
        return QUALIFIER_TO_LEVEL[best_word]  # type: ignore[return-value]
    lead_rank = RESPONSIBILITY_RANK["lead"]
    return "lead" if best_rank == lead_rank else None


def _match_facts(clause: str, fact_haystacks: list[tuple[str, str]]) -> list[str]:
    """分句归属到事实：先按最长公共子串，失败再按 bigram 包含度回退。

    回退解决的是"忠实改写被判无引用"：改写会换掉虚词与语序，LCS 可能只剩
    2-3 字，而实际语义完全由该事实支撑。没有回退时，这类句子拿到
    `__MISSING__` 引用 → R03 CRITICAL 误报（P2 探针 P14/P16）。
    """
    best_len = MIN_LCS - 1
    matched: list[str] = []
    for fact_id, haystack in fact_haystacks:
        overlap, _ = longest_common_substring(clause, haystack)
        if len(overlap) > best_len:
            best_len, matched = len(overlap), [fact_id]
        elif len(overlap) == best_len and len(overlap) >= MIN_LCS:
            matched.append(fact_id)
    if matched:
        return matched

    if len(normalize_text(clause)) < 6:
        return []
    best_score = 0.0
    fallback: list[str] = []
    for fact_id, haystack in fact_haystacks:
        score, shared = bigram_overlap(clause, haystack)
        if shared < FALLBACK_MIN_SHARED or score < FALLBACK_OVERLAP:
            continue
        if score > best_score:
            best_score, fallback = score, [fact_id]
        elif score == best_score:
            fallback.append(fact_id)
    return fallback
