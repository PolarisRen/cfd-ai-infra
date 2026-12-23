# -*- coding: utf-8 -*-
"""Offline tests for scripts/check_report_terms.py.

Only temporary directories and the standard library are used; no solver,
network, or public-repository writes. Run:
    python tests/test_report_terms.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check_report_terms.py"
sys.path.insert(0, str(ROOT / "scripts"))

import check_report_terms as guard  # noqa: E402


class ReportTermsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="report_terms_")
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # -- helpers ---------------------------------------------------------

    def _root(self, name: str) -> Path:
        root = self.tmp / name
        root.mkdir(parents=True, exist_ok=True)
        return root

    @staticmethod
    def _write(root: Path, rel: str, text: str) -> Path:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    @staticmethod
    def _scan(root: Path, paths: list[str] | None = None) -> guard.ScanResult:
        return guard.scan(root, paths or [], set(guard.DEFAULT_EXTENSIONS), [])

    def _run_cli(self, args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=str(cwd or ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )

    # -- required catches ------------------------------------------------

    def test_catches_required_chinese_terms_and_local_path(self) -> None:
        root = self._root("required")
        self._write(
            root,
            "docs/report.md",
            "# 运行结果\n"
            "流程已收口，服务有兜底。\n"
            "界面显示：有告警，请新同事先看限制。\n"
            "原始文件在 E:\\aiagent\\CFDAutoPipe\\out\\report.md 。\n",
        )
        result = self._scan(root)
        self.assertFalse(result.errors)
        self.assertEqual(len(result.files), 1)
        self.assertEqual(result.files[0], "docs/report.md")

        terms = {f.term for f in result.findings}
        rules = {f.rule for f in result.findings}
        for word in ("收口", "兜底", "告警", "新同事"):
            self.assertIn(word, terms)
        self.assertIn("local_path.windows", rules)

        shoukou = next(f for f in result.findings if f.rule == "jargon.zh.shoukou")
        self.assertEqual((shoukou.path, shoukou.line, shoukou.column), ("docs/report.md", 2, 4))
        self.assertIn("完成", shoukou.suggestion)
        self.assertEqual(shoukou.category, "jargon")

        path_finding = next(f for f in result.findings if f.rule == "local_path.windows")
        self.assertIn("<local path>", path_finding.term)
        self.assertNotIn("aiagent", path_finding.term)
        self.assertEqual(path_finding.line, 4)

    def test_allows_normal_warning_newcomer_and_technical_terms(self) -> None:
        root = self._root("allowed")
        self._write(
            root,
            "docs/normal.md",
            "# 结果\n"
            "流程完成，存在警告，请先看限制。\n"
            "新人 5 分钟上手。\n"
            "Warning: residual not converged. Safety alert: pressure too high.\n"
            "相位对齐、闭环控制、门控循环单元和左对齐都是正常技术用语。\n"
            "验收口径、目标量与统计口径要写清楚。\n",
        )
        result = self._scan(root)
        self.assertFalse(result.errors)
        self.assertEqual(result.findings, [], [f"{f.rule}: {f.term}" for f in result.findings])

    # -- jargon, validation, whitelist ----------------------------------

    def test_detects_internal_terms_and_validation_overclaims(self) -> None:
        root = self._root("overclaim")
        self._write(
            root,
            "reports/bad.md",
            "本次草稿已达到验证级。\n"
            "诊断结果就是已验证。\n"
            "模拟结果可作为验证通过。\n"
            "The diagnostic simulation is validation-level.\n"
            "The draft is verified.\n"
            "内部 QA 和 ADR 共识已记录，plan executed，legacy pipeline，记录库总数 42。\n",
        )
        result = self._scan(root)
        rules = {f.rule for f in result.findings}
        for rule in (
            "validation.zh.level",
            "validation.zh.claimed",
            "validation.en.level",
            "validation.en.claimed",
            "jargon.en.internal_qa",
            "jargon.en.adr",
            "jargon.en.plan_executed",
            "jargon.en.legacy",
            "jargon.zh.jilu_ku",
        ):
            self.assertIn(rule, rules, sorted(rules))

    def test_qualified_validation_statements_are_allowed(self) -> None:
        root = self._root("qualified")
        self._write(
            root,
            "reports/good.md",
            "本报告仅为诊断级，尚未达到验证级，不能作为设计依据。\n"
            "工程可行性筛选（非验证级）不是学术验证。\n"
            "草稿不能写成验证级，模拟也不是验证级。\n"
            "一次模拟不代表验证通过。\n"
            "“一键验证级仿真”是应避免的说法。\n"
            "The simulation is not validation-level; it is diagnostic only. "
            "A draft is not verified by the test.\n",
        )
        result = self._scan(root)
        validation = [f for f in result.findings if f.category == "validation"]
        self.assertEqual(validation, [], [f"{f.rule}: {f.term}" for f in validation])

    def test_whitelists_code_json_fields_and_test_fixtures(self) -> None:
        root = self._root("whitelist")
        self._write(
            root,
            "docs/code.md",
            "# 技术片段\n"
            "```python\n"
            "# 收口 兜底 告警 新同事 legacy\n"
            "warning_count = 2\n"
            "```\n"
            "`warning` 和 `Alert` 是不同级别的提示。\n"
            "配置字段 `legacy_mode` 保留原名；见[文档](https://example.com/legacy/收口)。\n",
        )
        self._write(
            root,
            "reports/clean.json",
            '{\n'
            '  "severity": "warning",\n'
            '  "level": "alert",\n'
            '  "status": "legacy",\n'
            '  "warning_count": 2,\n'
            '  "alert": true,\n'
            '  "message": "流程完成，存在警告。",\n'
            '  "limits": "Using preliminary-check results as verified conclusions."\n'
            '}\n',
        )
        self._write(root, "tests/fixture_report.md", "收口 兜底 告警 新同事\n")
        result = self._scan(root)
        self.assertEqual(result.findings, [], [f"{f.path}:{f.line} {f.rule}: {f.term}" for f in result.findings])
        self.assertNotIn("tests/fixture_report.md", result.files)

        # JSON string values are still scanned (keys and technical enum values are not).
        self._write(root, "reports/dirty.json", '{"message": "流程已收口"}\n')
        result2 = self._scan(root)
        dirty = [f for f in result2.findings if f.path == "reports/dirty.json"]
        self.assertEqual([f.rule for f in dirty], ["jargon.zh.shoukou"])

    # -- secrets, paths, context ----------------------------------------

    def test_detects_secrets_including_code_blocks_and_redacts_them(self) -> None:
        root = self._root("secret")
        fake_openai = "sk-" + "AbCdEfGhIjKlMnOpQrStUvWxYz012345"
        fake_password = "AbCd1234EfGh5678IjKl"
        self._write(
            root,
            "docs/leak.md",
            "令牌如下：\n"
            "```text\n"
            f"{fake_openai}\n"
            f"api_key = \"{fake_password}\"\n"
            "```\n",
        )
        self._write(
            root,
            "docs/placeholders.md",
            "占位示例：`api_key = \"your_api_key_here\"` 和 `password: \"<password>\"`。\n",
        )
        result = self._scan(root)
        rules = {f.rule for f in result.findings}
        self.assertIn("secret.openai", rules)
        self.assertIn("secret.assignment", rules)
        for finding in result.findings:
            self.assertEqual(finding.category, "secret")
            self.assertEqual(finding.term, "<redacted secret>")
            self.assertNotIn(fake_openai, finding.message)
            self.assertNotIn(fake_password, finding.message)
        self.assertNotIn("docs/placeholders.md", {f.path for f in result.findings})

        proc = self._run_cli(["--root", str(root), "--json"])
        self.assertEqual(proc.returncode, 1, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertNotIn(fake_openai, proc.stdout)
        self.assertNotIn(fake_password, proc.stdout)
        self.assertGreaterEqual(payload["finding_count"], 2)

    def test_local_paths_and_placeholders(self) -> None:
        root = self._root("paths")
        self._write(
            root,
            "docs/install.md",
            "安装示例：C:\\Users\\<user>\\CFDAutoPipe 与 /home/user/project；"
            "占位符 C:\\Users\\yourname\\app 也可接受。\n",
        )
        ok = self._scan(root)
        self.assertEqual(ok.findings, [], [f"{f.rule}: {f.term}" for f in ok.findings])

        self._write(
            root,
            "docs/local.md",
            "报告放在 E:\\aiagent\\CFDAutoPipe\\data\\out.json\n"
            "日志来自 /Users/alice/cfd/run.log\n"
            "打开 file:///D:/work/report.html\n",
        )
        bad = self._scan(root)
        rules = {f.rule for f in bad.findings}
        self.assertTrue({"local_path.windows", "local_path.unix_home", "local_path.file_url"} <= rules, rules)
        local_terms = " ".join(f.term for f in bad.findings if f.category == "local-path")
        self.assertNotIn("alice", local_terms)
        self.assertNotIn("aiagent", local_terms)

    def test_other_jargon_and_technical_context_allowances(self) -> None:
        root = self._root("more")
        self._write(
            root,
            "docs/more.md",
            "相位对齐、闭环控制和门控循环单元是正常技术用语。\n"
            "这次需要对齐一下，形成闭环，链路已跑通，等待拍板，已落盘，需要赋能和抓手，提升颗粒度。\n"
            "legacy 工作流已移除；内部 QA 结论；ADR 共识；plan executed。\n",
        )
        result = self._scan(root)
        rules = {f.rule for f in result.findings}
        for rule in (
            "jargon.zh.duiqi", "jargon.zh.bihuan", "jargon.zh.lianlu",
            "jargon.zh.paotong", "jargon.zh.paiban", "jargon.zh.luopan",
            "jargon.zh.funeng", "jargon.zh.zhuashou", "jargon.zh.kelidu",
            "jargon.en.legacy", "jargon.en.internal_qa", "jargon.en.adr",
            "jargon.en.plan_executed",
        ):
            self.assertIn(rule, rules, sorted(rules))
        # The allowed technical uses on line 1 must not be reported.
        line1 = [f for f in result.findings if f.line == 1]
        self.assertEqual(line1, [], [f"{f.rule}: {f.term}" for f in line1])

    # -- CLI contract ----------------------------------------------------

    def test_cli_root_json_exit_codes_and_json_reports(self) -> None:
        clean = self._root("clean")
        self._write(clean, "README.md", "流程完成，存在警告，请先看限制。\n")
        proc = self._run_cli(["--root", "clean", "--json"], cwd=self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["files_scanned"], 1)
        self.assertEqual(payload["finding_count"], 0)
        self.assertEqual(payload["findings"], [])
        self.assertEqual(payload["errors"], [])

        dirty = self._root("dirty")
        self._write(dirty, "docs/a.md", "第一行\n流程已收口。\n")
        proc = self._run_cli(["--root", "dirty", "--json"], cwd=self.tmp)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["finding_count"], 1)
        finding = payload["findings"][0]
        self.assertEqual(finding["path"], "docs/a.md")
        self.assertEqual(finding["line"], 2)
        self.assertGreater(finding["column"], 0)
        self.assertEqual(finding["rule"], "jargon.zh.shoukou")
        self.assertEqual(finding["category"], "jargon")
        self.assertEqual(finding["severity"], "error")
        self.assertIn("suggestion", finding)
        self.assertIn("message", finding)

        proc = self._run_cli(["--root", "missing-root", "--json"], cwd=self.tmp)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertTrue(payload["errors"])

    def test_cli_text_output_and_positional_paths(self) -> None:
        root = self._root("positional")
        self._write(root, "README.md", "流程完成，存在警告。\n")
        self._write(root, "docs/a.md", "流程已收口。\n")
        self._write(root, "notes.txt", "新同事请先读限制。\n")
        proc = self._run_cli(["--root", str(root), "docs/a.md"])
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("docs/a.md:1:", proc.stdout)
        self.assertIn("jargon.zh.shoukou", proc.stdout)
        self.assertNotIn("notes.txt", proc.stdout)
        self.assertIn("1 finding(s)", proc.stdout)

        proc = self._run_cli(["--root", str(root), "README.md"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("No findings", proc.stdout)

        proc = self._run_cli(["--root", str(root), "docs"])
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("docs/a.md", proc.stdout)
        self.assertNotIn("README.md", proc.stdout)

    def test_scans_dot_github_docs_but_skips_git_metadata(self) -> None:
        root = self._root("github")
        self._write(root, ".github/pull_request_template.md", "流程已收口。\n")
        self._write(root, ".git/notes.md", "收口 兜底\n")
        result = self._scan(root)
        self.assertEqual([f.path for f in result.findings], [".github/pull_request_template.md"])
        self.assertEqual([f.rule for f in result.findings], ["jargon.zh.shoukou"])

    def test_list_rules_and_extensions(self) -> None:
        proc = self._run_cli(["--list-rules", "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        rules = {row["id"] for row in payload["rules"]}
        self.assertIn("jargon.zh.gaojing", rules)
        self.assertIn("secret.openai", rules)
        self.assertIn("validation.zh.level", rules)

        root = self._root("yaml")
        self._write(root, "docs/config.yml", "title: 流程已收口\n")
        self.assertEqual(self._scan(root).files, [])
        proc = self._run_cli(["--root", str(root), "--extensions", ".yml", "--json"])
        self.assertEqual(proc.returncode, 1, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["findings"][0]["path"], "docs/config.yml")


if __name__ == "__main__":
    unittest.main(verbosity=2)
