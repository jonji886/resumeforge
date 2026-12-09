"""JD 基础解析：按行分条并做确定性分类（F1.2/F1.3）。

信息缺失一律标 insufficient_information，禁止把"没写"当成"不匹配"。
"""

from __future__ import annotations

import re

from app.domain.jd import JDSource, JDRequirement

_HARD = ("学历", "本科", "硕士", "博士", "经验", "年限", "英语", "语言", "地点", "城市", "工作地")
_BONUS = ("优先", "加分", " bonus", "Bonus")
_RESPONSIBILITY = ("负责", "承担", "参与", "交付", "搭建", "维护", "支持", "推动")
_HIGH = ("必须", "核心", "精通", "熟练", "三年以上", "5年以上")

# 结构性标题行（P1 真实试跑发现：「任职资格要求」「必备资格」被当成 REQ，
# 产生垃圾缺口挤占追问批次）。判定必须保守：含英文技术 token（如
# "精通 Python"）或含数字（年限/规模）的短行都是真实要求，不过滤。
_HEADING_WORDS = (
    "任职资格", "任职要求", "招聘要求", "岗位要求", "职位要求",
    "必备资格", "必备条件", "理想资格", "优先条件", "加分项",
    "岗位职责", "职位描述", "工作内容", "职位介绍", "公司介绍",
    "我们提供", "福利待遇",
)


def analyze_jd_basic(raw_text: str, jd_id: str, source_path: str | None = None) -> JDSource:
    requirements: list[JDRequirement] = []
    for line in raw_text.splitlines():
        text = line.strip().lstrip("-*•· ").strip()
        # Markdown 标题（# / ## 等）是文档结构，不是岗位要求。实测 DeepSeek
        # 解析 MD 格式 JD 时若不过滤，标题会占 9 条 requirement 中的 3 条，
        # 污染 gaps 与证据覆盖率分母。
        if not text or text.startswith("#"):
            continue
        if len(text) < 4:
            continue
        if is_heading_line(text):
            continue
        requirement_type = _classify(text)
        importance = "high" if any(word in text for word in _HIGH) else (
            "low" if requirement_type == "bonus" else "medium"
        )
        requirements.append(
            JDRequirement(
                requirement_id=f"REQ_{len(requirements) + 1:03d}",
                requirement_text=text,
                requirement_type=requirement_type,
                importance=importance,  # type: ignore[arg-type]
                evidence_expectation=_evidence_expectation(requirement_type),
                source_text=text,
                hard_condition_status="insufficient_information",
            )
        )
    return JDSource(jd_id=jd_id, raw_text=raw_text, source_path=source_path, requirements=requirements)


def is_heading_line(text: str) -> bool:
    """结构性标题行判定：纯标题词、短、且不含数字/英文技术 token。

    供 analyze_jd_basic 与缺口识别（build_questions）共用——旧 JD 已入库
    不过重析，只在追问生成端二次过滤，同样走这一个实现（C12）。
    """
    if len(text) > 12 or any(ch.isdigit() for ch in text):
        return False
    if re.search(r"[A-Za-z]{2,}", text):
        return False
    stripped = text.strip("：: ")
    return any(word in stripped for word in _HEADING_WORDS) or (
        stripped in _BARE_HEADINGS
    )


_BARE_HEADINGS = frozenset({"资格", "要求", "职责", "说明", "待遇", "福利"})


def _classify(text: str) -> str:
    if any(word in text for word in _BONUS):
        return "bonus"
    if any(word in text for word in _HARD):
        return "hard_condition"
    if any(word in text for word in _RESPONSIBILITY):
        return "responsibility"
    return "core_capability"


def _evidence_expectation(requirement_type: str) -> list[str]:
    return {
        "hard_condition": ["学历/年限等已确认事实"],
        "core_capability": ["技术栈事实", "项目经历事实"],
        "responsibility": ["工作职责事实", "个人贡献事实"],
        "bonus": ["可选，无证据不判不匹配"],
    }[requirement_type]
