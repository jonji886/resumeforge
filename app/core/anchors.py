"""共享锚点抽取（F2.3 / F6.3 的确定性基础）。

数字、日期、限定词、否定词是 PRD 要求双向核对的锚点：
- Source Coverage：原文锚点必须出现在提取事实中；
- Claim Coverage：Bullet 原文锚点必须出现在某个 Claim 字段中（完备性回查）。

两处必须用同一套抽取规则，否则同一文本在两道审计里判定不一致。
PII 豁免规则同样共用（PRD 7.9.3：隐私字段不进事实库，其内部数字不是必须保留的锚点）。
"""

from __future__ import annotations

import re

from app.core.text import cn_number_to_int, normalize_text

NUMBER_RE = re.compile(
    r"(?<![0-9.])(\d+(?:\.\d+)?)\s*(\+|余|多)?\s*(%|％|家|个|年|月|人|万|亿|倍|次|天|款)?"
)
DATE_RE = re.compile(
    r"(?:19|20)\d{2}\s*[.\-/年]\s*\d{1,2}\s*(?:[.\-/月]\s*\d{1,2}\s*日?)?"
    r"(?:\s*[—\-~至到]\s*(?:(?:19|20)\d{2}\s*[.\-/年]\s*)?\d{1,2}\s*月?)?"
)
CN_NUMBER_RE = re.compile(
    r"([零一二两三四五六七八九十]{1,3})\s*(\+|多|余)?\s*(%|家|个|年|月|人|万|亿|倍|次|天|款)?"
)
SENTENCE_SPLIT = re.compile(r"[\n。；;！？!?]+")

QUALIFIERS = (
    "独立", "主导", "负责", "参与", "协助", "配合", "精通", "熟练", "掌握",
    "熟悉", "了解", "全部", "部分", "首个", "唯一", "未", "没有", "不",
    "全流程", "部分模块", "单一环节",
)

# 职责程度词按 PRD 语义排序（强 → 弱），用于"职责提升"判定。
RESPONSIBILITY_RANK = {
    "independent": 4, "lead": 3, "responsible": 2, "participate": 1, "assist": 0,
}
# 中文限定词 → 最接近的 responsibility_level 映射（只映射职责词，不映射精通程度词）。
# 职位式短语单列（LEAD_TITLE_PHRASES），避免"增长/擅长"里的"长"被误映射。
QUALIFIER_TO_LEVEL = {
    "独立": "independent", "主导": "lead", "负责": "responsible",
    "参与": "participate", "协助": "assist", "配合": "participate",
}
# 出现即视为 lead 级职责的短语（项目负责人 ≈ 主导该角色定位）
LEAD_TITLE_PHRASES = ("项目负责人", "技术负责人", "产品负责人", "交付负责人",
                      "项目经理", "主管", "总监", "组长", "架构师")

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\d)(?:\+?86[-\s]?)?1[3-9]\d{9}(?!\d)")
PHONE_DASHED_RE = re.compile(r"(?<!\d)1[3-9]\d[-\s]\d{4}[-\s]\d{4}(?!\d)")
LANDLINE_RE = re.compile(r"(?<!\d)0\d{2,3}[-\s]\d{7,8}(?!\d)")
ID_CARD_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
PII_RES = (EMAIL_RE, PHONE_RE, PHONE_DASHED_RE, LANDLINE_RE, ID_CARD_RE)
PII_LABEL_HINT = re.compile(
    r"(?:手机|电话|联系方式|邮箱|email|E-mail|微信|QQ)\s*[:：]?", re.IGNORECASE
)


def split_sentences(text: str) -> list[str]:
    return [part for part in SENTENCE_SPLIT.split(text) if part.strip()]


def pii_spans(sentence: str) -> list[tuple[int, int, str]]:
    """返回句中隐私字段的 (起, 止, 名称) 列表。只豁免字段本身，不豁免整句。"""
    spans: list[tuple[int, int, str]] = []
    for pattern, label in (
        (EMAIL_RE, "邮箱"), (PHONE_RE, "手机号"), (PHONE_DASHED_RE, "手机号"),
        (LANDLINE_RE, "固话"), (ID_CARD_RE, "身份证号"),
    ):
        for match in pattern.finditer(sentence):
            spans.append((match.start(), match.end(), label))
    return spans


def inside_any(start: int, end: int, spans: list[tuple[int, int, str]]) -> bool:
    return any(start < span_end and end > span_start for span_start, span_end, _ in spans)


def extract_anchors(sentence: str) -> list[tuple[str, int, int]]:
    """返回 (锚点文本, 起, 止)，位置用于判断锚点是否落在隐私字段内。"""
    anchors: list[tuple[str, int, int]] = []
    for match in DATE_RE.finditer(sentence):
        anchors.append((match.group(0).strip(), match.start(), match.end()))
    for match in NUMBER_RE.finditer(sentence):
        number, suffix, unit = match.group(1), match.group(2), match.group(3)
        anchors.append((f"{number}{suffix or ''}{unit or ''}", match.start(), match.end()))
    for match in CN_NUMBER_RE.finditer(sentence):
        chinese, suffix, unit = match.group(1), match.group(2), match.group(3)
        # 中文数字必须带量词或范围后缀才算数量断言（同 source_coverage 规则）。
        if not (suffix or unit):
            continue
        anchors.append((f"{chinese}{suffix or ''}{unit or ''}", match.start(), match.end()))
    for qualifier in QUALIFIERS:
        start = sentence.find(qualifier)
        if start >= 0:
            anchors.append((qualifier, start, start + len(qualifier)))
    seen: dict[str, tuple[str, int, int]] = {}
    for anchor in anchors:
        seen.setdefault(anchor[0], anchor)
    return list(seen.values())


def anchor_equivalents(anchor: str) -> set[str]:
    """中文数字与阿拉伯数字视为同一锚点，避免归一化假阳性（PRD 11.2.5）。"""
    equivalents = {normalize_text(anchor)}
    match = CN_NUMBER_RE.match(anchor)
    if match:
        value = cn_number_to_int(match.group(1))
        if value is not None:
            equivalents.add(
                normalize_text(f"{value}{match.group(2) or ''}{match.group(3) or ''}")
            )
    return equivalents


def text_contains_anchor(text: str, anchor: str) -> bool:
    """anchor 的任一数字等价形式出现在 text 中即为覆盖。"""
    haystack = normalize_text(text)
    return any(equivalent in haystack for equivalent in anchor_equivalents(anchor))
