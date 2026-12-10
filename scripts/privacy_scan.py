#!/usr/bin/env python3
"""ResumeForge 隐私扫描与脱敏工具（仅标准库、无网络）。

用途
    1. 提交前自查：简历、JD、日志、测试数据里有没有手机号/邮箱/身份证/密钥。
    2. 脱敏：把文本中的联系方式替换成掩码，便于写进 issue 或公开报告。
    3. CI 门禁：--fail-on high 时发现高风险项返回退出码 1。

用法
    python3 scripts/privacy_scan.py . --synthetic evals/case_studies
    python3 scripts/privacy_scan.py README.md --json
    python3 scripts/privacy_scan.py --redact some_resume.md > redacted.md

退出码
    0  未发现达到 --fail-on 阈值的项
    1  发现达到阈值的项
    2  参数/路径错误

注意：姓名识别只覆盖「姓名：X」这类带标签写法，正文里无标签的中文姓名不识别。
这是刻意的取舍——中文姓名无法用正则可靠识别，误报会比漏报更糟。该限制写在
README「隐私与安全」和「已知限制」里，不要在报告里声称已覆盖全部 PII。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

SKIP_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    ".idea",
    ".vscode",
    "dist",
    "build",
}
SKIP_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf", ".zip", ".gz", ".tar",
    ".woff", ".woff2", ".ttf", ".ico", ".mp4", ".mov", ".xlsx", ".docx", ".pptx",
}
MAX_BYTES = 2 * 1024 * 1024

_SEVERITY = {
    "SECRET": "CRITICAL",
    "ID_CARD": "HIGH",
    "BANK_CARD": "HIGH",
    "PHONE": "HIGH",
    "EMAIL": "HIGH",
    "ADDRESS": "MEDIUM",
    "NAME": "MEDIUM",
}
_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}

_PATTERNS = (
    ("SECRET", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    (
        "SECRET",
        re.compile(
            r"(?i)\b(?:api[_-]?key|apikey|access[_-]?token|secret[_-]?key|client[_-]?secret|password)"
            r"\s*[:=]\s*['\"]?[A-Za-z0-9_\-./+=]{12,}"
        ),
    ),
    ("ID_CARD", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("BANK_CARD", re.compile(r"(?<!\d)\d{16,19}(?!\d)")),
    (
        "PHONE",
        re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)|(?<!\d)1[3-9]\d[-\s]\d{4}[-\s]\d{4}(?!\d)"),
    ),
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("ADDRESS", re.compile(r"(?:住址|家庭地址|通讯地址|Address)\s*[:：]\s*\S{6,40}")),
    # (?<![A-Za-z]) 排除 displayName / userName 这类驼峰键名被当成姓名标签。
    (
        "NAME",
        re.compile(
            r"(?<![A-Za-z])(?:姓名|Name)\s*[:：]\s*[\u4e00-\u9fff]{2,4}"
            r"|(?<![A-Za-z])(?:姓名|Name)\s*[:：]\s*[A-Z][a-z]+ ?[A-Z][a-z]+"
        ),
    ),
)

SYNTHETIC_EMAIL_DOMAINS = ("example.com", "example.org", "example.net", "test.com")


@dataclass
class Finding:
    path: str
    line: int
    kind: str
    severity: str
    preview: str
    note: str = ""


def mask(kind, text):
    if kind == "EMAIL":
        local, _, domain = text.partition("@")
        return f"{local[:1]}***@{domain}"
    if kind == "PHONE":
        digits = re.sub(r"\D", "", text)
        return f"{digits[:3]}****{digits[-4:]}" if len(digits) == 11 else "1**" + digits[-4:]
    if kind == "ID_CARD":
        return f"{text[:6]}********{text[-4:]}"
    if kind == "BANK_CARD":
        return f"{text[:4]}****{text[-4:]}"
    if kind == "SECRET":
        return "[REDACTED_SECRET]"
    if kind in {"NAME", "ADDRESS"}:
        head = re.split(r"[:：]", text, maxsplit=1)[0]
        return f"{head}：[REDACTED]"
    return "[REDACTED]"


def redact_text(text):
    """把文本里的联系方式与密钥替换成掩码，用于对外披露前的降级处理。"""
    for kind, pattern in _PATTERNS:
        text = pattern.sub(lambda match, kind=kind: mask(kind, match.group(0)), text)
    return text


def iter_files(paths, synthetic_prefixes):
    for raw in paths:
        path = Path(raw)
        if path.is_file():
            if path.suffix.lower() not in SKIP_SUFFIXES:
                yield path
            continue
        if not path.is_dir():
            raise FileNotFoundError(f"路径不存在：{raw}")
        for entry in sorted(path.rglob("*")):
            if any(part in SKIP_DIRS for part in entry.parts):
                continue
            if not entry.is_file() or entry.suffix.lower() in SKIP_SUFFIXES:
                continue
            if entry.stat().st_size > MAX_BYTES:
                continue
            yield entry


def classify(kind, matched, path_text, synthetic_prefixes):
    severity = _SEVERITY.get(kind, "MEDIUM")
    note = ""
    if kind == "EMAIL" and matched.split("@")[-1].lower() in SYNTHETIC_EMAIL_DOMAINS:
        severity, note = "INFO", "合成样例域名"
    elif kind == "BANK_CARD" and len(matched) == 18 and re.match(r"^\d{17}[\dXx]$", matched):
        severity, note = "HIGH", "疑似身份证号重复命中"
    if any(prefix and (path_text.startswith(prefix) or f"/{prefix.strip('/')}/" in path_text) for prefix in synthetic_prefixes):
        severity, note = "INFO", (note + "；" if note else "") + "声明为合成语料目录"
    return severity, note


def scan(paths, synthetic_prefixes=()):
    findings = []
    for path in iter_files(paths, synthetic_prefixes):
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        path_text = str(path).replace("\\", "/")
        for line_number, line in enumerate(text.splitlines(), start=1):
            for kind, pattern in _PATTERNS:
                for match in pattern.finditer(line):
                    severity, note = classify(kind, match.group(0), path_text, synthetic_prefixes)
                    findings.append(
                        Finding(
                            path=path_text,
                            line=line_number,
                            kind=kind,
                            severity=severity,
                            preview=mask(kind, match.group(0)),
                            note=note,
                        )
                    )
    findings.sort(key=lambda item: (_RANK[item.severity], item.path, item.line))
    return findings


def summarize(findings):
    counts = {name: 0 for name in _RANK}
    for finding in findings:
        counts[finding.severity] = counts.get(finding.severity, 0) + 1
    return {name: value for name, value in counts.items() if value}


def main(argv=None):
    parser = argparse.ArgumentParser(description="隐私扫描与脱敏（本地、无网络）")
    parser.add_argument("paths", nargs="*", default=["."], help="要扫描的文件或目录（默认当前目录）")
    parser.add_argument(
        "--synthetic",
        action="append",
        default=[],
        help="声明为合成语料的路径前缀，命中降级为 INFO（可重复）",
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument(
        "--fail-on",
        choices=("critical", "high", "medium", "none"),
        default="high",
        help="达到该级别即返回退出码 1（默认 high）",
    )
    parser.add_argument("--redact", help="对单个文件做脱敏并输出到 stdout（不写回原文件）")
    args = parser.parse_args(argv)

    try:
        if args.redact:
            text = Path(args.redact).read_text(encoding="utf-8")
            sys.stdout.write(redact_text(text))
            return 0
        findings = scan(args.paths, tuple(args.synthetic))
    except (FileNotFoundError, OSError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 2

    summary = summarize(findings)
    if args.json:
        print(
            json.dumps(
                {
                    "schema_version": "rf-privacy/1",
                    "scanned": list(args.paths),
                    "synthetic": list(args.synthetic),
                    "summary": summary,
                    "findings": [asdict(item) for item in findings],
                    "limits": [
                        "只识别正则可判定的联系方式、证件号与常见密钥写法",
                        "无标签的中文姓名、无标签的地址不识别（误报风险大于收益）",
                        "预览已脱敏，原始值不落盘",
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print("ResumeForge 隐私扫描 | rf-privacy/1")
        print("范围：" + "、".join(args.paths))
        print("摘要：" + ("、".join(f"{k} {v}" for k, v in summary.items()) if summary else "无命中"))
        for finding in findings:
            print(
                f"[{finding.severity}] {finding.kind} {finding.path}:{finding.line} "
                f"{finding.preview}" + (f"（{finding.note}）" if finding.note else "")
            )
        if any(item.severity in {"CRITICAL", "HIGH"} for item in findings):
            print("提示：命中项需人工确认是否为真实个人信息；合成样例请用 --synthetic 标注目录。")

    threshold = {"critical": ("CRITICAL",), "high": ("CRITICAL", "HIGH"), "medium": ("CRITICAL", "HIGH", "MEDIUM")}
    if args.fail_on == "none":
        return 0
    return 1 if any(item.severity in threshold[args.fail_on] for item in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
