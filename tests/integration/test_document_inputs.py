"""Untrusted document inputs: supported text, explicit image fallback, loud missing deps."""

from __future__ import annotations

import builtins
import json
from pathlib import Path

import pytest

from app.cli.commands import main
from app.core.errors import UnsupportedFormatError
from app.services.document_parser import IMAGE_MESSAGE, parse_document_text


def test_text_files_parse(tmp_path: Path):
    path = tmp_path / "resume.md"
    path.write_text("# 简历\n参与客户支持20+家", encoding="utf-8")
    assert "20+" in parse_document_text(path)


def test_images_require_vision_and_never_pretend(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                                 monkeypatch: pytest.MonkeyPatch):
    image = tmp_path / "jd.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    monkeypatch.setattr("sys.argv", ["resumeforge", "analyze-jd", str(image)])
    code = main()
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["code"] == "UNSUPPORTED_FORMAT"
    assert "视觉能力" in payload["message"]
    with pytest.raises(UnsupportedFormatError) as error:
        parse_document_text(image)
    assert IMAGE_MESSAGE in error.value.message


@pytest.mark.parametrize("suffix,module", [(".docx", "docx"), (".pdf", "pypdf")])
def test_missing_optional_dependency_fails_loudly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                   suffix: str, module: str):
    path = tmp_path / f"material{suffix}"
    path.write_bytes(b"dummy")
    original = builtins.__import__
    def blocked(name: str, *args, **kwargs):
        if name == module:
            raise ImportError("blocked for test")
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", blocked)
    with pytest.raises(UnsupportedFormatError) as error:
        parse_document_text(path)
    assert "转为 Markdown / TXT" in error.value.message
