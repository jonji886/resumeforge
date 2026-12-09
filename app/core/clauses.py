"""Bullet 分句与职责-对象定位的共享原语。

生成端的 Claim 推导（app/core/claim_derive.py）与审计端的配对核对
（app/audit/claim_coverage.py）必须使用**同一套**切分、定位与职责词口径，
否则同一段文本在推导与核对两侧判定不一致，会产生结构性假阳性/假阴性。

这些函数原先是 claim_coverage.py 的私有实现；B 组（引擎确定性推导 Claim）
落地时提取至此，审计侧改为引用，行为不变（回归见 test_claim_coverage.py，
推导侧见 test_claim_derive.py 的一致性断言）。
"""

from __future__ import annotations

from app.core.anchors import LEAD_TITLE_PHRASES, QUALIFIER_TO_LEVEL, RESPONSIBILITY_RANK

CLAUSE_SPLIT_CHARS = "，,。；;、！!？?\n"
# 推导端分句不切顿号："独立负责 A、B" 语义是对 A 和 B 都独立负责，
# 切开会让 "B" 独立成 claim 并丢失职责级（P1 真实试跑发现的 claim 膨胀+
# level 丢失 bug）。审计端配对核对仍切顿号——object 定位落在首个子分句，
# 职责词判定结果一致，两端不冲突。
CLAUSE_SPLIT_NO_ENUM = "，,。；;！!？?\n"
_PHRASE_RANK = RESPONSIBILITY_RANK["lead"]  # "项目负责人"等职位短语 ≈ lead


def split_clauses(normalized: str,
                  separators: str = CLAUSE_SPLIT_CHARS) -> list[tuple[int, str]]:
    """把归一化文本按中文标点切分为 (起始偏移, 分句)。"""
    clauses: list[tuple[int, str]] = []
    start = 0
    for index, char in enumerate(normalized + "，"):
        if char in separators:
            if index > start:
                clauses.append((start, normalized[start:index]))
            start = index + 1
    return clauses


def clause_at(clauses: list[tuple[int, str]], position: int) -> str:
    for start, text in clauses:
        if start <= position < start + len(text):
            return text
    # 定位落在分隔符上：取前一个分句（职责词通常在对象之前）
    for start, text in reversed(clauses):
        if start <= position:
            return text
    return ""


def rank_of(word: str) -> int:
    """职责词/负责人短语 → rank。非职责词（如"精通"）返回 -1。"""
    if word in QUALIFIER_TO_LEVEL:
        return RESPONSIBILITY_RANK[QUALIFIER_TO_LEVEL[word]]
    if word in LEAD_TITLE_PHRASES:
        return _PHRASE_RANK
    return -1


def found_words(clause: str) -> list[str]:
    """分句中出现的职责词与负责人短语，保持 anchors 模块的声明顺序。"""
    found = [word for word in QUALIFIER_TO_LEVEL if word in clause]
    found += [phrase for phrase in LEAD_TITLE_PHRASES if phrase in clause]
    return found


def clause_responsibility(clause: str) -> tuple[int | None, list[str]]:
    """（最高 rank, 命中词列表）——与 claim_coverage 原私有函数逐行为等价。"""
    found = found_words(clause)
    if not found:
        return None, []
    return max(rank_of(word) for word in found), found


def locate_object(normalized_bullet: str, object_norm: str) -> int | None:
    """在归一化 Bullet 中定位对象短语；精确失败时退化为截断匹配（≥3 字）。

    与审计端共用：推导出的 object 定位结果必须与核对结果一致。
    """
    pos = normalized_bullet.find(object_norm)
    if pos >= 0:
        return pos
    for start in range(len(object_norm) - 2):
        probe = object_norm[start:]
        found = normalized_bullet.find(probe)
        if found >= 0 and len(probe) >= 3:
            # 尾部截断匹配：对象被改写过，只匹配到前缀也接受
            return found
    for end in range(len(object_norm), 2, -1):
        probe = object_norm[:end]
        found = normalized_bullet.find(probe)
        if found >= 0 and len(probe) >= 3:
            return found
    return None


def longest_common_substring(a: str, b: str) -> tuple[str, int]:
    """（最长公共子串, 在 a 中的起始位置）。任一为空 → ("", -1)。"""
    if not a or not b:
        return "", -1
    best_len, best_pos = 0, 0
    previous = [0] * (len(b) + 1)
    for i in range(1, len(a) + 1):
        current = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                current[j] = previous[j - 1] + 1
                if current[j] > best_len:
                    best_len, best_pos = current[j], i - current[j]
        previous = current
    return a[best_pos:best_pos + best_len], best_pos
