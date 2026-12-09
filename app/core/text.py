"""文本归一化：中文数字、全角符号与空白差异会造成锚点比对假阳性（PRD 11.2.5）。"""

from __future__ import annotations

import re
import unicodedata

_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def normalize_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text)
    return re.sub(r"\s+", "", normalized)


def cn_number_to_int(text: str) -> int | None:
    """处理"二十""三十五"这类简单中文数字；复杂表达返回 None 而不是猜。"""
    if text in _CN_DIGITS:
        return _CN_DIGITS[text]
    if len(text) == 2 and text[0] == "十":
        return 10 + _CN_DIGITS.get(text[1], -1)
    if len(text) == 2 and text[1] == "十":
        return _CN_DIGITS.get(text[0], -1) * 10
    if len(text) == 3 and text[1] == "十":
        tens = _CN_DIGITS.get(text[0])
        ones = _CN_DIGITS.get(text[2])
        if tens is not None and ones is not None:
            return tens * 10 + ones
    return None


def bigram_overlap(left: str, right: str) -> tuple[float, int]:
    """双向 bigram 包含度（交集 / 较短一侧）与交集大小。

    用于字面 LCS 归属失败后的保守回退：改写句与事实常常只共享一部分措辞，
    LCS 会短到 2-3 字而判成"无引用"，把忠实改写误报成无依据（P2 探针实测）。
    """
    import re as _re

    def grams(text: str) -> set[str]:
        normalized = normalize_text(text).lower()
        normalized = _re.sub(r"[^\w\u4e00-\u9fff]+", "", normalized)
        return {normalized[i:i + 2] for i in range(len(normalized) - 1)}

    left_grams, right_grams = grams(left), grams(right)
    if len(left_grams) < 3 or len(right_grams) < 3:
        return 0.0, 0
    shared = left_grams & right_grams
    return len(shared) / min(len(left_grams), len(right_grams)), len(shared)
