"""提取门禁（确定性机检，自动准入的唯一依据）。

背景：PRD C2 原要求"仅用户确认的事实可进正式简历"。用户拍板修订为零人工
确认（C2'）：准入依据改为**确定性锚点机检**——机器能证明"改写没有偏离原文"
的部分自动准入，证明不了的保持 pending（不进简历、也不打扰用户），缺口由
gaps 流程暴露。

机检口径与 source_coverage / claim_coverage / fact_audit 共用同一套
anchors 原语，保证各道审计判定一致（PRD 11.2.5）。四条硬规则，全部只拦
"夸大方向"的失真（保守改写放行，最终由导出 diff 人工兜底）：

1. 数量锚点：content 中的每个数字/日期断言必须能在 source_text（逐字原文）
   中找到等价形式（中文数字与阿拉伯数字双向互认）；
2. 职责升级：content 的职责限定词等级不得高于 source_text 的最高等级；
3. 技能熟练度升级：精通/熟练/掌握/熟悉/了解 按等级排序，同样不得升级；
4. 排他性断言：全部/首个/唯一/全流程 必须在原文中逐字存在。

反向核对（原文锚点必须出现在提取事实中）由 source_coverage 审计承担，
不在本模块重复。本模块禁止使用 confidence 或任何概率信号（守卫测试约束）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core.anchors import (
    CN_NUMBER_RE, DATE_RE, NUMBER_RE, QUALIFIER_TO_LEVEL, RESPONSIBILITY_RANK,
    text_contains_anchor,
)
from app.core.text import cn_number_to_int, normalize_text

RULE_VERSION = "extract_gate_v2"

# 技能熟练度等级（强 → 弱）。与职责词分开排序：两者语义不可互换。
SKILL_PROFICIENCY_RANK = {"精通": 4, "熟练": 3, "掌握": 2, "熟悉": 1, "了解": 0}

# 排他性/范围最大化断言：出现即必须在原文逐字存在，否则视为无中生有。
EXCLUSIVE_WORDS = ("全部", "首个", "唯一", "全流程")


@dataclass
class GateResult:
    fact_id: str
    passed: bool
    violations: list[str] = field(default_factory=list)

    @property
    def reason(self) -> str:
        return "；".join(self.violations)


def _quantity_anchors(text: str) -> set[str]:
    """数量断言锚点（数字+可选后缀量词、日期、带量词中文数字）。与 extract_anchors
    同口径，但独立遍历整段文本而非单句。"""
    anchors: set[str] = set()
    for match in DATE_RE.finditer(text):
        anchors.add(match.group(0).strip())
    for match in NUMBER_RE.finditer(text):
        number, suffix, unit = match.group(1), match.group(2), match.group(3)
        anchors.add(f"{number}{suffix or ''}{unit or ''}")
    for match in CN_NUMBER_RE.finditer(text):
        chinese, suffix, unit = match.group(1), match.group(2), match.group(3)
        if not (suffix or unit):
            continue
        anchors.add(f"{chinese}{suffix or ''}{unit or ''}")
    return anchors


def _haystack_variants(text: str) -> list[str]:
    """原文的归一化形式 + 中文数量词展开为阿拉伯数字的形式。

    text_contains_anchor 只把"锚点"做中→阿等价；原文侧写中文数字、content 侧
    写阿拉伯数字时需要反向展开（确定性变换，不猜复杂表达：cn_number_to_int
    返回 None 的保持原样）。
    """
    base = normalize_text(text)
    variants = [base]

    def _to_arabic(match) -> str:
        value = cn_number_to_int(match.group(1))
        if value is None:
            return match.group(0)
        return f"{value}{match.group(2) or ''}{match.group(3) or ''}"

    expanded = CN_NUMBER_RE.sub(_to_arabic, base)
    if expanded != base:
        variants.append(expanded)
    return variants


def _contains_any(variants: list[str], anchor: str) -> bool:
    """锚点的任一数字等价形式出现在原文任一展开形式中即为覆盖（双向互认）。"""
    from app.core.anchors import anchor_equivalents

    equivalents = anchor_equivalents(anchor)
    return any(eq in variant for variant in variants for eq in equivalents)


def _qualifier_levels(text: str) -> dict[str, str]:
    """文本中出现的职责限定词 → level 映射（只取 QUALIFIER_TO_LEVEL 中的职责词）。"""
    found: dict[str, str] = {}
    for qualifier in QUALIFIER_TO_LEVEL:
        if qualifier in text:
            found[qualifier] = QUALIFIER_TO_LEVEL[qualifier]
    return found


def _proficiency_levels(text: str) -> dict[str, int]:
    found: dict[str, int] = {}
    for word, rank in SKILL_PROFICIENCY_RANK.items():
        if word in text:
            found[word] = rank
    return found


def check_fact(fact_id: str, content: str, source_text: str) -> GateResult:
    """对单条事实跑四条硬规则。source_text 是逐字原文（提取入库时已验证可定位）。"""
    violations: list[str] = []
    variants = _haystack_variants(source_text)

    # 规则1：content 的每个数量锚点必须在原文中有等价形式
    for anchor in sorted(_quantity_anchors(content)):
        if not _contains_any(variants, anchor):
            violations.append(f"数量锚点「{anchor}」在原文中不存在")

    # 规则2：职责等级不得高于原文出现的最高等级
    content_levels = _qualifier_levels(content)
    source_levels = _qualifier_levels(source_text)
    if content_levels and not source_levels:
        violations.append(
            f"content 出现职责词「{'、'.join(sorted(content_levels))}」但原文无任何职责词"
        )
    elif content_levels and source_levels:
        source_max = max(RESPONSIBILITY_RANK[lv] for lv in source_levels.values())
        for word, level in sorted(content_levels.items()):
            if RESPONSIBILITY_RANK[level] > source_max:
                violations.append(
                    f"职责升级：content 用「{word}」({level}) 高于原文最高等级 "
                    f"({'、'.join(sorted(source_levels))})"
                )

    # 规则3：技能熟练度不得升级（保守降级放行）
    content_prof = _proficiency_levels(content)
    source_prof = _proficiency_levels(source_text)
    if content_prof and not source_prof:
        violations.append(
            f"content 出现熟练度断言「{'、'.join(sorted(content_prof))}」但原文无任何熟练度词"
        )
    elif content_prof and source_prof:
        source_max = max(source_prof.values())
        for word, rank in sorted(content_prof.items()):
            if rank > source_max:
                violations.append(
                    f"熟练度升级：content 用「{word}」高于原文最高熟练度 "
                    f"({'、'.join(sorted(source_prof))})"
                )

    # 规则4：排他性断言必须逐字来自原文
    normalized_content = normalize_text(content)
    for word in EXCLUSIVE_WORDS:
        if word in normalized_content and not any(word in v for v in variants):
            violations.append(f"排他性断言「{word}」在原文中不存在")

    return GateResult(fact_id=fact_id, passed=not violations, violations=violations)


def check_facts(items: list[tuple[str, str, str]]) -> dict[str, GateResult]:
    """批量机检：items 为 (fact_id, content, source_text)，返回 fact_id → GateResult。"""
    return {fact_id: check_fact(fact_id, content, source_text)
            for fact_id, content, source_text in items}
