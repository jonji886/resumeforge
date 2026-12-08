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
