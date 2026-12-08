"""Deterministic ATS text-extraction checks (not an LLM opinion)."""

from __future__ import annotations

import re

_SECTION_RE = re.compile(r"(?m)^(#{1,3}\s|工作经历|项目经历|教育背景|教育经历|专业技能|个人简介)")
_BULLET_RE = re.compile(r"(?m)^\s*[-*•]\s+|\d+[.、]\s+")
_CONTACT_RE = re.compile(r"[\w.+-]+@[\w.-]+|1[3-9]\d[-\s]?\d{4}[-\s]?\d{4}")


def check_ats(resume_text: str) -> dict:
    findings: list[str] = []
    sections = len(_SECTION_RE.findall(resume_text))
    bullets = len(_BULLET_RE.findall(resume_text))
    length = len(resume_text.strip())
    has_table = bool(re.search(r"(?m)^\s*\|.*\|\s*$", resume_text))
    has_contact = bool(_CONTACT_RE.search(resume_text))

    score = 1
    if sections >= 3:
        score += 1
    else:
        findings.append("章节少于 3 个，ATS 解析风险上升")
    if bullets >= 3:
        score += 1
    else:
        findings.append("缺少清晰的项目符号结构")
    if 200 <= length <= 6000:
        score += 1
    else:
        findings.append("简历长度异常（过短或过长）")
    if has_contact:
        score += 1
    else:
        findings.append("未识别到联系方式，需人工确认是否为脱敏材料")
    if has_table:
        findings.append("检测到表格，部分 ATS 无法正确解析")
        score -= 1

    return {
        "score": max(1, min(5, score)),
        "sections": sections,
        "bullets": bullets,
        "length": length,
        "has_table": has_table,
        "has_contact": has_contact,
        "findings": findings,
        "method": "deterministic_text_extraction",
    }
