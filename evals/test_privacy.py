"""隐私边界与 Git 泄漏回归测试；仅标准库。

测试用假数据由片段拼接而成，源码里不出现可被正则命中的完整号码/邮箱/密钥，
这样本文件自己也能通过仓库 PII 扫描（否则测试夹具会污染自查结果）。
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
SCAN = SCRIPTS / "privacy_scan.py"

sys.path.insert(0, str(SCRIPTS))

import privacy_scan  # noqa: E402

PHONE = "138" + "1234" + "5678"
PHONE_2 = "138" + "0013" + "8001"
EMAIL = "a.b" + "@" + "realcorp" + ".cn"
SYNTH_EMAIL = "wanglin" + "@" + "example" + ".com"
ID_CARD = "110101" + "19900307" + "1234"
SECRET = "sk-" + "abcdef0123456789" + "abcdef"


class DetectionTests(unittest.TestCase):
    def scan_text(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.md"
            path.write_text(text, encoding="utf-8")
            findings = privacy_scan.scan([str(path)], ())
        return findings

    def test_detects_phone_email_id_and_secret(self):
        findings = self.scan_text(
            f"张三 {PHONE} {EMAIL} 身份证 {ID_CARD}\napi_key = {SECRET}\n"
        )
        kinds = {item.kind for item in findings}
        self.assertTrue({"PHONE", "EMAIL", "ID_CARD", "SECRET"} <= kinds, kinds)
        self.assertTrue(all(item.severity in {"HIGH", "CRITICAL"} for item in findings))

    def test_preview_is_masked(self):
        findings = self.scan_text(f"联系 {PHONE} 或 {EMAIL}")
        previews = " ".join(item.preview for item in findings)
        self.assertNotIn(PHONE, previews)
        self.assertNotIn(EMAIL, previews)

    def test_example_domain_is_info(self):
        findings = self.scan_text(SYNTH_EMAIL)
        self.assertEqual(findings[0].severity, "INFO")

    def test_synthetic_prefix_downgrades(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "case_studies" / "before.md"
            path.parent.mkdir(parents=True)
            path.write_text(f"王琳 {PHONE_2} {SYNTH_EMAIL}", encoding="utf-8")
            findings = privacy_scan.scan([str(path)], (str(path.parent),))
        self.assertTrue(findings)
        self.assertTrue(all(item.severity == "INFO" for item in findings))

    def test_redact_removes_raw_values(self):
        text = f"姓名：{'张' + '三'}\n电话 {PHONE}\n邮箱 {EMAIL}\napi_key = {SECRET}"
        redacted = privacy_scan.redact_text(text)
        self.assertNotIn(PHONE, redacted)
        self.assertNotIn(EMAIL, redacted)
        self.assertNotIn(SECRET, redacted)
        self.assertIn("[REDACTED", redacted)


class CliTests(unittest.TestCase):
    def run_scan(self, args):
        return subprocess.run(
            [sys.executable, str(SCAN), *args],
            capture_output=True,
            text=True,
            check=False,
            cwd=str(ROOT),
        )

    def test_fail_on_high_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "leak.md"
            path.write_text(f"电话 {PHONE}", encoding="utf-8")
            self.assertEqual(self.run_scan([str(path), "--fail-on", "high"]).returncode, 1)
            self.assertEqual(self.run_scan([str(path), "--fail-on", "none"]).returncode, 0)

    def test_json_output_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ok.md"
            path.write_text("没有个人信息", encoding="utf-8")
            result = self.run_scan([str(path), "--json"])
            payload = json.loads(result.stdout)
            self.assertEqual(payload["schema_version"], "rf-privacy/1")
            self.assertEqual(payload["findings"], [])

    def test_redact_mode_prints_masked_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "resume.md"
            path.write_text(f"电话 {PHONE}", encoding="utf-8")
            result = self.run_scan(["--redact", str(path)])
            self.assertNotIn(PHONE, result.stdout)
            self.assertEqual(path.read_text(encoding="utf-8").strip(), f"电话 {PHONE}")


class RepositoryHygieneTests(unittest.TestCase):
    def test_repo_has_no_high_pii_outside_declared_synthetic_corpus(self):
        findings = privacy_scan.scan([str(ROOT)], (str(ROOT / "evals" / "case_studies"),))
        offenders = [
            f"{item.path}:{item.line} {item.kind} {item.severity}"
            for item in findings
            if item.severity in {"CRITICAL", "HIGH"}
        ]
        self.assertEqual(offenders, [], "仓库内出现疑似真实个人信息：\n" + "\n".join(offenders))

    def test_case_studies_use_synthetic_contacts(self):
        emails = []
        for path in (ROOT / "evals" / "case_studies").rglob("*.md"):
            emails.extend(re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", path.read_text(encoding="utf-8")))
        self.assertTrue(emails, "案例里应当有联系方式，否则覆盖不到脱敏样例")
        for email in emails:
            self.assertTrue(email.endswith("@example.com"), f"非合成邮箱：{email}")

    def test_gitignore_covers_runtime_and_personal_data(self):
        lines = {
            line.strip()
            for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        for required in (
            "outputs/", "data/", ".env", "*.key", "*.db", "logs/", "runs/", "*.jsonl", "facts.json", "claims.json",
        ):
            self.assertIn(required, lines, f".gitignore 缺少 {required}")

    def test_no_personal_data_is_git_tracked(self):
        try:
            listed = subprocess.run(
                ["git", "ls-files"], cwd=str(ROOT), capture_output=True, text=True, check=True
            ).stdout.splitlines()
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git 不可用，跳过跟踪文件检查")
        forbidden_prefixes = ("outputs/", "data/", "logs/", "runs/")
        suspicious = [
            name
            for name in listed
            if name.startswith(forbidden_prefixes)
            or name.endswith((".env", ".key", ".db", ".jsonl"))
        ]
        self.assertEqual(suspicious, [], f"敏感路径被 Git 跟踪：{suspicious}")


if __name__ == "__main__":
    unittest.main()
