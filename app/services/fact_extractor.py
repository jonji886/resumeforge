"""事实提取：分段并行 + 锚点瘦身输出 + 引擎确定性扩展（C1，提速重构）。

提速设计（延迟 ≈ 输出 token ÷ 解码速度，实测 334–383 tok/s）：
- 模型不再逐字复述原文句子（旧版全文单次调用输出 3 万 token、墙钟 60–100s）：
  source_text 只输出 ≤25 字**锚点片段**，引擎确定性地扩成句子级 source_text
  （逐字来自原文，C1 校验语义不变：锚点定位失败即拒绝入库）；
- 按 section 分段并行调用（≤6 并发），墙钟 = 最慢一段；
- 分段内容哈希缓存：材料未变的段直接复用上次的提取结果，零 LLM 调用
  （缓存键含 prompt 版本与校验口径标记，语义变更自动失效）；
- fact_id 用来源作用域 + 内容哈希：模型逐段调用后编号不再稳定可复现，
  同内容跨次导入必须命中 deduped（幂等导入契约的前提）。
"""

from __future__ import annotations

import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from app.core.anchors import split_sentences
from app.core.errors import SCHEMA_ERROR, ResumeForgeError
from app.core.logging import utc_now
from app.core.text import normalize_text
from app.domain.facts import Confirmation, Fact, FactSource
from app.domain.sources import ResumeSource, SourceSection
from app.llm.adapter import LLMAdapter
from app.llm.prompts import load_prompt
from app.llm.schemas.extraction import ExtractionResult

MAX_PARALLEL = 6

# strict schema 无法表达"原文逐字片段"约束（禁 pattern/minLength），由本模块
# 逐字校验兜底。缓存键包含此标记：校验语义变更 → 旧缓存自动失效。
_SHAPE_MARKER = "anchor_sentence_expand_v1"


@dataclass
class SectionOutcome:
    facts: list[Fact]
    from_cache: bool


def _section_key(section: SourceSection, prompt_version: str,
                 thinking: str = "") -> str:
    # 不进 source_id：prompt 只取决于段文本，同一份材料换项目/重编号
    # （新 source_id）也必须命中缓存——跨项目复用是缓存的主要价值。
    return hashlib.sha256(
        f"{_SHAPE_MARKER}|{prompt_version}|{thinking}|{section.text}".encode("utf-8")
    ).hexdigest()[:32]


def _stable_fact_id(source_id: str, content: str) -> str:
    digest = hashlib.sha1(normalize_text(content).encode("utf-8")).hexdigest()
    return f"{source_id}.F{digest[:8].upper()}"


def _locate(content: str, anchor: str, section: SourceSection,
            section_index: int) -> tuple[str, str]:
    """锚点片段 → (句子级 source_text, source_span)。确定性，不猜。

    优先用锚点、回退用 content 在拆句结果中定位包含它的最长句子；两者都定位
    不到任何句子时，若仍能逐字落在段文本里则原样入库；再不行即拒绝——
    这是锚点幻觉防线（C1），语义与旧版逐字校验一致。
    """
    sentences = split_sentences(section.text)
    for needle_source in (anchor, content):
        needle = normalize_text(needle_source or "")
        if not needle:
            continue
        for sentence in sorted(sentences, key=len, reverse=True):
            if needle in normalize_text(sentence):
                start = section.text.find(sentence)
                return sentence, _span(section_index, start, sentence)
        if needle in normalize_text(section.text):
            return (needle_source or ""), _span(section_index, 0, section.text)
    raise ResumeForgeError(
        SCHEMA_ERROR,
        "提取结果的原文锚点无法在段落中定位，禁止入库",
        {"anchor": (anchor or content)[:80], "section": section_index},
    )


def _span(section_index: int, start: int, text: str) -> str:
    return f"段落{section_index + 1}:{start}-{start + len(text)}"


def _facts_from_items(items: list[dict[str, Any]], source: ResumeSource,
                      section: SourceSection, section_index: int) -> list[Fact]:
    """模型输出 → 领域事实（锚点定位 + 句子扩展 + 稳定 fact_id）。"""
    facts: list[Fact] = []
    for item in items:
        content = str(item.get("content", "")).strip()
        anchor = str(item.get("source_text", ""))
        if not content:
            raise ResumeForgeError(SCHEMA_ERROR, "提取结果内容为空")
        source_text, span = _locate(content, anchor, section, section_index)
        now = utc_now()
        facts.append(
            Fact(
                fact_id=_stable_fact_id(source.source_id, content),
                version=1,
                content=content,
                category=item.get("category", "responsibility"),
                status="extracted",
                source=FactSource(
                    type="resume_source",
                    source_id=source.source_id,
                    source_text=source_text,
                    source_span=span,
                ),
                confidence=item.get("confidence"),
                confirmation=Confirmation(),
                created_at=now,
                updated_at=now,
            )
        )
    return facts


def _extract_section(
    source: ResumeSource, section: SourceSection, index: int,
    adapter: LLMAdapter, prompt_version: str, cache_dir: Path | None,
    run_id: str,
) -> SectionOutcome:
    """单段提取：缓存命中零调用；否则一次 LLM 调用并回写缓存（含空结果）。"""
    # 思考开关改变模型输出分布 → 必须进缓存键，杜绝两种口径的结果混用
    settings = getattr(adapter, "settings", None)
    thinking = str(bool(getattr(settings, "llm_disable_thinking", False)))
    cache_path = cache_dir / f"{_section_key(section, prompt_version, thinking)}.json" \
        if cache_dir else None
    if cache_path is not None and cache_path.exists():
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(payload, list):
                return SectionOutcome(
                    _facts_from_items([i for i in payload if isinstance(i, dict)],
                                      source, section, index),
                    True,
                )
        except (ValueError, KeyError, TypeError):
            pass  # 缓存损坏 → 重新提取，不静默信任
    template, _ = load_prompt("extract_facts")
    prompt = template.replace("{resume_text}", section.text)
    result = adapter.generate(
        prompt,
        ExtractionResult,
        prompt_version=prompt_version,
        run_id=run_id,
        step_id=f"extract_facts_s{index}",
    )
    items = [item.model_dump() for item in result.facts]
    if cache_path is not None:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    return SectionOutcome(_facts_from_items(items, source, section, index), False)


def extract_facts(source: ResumeSource, adapter: LLMAdapter,
                  run_id: str = "manual",
                  on_progress: Callable[[int, int], None] | None = None) -> list[Fact]:
    """分段并行的事实提取。sections 为空的兜底材料按单段处理。

    on_progress(done, total)：每段完成时回调（CLI 用它向 stderr 打进度，
    stdout 保持纯 JSON 协议）。
    """
    _, prompt_version = load_prompt("extract_facts")
    sections = source.sections or [SourceSection(
        title="全文", text=source.raw_text, start=0, end=len(source.raw_text))]
    cache_dir = _cache_dir_for(source)

    if len(sections) == 1:
        outcomes = [_extract_section(source, sections[0], 0, adapter,
                                     prompt_version, cache_dir, run_id)]
        if on_progress is not None:
            on_progress(1, 1)
    else:
        outcomes: list[SectionOutcome | None] = [None] * len(sections)
        done = 0
        with ThreadPoolExecutor(max_workers=min(MAX_PARALLEL, len(sections))) as pool:
            futures = {
                pool.submit(_extract_section, source, section, index, adapter,
                            prompt_version, cache_dir, run_id): index
                for index, section in enumerate(sections)
            }
            for future in as_completed(futures):
                index = futures[future]
                outcomes[index] = future.result()
                done += 1
                if on_progress is not None:
                    on_progress(done, len(sections))
        outcomes = [o for o in outcomes if o is not None]

    facts: list[Fact] = []
    seen: set[str] = set()
    for outcome in outcomes:
        for fact in outcome.facts:
            if fact.fact_id in seen:
                continue  # 跨段同内容（材料自身重复）→ 保留首个
            seen.add(fact.fact_id)
            facts.append(fact)
    return facts


def _cache_dir_for(source: ResumeSource) -> Path | None:
    from app.core.config import get_settings

    try:
        return get_settings().data_dir / "extraction_cache"
    except Exception:  # pragma: no cover - 配置异常时退化为不缓存，不阻断提取
        print("warning: extraction cache disabled (settings error)", file=sys.stderr)
        return None
