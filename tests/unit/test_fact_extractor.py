"""提速重构的回归测试：分段缓存、并行保序、锚点扩展、稳定 fact_id、锚点幻觉防线。"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from app.core.errors import ResumeForgeError
from app.domain.sources import ResumeSource, SourceSection
from app.services.fact_extractor import (
    _locate,
    _stable_fact_id,
    extract_facts,
)
from app.services.resume_parser import build_resume_source


class RecordingAdapter:
    """记录每次调用的 prompt，按 (段文本片段 → facts) 规则返回；线程安全计数。"""

    def __init__(self, facts_by_marker: dict[str, list[dict]] | None = None):
        self.calls: list[str] = []
        self._lock = threading.Lock()
        self.facts_by_marker = facts_by_marker

    def generate(self, prompt, schema, *, prompt_version, run_id, step_id, **kw):
        with self._lock:
            self.calls.append(prompt)
        items = []
        if self.facts_by_marker is not None:
            for marker, facts in self.facts_by_marker.items():
                if marker in prompt:
                    items = facts
                    break
        payload = {"facts": items}
        return schema.model_validate(payload)


def _multi_section_source(source_id: str = "SRC_P") -> ResumeSource:
    sections = [
        SourceSection(title=f"段{i}", text=f"第{i}段内容，负责{i}家客户支持。",
                      start=0, end=20)
        for i in range(1, 5)
    ]
    return ResumeSource(
        source_id=source_id,
        file_name="multi.md",
        file_type="md",
        raw_text="".join(s.text for s in sections),
        sections=sections,
    )


def _anchor_item(marker: str) -> dict:
    return {
        "fact_id": "X1",  # 应被引擎的稳定 ID 覆盖
        "content": f"负责{marker}家客户技术支持",
        "category": "responsibility",
        "source_text": f"负责{marker}家",  # ≤25 字锚点，非整句
        "confidence": 0.9,
    }


def test_anchor_expands_to_full_sentence(monkeypatch, tmp_path: Path):
    """锚点片段应由引擎确定性地扩展为句子级 source_text（逐字来自原文）。"""
    section = SourceSection(title="t", text="2021年，独立负责20+家客户的技术支持。",
                            start=0, end=20)
    sentence, span = _locate("负责20+家客户技术支持", "负责20+家", section, 0)
    # split_sentences 以句号为分隔符，返回的句子不含末尾标点，但逐字来自原文
    assert sentence == "2021年，独立负责20+家客户的技术支持"
    assert span.startswith("段落1:")


def test_hallucinated_anchor_rejected(monkeypatch, tmp_path: Path):
    section = SourceSection(title="t", text="独立负责客户技术支持。", start=0, end=12)
    with pytest.raises(ResumeForgeError) as exc:
        _locate("管理百人团队", "管理百人", section, 0)
    assert "锚点" in str(exc.value.message) or "禁止入库" in str(exc.value.message)


def test_parallel_sections_preserve_order(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("app.core.config.get_settings",
                        lambda: type("S", (), {"data_dir": tmp_path})())
    source = _multi_section_source()
    adapter = RecordingAdapter({
        "第1段": [_anchor_item("1")],
        "第2段": [_anchor_item("2")],
        "第3段": [_anchor_item("3")],
        "第4段": [_anchor_item("4")],
    })
    progress: list[tuple[int, int]] = []
    facts = extract_facts(source, adapter, on_progress=lambda d, t: progress.append((d, t)))
    assert len(adapter.calls) == 4
    # 输出顺序按段落序号，而非完成顺序
    contents = [f.content for f in facts]
    assert contents == [f"负责{i}家客户技术支持" for i in (1, 2, 3, 4)]
    # 进度回调最终收口 4/4，且 total 恒为段数
    assert progress[-1] == (4, 4)
    assert all(t == 4 for _, t in progress)


def test_section_cache_hit_zero_calls(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("app.core.config.get_settings",
                        lambda: type("S", (), {"data_dir": tmp_path})())
    source = _multi_section_source()
    first = RecordingAdapter({"第1段": [_anchor_item("1")], "第2段": [_anchor_item("2")],
                              "第3段": [], "第4段": []})
    extract_facts(source, first)
    assert len(first.calls) == 4

    second = RecordingAdapter()  # 任何调用都会返回空但计数
    facts = extract_facts(source, second)
    assert second.calls == []  # 全段缓存命中，零 LLM 调用
    assert [f.content for f in facts] == ["负责1家客户技术支持", "负责2家客户技术支持"]
    cache_files = list((tmp_path / "extraction_cache").glob("*.json"))
    assert len(cache_files) == 4  # 空结果段也缓存


def test_corrupt_cache_refetches(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("app.core.config.get_settings",
                        lambda: type("S", (), {"data_dir": tmp_path})())
    source = _multi_section_source()
    adapter = RecordingAdapter({f"第{i}段": [] for i in range(1, 5)})
    extract_facts(source, adapter)
    cache_dir = tmp_path / "extraction_cache"
    victim = sorted(cache_dir.glob("*.json"))[0]
    victim.write_text("{broken", encoding="utf-8")

    again = RecordingAdapter({f"第{i}段": [] for i in range(1, 5)})
    extract_facts(source, again)
    assert len(again.calls) == 1  # 仅损坏段重新提取
    assert json.loads(victim.read_text(encoding="utf-8")) == []  # 已回写修复


def test_stable_fact_id_dedup_across_imports(monkeypatch, tmp_path: Path):
    """同内容重导入必须得到同一 fact_id（幂等 deduped 的前提）。"""
    monkeypatch.setattr("app.core.config.get_settings",
                        lambda: type("S", (), {"data_dir": tmp_path})())
    source = _multi_section_source()
    adapter = RecordingAdapter({"第1段": [_anchor_item("1")], "第2段": [],
                                "第3段": [], "第4段": []})
    facts_a = extract_facts(source, adapter)
    facts_b = extract_facts(source, RecordingAdapter())  # 缓存命中路径
    assert facts_a[0].fact_id == facts_b[0].fact_id
    assert facts_a[0].fact_id == _stable_fact_id("SRC_P", "负责1家客户技术支持")
    assert facts_a[0].fact_id.startswith("SRC_P.F")


def test_same_content_in_two_sections_deduped(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("app.core.config.get_settings",
                        lambda: type("S", (), {"data_dir": tmp_path})())
    dup = SourceSection(title="重复", text="负责11家客户支持。", start=0, end=10)
    source = ResumeSource(
        source_id="SRC_D", file_name="d.md", file_type="md",
        raw_text="负责11家客户支持。" * 2,
        sections=[dup, dup],
    )
    adapter = RecordingAdapter({"负责11家": [_anchor_item("11")]})
    # 两段内容相同 → 缓存键也相同，第二段直接命中第一段的缓存文件
    facts = extract_facts(source, adapter)
    assert len(facts) == 1  # 跨段同 fact_id 去重保留首个


def test_single_section_fallback_without_sections(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("app.core.config.get_settings",
                        lambda: type("S", (), {"data_dir": tmp_path})())
    source = build_resume_source("SRC_S", "s.md", "md", "负责客户技术支持")
    source.sections = []  # 兜底：无分段的材料按单段处理
    adapter = RecordingAdapter({"负责客户": []})
    progress: list[tuple[int, int]] = []
    extract_facts(source, adapter, on_progress=lambda d, t: progress.append((d, t)))
    assert len(adapter.calls) == 1
    assert progress == [(1, 1)]
