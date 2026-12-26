# -*- coding: utf-8 -*-
"""Offline tests for selectable zh/en report language across the report chain.

All outputs and synthetic inputs live under tempfile.TemporaryDirectory; no
solver, Fluent, network, or real run directory is touched.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS_DIR))

from cfdautopipe import cli, report, report_context as RC  # noqa: E402
from cfdautopipe import report_exporters as RE  # noqa: E402
from cfdautopipe import report_hook, report_service as RS  # noqa: E402
from cfdautopipe.config import ConfigError, SimulationConfig  # noqa: E402
from cfdautopipe.report_i18n import (  # noqa: E402
    localize_known_message, normalize_language, pick_language,
    resolve_language_pair,
)
from cfdautopipe.service.common import to_config_dict  # noqa: E402
import test_report_context as RCF  # noqa: E402

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAFgwJ/lK3Y7QAAAABJRU5ErkJggg==")


def _base_context(lang="zh", figures=None):
    ctx = {
        "schema_version": "1.1",
        "case_id": "i18n-case",
        "domain": "cfd",
        "analysis_type": "transient_time_dependent",
        "status": "WARN",
        "sections": {},
        "tables": {},
        "figures": list(figures or []),
        "meta": {"lang": lang, "generated_at": "2026-01-02T03:04:05Z"},
        "warnings": [
            "⚠️ 最终残差 7.8e-04 未达判据 1.0e-05，结果不宜用于定量判断",
            "本路径未测量质量流量/质量守恒，未核验；不填守恒值 0",
        ],
        "errors": [
            {"code": "not_converged", "severity": "warning",
             "message": "snapshot not strictly converged; cannot be PASS",
             "source": "snapshot", "case_id": "i18n-case"},
        ],
        "caveats": [
            {"id": "mass_flow_not_measured", "severity": "warning",
             "message": "本路径未测量质量流量/质量守恒，未核验；不填守恒值 0",
             "source": "snapshot", "case_id": "i18n-case"},
        ],
        "checks": [],
    }
    ctx["context_hash"] = RC.compute_context_hash(ctx)
    return ctx


def _legacy_cfg(td, *, report_lang=None, transient=True):
    data = {
        "name": "job", "output_dir": str(td),
        "geometry": {"file": "g.scdoc", "units": "mm"},
        "fluid": {"viscosity_model": "k-omega-sst",
                  "time": "transient" if transient else "steady"},
        "mesh": {"inflation_layers": 0},
        "solve": {"max_iterations": 100, "convergence": {"residuals": 1e-5}},
        "results": {"forces": ["wall"], "reference": {
            "velocity": 1.0, "density": 1.0, "area": 1.0, "length": 1.0}},
    }
    if report_lang is not None:
        data["report"] = {"auto": False, "format": "md", "language": report_lang}
    Path(td, "job_residuals.json").write_text(
        json.dumps({"continuity": [0.1, 0.01, 0.0008], "x-velocity": [1e-9, 2e-9, 1e-9]}),
        encoding="utf-8")
    Path(td, "job_residuals.meta.json").write_text(
        json.dumps({"source": "transcript", "converged": False}), encoding="utf-8")
    return SimulationConfig.from_dict(data)


class LanguageHelpersTests(unittest.TestCase):
    def test_normalize_aliases_and_invalid(self):
        self.assertEqual(normalize_language(None), "zh")
        self.assertEqual(normalize_language("zh-CN"), "zh")
        self.assertEqual(normalize_language("en_US"), "en")
        self.assertEqual(normalize_language(" English "), "en")
        with self.assertRaises(ValueError):
            normalize_language("fr")

    def test_pair_and_precedence(self):
        self.assertIsNone(resolve_language_pair())
        self.assertEqual(resolve_language_pair("EN"), "en")
        self.assertEqual(resolve_language_pair(None, "zh-CN"), "zh")
        with self.assertRaises(ValueError):
            resolve_language_pair("en", "zh")
        self.assertEqual(pick_language("en", "zh", "zh"), "en")
        self.assertEqual(pick_language(None, "en", "zh"), "en")
        self.assertEqual(pick_language(None, None, "en"), "en")
        self.assertEqual(pick_language(None, None, None), "zh")

    def test_known_solver_warning_translates_without_inventing_text(self):
        zh = "⚠️ 最终残差 7.8e-04 未达判据 1.0e-05，结果不宜用于定量判断"
        en = localize_known_message(zh, "en")
        self.assertEqual(en.count("⚠️"), 1)
        self.assertIn("Final residual 7.8e-04", en)
        self.assertIn("1.0e-05", en)
        self.assertNotRegex(en, _CJK_RE)
        self.assertEqual(localize_known_message(zh, "zh"), zh)
        unknown = "用户自定义的中文备注（不得自动翻译）"
        self.assertEqual(localize_known_message(unknown, "en"), unknown)


class ConfigLanguageTests(unittest.TestCase):
    def test_default_and_roundtrip(self):
        default = SimulationConfig.from_dict({"name": "x"})
        self.assertEqual(default.report.language, "zh")
        cfg = SimulationConfig.from_dict({"name": "x", "report": {"language": "en"}})
        self.assertEqual(cfg.report.language, "en")
        plain = to_config_dict(cfg)
        self.assertEqual(plain["report"]["language"], "en")
        again = SimulationConfig.from_dict(plain)
        self.assertEqual(again.report.language, "en")
        d1 = to_config_dict(again)
        d2 = to_config_dict(SimulationConfig.from_dict(d1))
        self.assertEqual(d1, d2)

    def test_alias_and_invalid_rejected(self):
        cfg = SimulationConfig.from_dict({"name": "x", "report": {"language": "zh-CN"}})
        self.assertEqual(cfg.report.language, "zh")
        with self.assertRaises(ConfigError):
            SimulationConfig.from_dict({"name": "x", "report": {"language": "fr"}})


class ContextExporterLanguageTests(unittest.TestCase):
    def test_markdown_zh_default_unchanged_and_english_complete(self):
        ctx_zh = _base_context("zh")
        default_md = RE.render_markdown(ctx_zh)
        self.assertEqual(default_md, RE.render_markdown(ctx_zh, language="zh"))
        self.assertTrue(default_md.startswith("# CFD 研究报告摘要：i18n-case"))
        self.assertIn("## 工况与运行状态", default_md)
        self.assertIn("瞬态读数提示", default_md)

        before = json.dumps(ctx_zh, ensure_ascii=False, sort_keys=True)
        en_md = RE.render_markdown(ctx_zh, language="en")
        self.assertEqual(before, json.dumps(ctx_zh, ensure_ascii=False, sort_keys=True))
        self.assertTrue(en_md.startswith("# CFD Research Report Summary: i18n-case"))
        self.assertIn("- Language: en", en_md)
        for heading in ("## Study objective and plan", "## Cases and run status",
                        "## Forces, moments, and coefficients",
                        "## Stability and derived results",
                        "## Quality, warnings, and key caveats"):
            self.assertIn(heading, en_md)
        self.assertIn("**Transient reading note**", en_md)
        self.assertIn("Final residual 7.8e-04", en_md)
        self.assertIn("Mass flow / mass conservation was not measured", en_md)
        self.assertIsNone(_CJK_RE.search(en_md), en_md)
        # Known numeric values are retained in both renderings.
        for token in ("7.8e-04", "1.0e-05", "WARN"):
            self.assertIn(token, default_md)
            self.assertIn(token, en_md)

    def test_context_language_metadata_selects_english(self):
        ctx = _base_context("en")
        md = RE.render_markdown(ctx)
        self.assertIn("# CFD Research Report Summary:", md)
        self.assertIn("- Language: en", md)
        ctx_zh = _base_context("zh")
        with tempfile.TemporaryDirectory() as td:
            ctx_en = RC.build_report_context(
                [RCF._v2_snapshot(Path(td), "lang-case", 0.0)],
                language="en", generated_at="2026-01-01T00:00:00Z")
        self.assertEqual(ctx_en["meta"]["lang"], "en")
        self.assertIn("CFD Research Report Summary", RE.render_markdown(ctx_en))
        self.assertTrue(RE.render_markdown(ctx_zh).startswith("# CFD 研究报告摘要："))

    def test_docx_english_openable_header_footer_figure_caption(self):
        from docx import Document

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "fig.png"
            p.write_bytes(_TINY_PNG)
            sha = hashlib.sha256(_TINY_PNG).hexdigest()
            ctx = _base_context("zh", figures=[{
                "path": "fig.png", "caption": "Lift history", "kind": "plot",
                "sha256": sha, "exists": True}])
            data = RE.render_docx_bytes(
                ctx, language="en", embed_figures=True, figure_base_dir=td)
            self.assertTrue(data.startswith(b"PK"))
            doc = Document(io.BytesIO(data))
            body = "\n".join(p.text for p in doc.paragraphs)
            header = doc.sections[0].header.paragraphs[0].text
            footer = doc.sections[0].footer.paragraphs[0].text
            page_footer = doc.sections[0].footer.paragraphs[1].text
            self.assertIn("CFD Research Report Summary", body)
            self.assertIn("Figure 1  Lift history", body)
            self.assertIn("CFD Research Report Summary", header)
            self.assertIn("no solver launched", footer)
            self.assertIn("Page ", page_footer)
            self.assertNotIn("研究报告摘要", header)
            self.assertNotIn("第 ", page_footer)
            self.assertIsNone(_CJK_RE.search(body + header + footer))
            # The same context with the default language still renders Chinese.
            zh_data = RE.render_docx_bytes(ctx)
            zh_doc = Document(io.BytesIO(zh_data))
            self.assertIn("CFD 研究报告摘要", "\n".join(p.text for p in zh_doc.paragraphs))

    def test_export_report_manifest_language_and_invalid_selector(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = _base_context("zh")
            out = Path(td) / "en_from_zh_context.md"
            man = RE.export_report(
                ctx, out, language="en", generated_at="2026-01-01T00:00:00Z")
            self.assertTrue(man["ok"], man)
            self.assertEqual(man["language"], "en")
            self.assertIn("# CFD Research Report Summary",
                          out.read_text(encoding="utf-8"))
            bad = RE.export_report(
                ctx, Path(td) / "bad.md", language="fr",
                generated_at="2026-01-01T00:00:00Z")
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["errors"][0]["code"], "invalid_language")
            self.assertFalse((Path(td) / "bad.md").exists())


class LegacyAndServiceLanguageTests(unittest.TestCase):
    def test_legacy_report_honours_config_and_cli_override(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _legacy_cfg(td, report_lang="en")
            en_md = report.build_report(cfg, no_timestamp=True)
            self.assertTrue(en_md.startswith("# CFD Simulation Report"))
            self.assertIn("## 2. Solver settings", en_md)
            self.assertIn("Interpretation boundary", en_md)
            self.assertIn("This system does not perform automatic comparison", en_md)
            self.assertIn("Final residual", en_md)
            self.assertIsNone(_CJK_RE.search(en_md), en_md)

            zh_md = report.build_report(cfg, lang="zh", no_timestamp=True)
            self.assertTrue(zh_md.startswith("# CFD 仿真报告"))
            self.assertIn("求解设置", zh_md)
            self.assertIn("判断边界", zh_md)

            md_path = report.write_report(
                cfg, path=str(Path(td) / "en.md"),
                fmt="md", no_timestamp=True)
            self.assertIn("CFD Simulation Report", Path(md_path).read_text(encoding="utf-8"))
            docx_path = report.write_report(
                cfg, path=str(Path(td) / "en.docx"),
                fmt="docx", no_timestamp=True)
            from docx import Document
            doc = Document(str(docx_path))
            text = "\n".join(p.text for p in doc.paragraphs)
            self.assertIn("CFD Simulation Report", text)
            self.assertNotIn("CFD 仿真报告", text)
            from webui.report_ui import generate_base_report

            web_res = generate_base_report(
                cfg, fmt="md", out_path=str(Path(td) / "web_en.md"))
            self.assertTrue(web_res["ok"], web_res)
            self.assertTrue(web_res["has_notice"], web_res)

    def test_default_legacy_remains_chinese(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _legacy_cfg(td)
            self.assertEqual(cfg.report.language, "zh")
            md = report.build_report(cfg, no_timestamp=True)
            self.assertTrue(md.startswith("# CFD 仿真报告"))
            self.assertIn("结果摘要", md)

    def test_service_language_alias_conflict_and_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            snap = RCF._v2_snapshot(td, "i18n_service", 0.0, clean=False)
            out_en = RS.export_report_files(
                [snap], output_dir=str(td / "en"), language="en",
                generated_at="2026-01-01T00:00:00Z")
            self.assertTrue(out_en["ok"], out_en["errors"])
            self.assertEqual(out_en["language"], "en")
            self.assertEqual(out_en["manifest"]["language"], "en")
            en_md = Path(out_en["output"]).read_text(encoding="utf-8")
            self.assertTrue(en_md.startswith("# CFD Research Report Summary:"))
            self.assertIn("- Language: en", en_md)
            self.assertIsNone(_CJK_RE.search(en_md), en_md)

            out_zh = RS.export_report_files(
                [snap], output_dir=str(td / "zh"), lang="zh",
                generated_at="2026-01-01T00:00:00Z")
            self.assertTrue(out_zh["ok"], out_zh["errors"])
            self.assertEqual(out_zh["language"], "zh")
            self.assertTrue(Path(out_zh["output"]).read_text(
                encoding="utf-8").startswith("# CFD 研究报告摘要："))

            conflict = RS.export_report_files(
                [snap], output_dir=str(td / "conflict"),
                language="en", lang="zh")
            self.assertFalse(conflict["ok"])
            self.assertEqual(conflict["errors"][0]["code"], "invalid_language")
            self.assertFalse((td / "conflict").exists())

    def test_cli_report_and_report_export_language(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            yaml_path = td / "legacy.yaml"
            yaml_path.write_text(
                "name: job\noutput_dir: '" + str(td).replace("'", "''") + "'\n"
                "geometry:\n  file: g.scdoc\n  units: mm\n"
                "fluid:\n  viscosity_model: laminar\n  time: steady\n"
                "report:\n  auto: false\n  format: md\n  language: en\n",
                encoding="utf-8")
            out_en = td / "cli_en.md"
            rc = cli.main(["report", str(yaml_path), "--out", str(out_en)])
            self.assertEqual(rc, cli.EXIT_OK)
            self.assertTrue(out_en.read_text(encoding="utf-8").startswith("# CFD Simulation Report"))
            out_zh = td / "cli_zh.md"
            rc = cli.main(["report", str(yaml_path), "--out", str(out_zh),
                           "--language", "zh"])
            self.assertEqual(rc, cli.EXIT_OK)
            self.assertTrue(out_zh.read_text(encoding="utf-8").startswith("# CFD 仿真报告"))

            snap = RCF._v2_snapshot(td, "i18n_cli", 0.0, clean=False)
            snap_path = td / "i18n_cli_result_snapshot.json"
            snap_path.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main([
                    "report-export", "--snapshot", str(snap_path),
                    "--out-dir", str(td / "cli_export"), "--language", "en",
                    "--no-manifest", "--json", "--format", "md",
                ])
            self.assertEqual(rc, cli.EXIT_OK)
            summary = json.loads(buf.getvalue())
            self.assertTrue(summary["ok"], summary["errors"])
            self.assertEqual(summary["language"], "en")
            self.assertTrue(Path(summary["output"]).read_text(
                encoding="utf-8").startswith("# CFD Research Report Summary:"))
            parser = cli.build_parser()
            parsed = parser.parse_args(["run", "--language", "en", "fake.yaml"])
            self.assertEqual(parsed.language, "en")
            parsed_export = parser.parse_args(
                ["report-export", "--lang", "en", "--no-manifest"])
            self.assertEqual(parsed_export.language, "en")

    def test_cli_run_forwards_language_override(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = _legacy_cfg(td, report_lang="en")
            captured = {}

            def fake_hook(cfg_arg, report_arg, **kwargs):
                captured.update(kwargs)
                return report_arg

            with mock.patch.object(cli, "load_sim", return_value=cfg), \
                    mock.patch("cfdautopipe.service.execute",
                               return_value={"success": True, "files": [], "message": ""}), \
                    mock.patch("cfdautopipe.report_hook.attach_optional_report",
                               side_effect=fake_hook):
                rc = cli.main(["run", "--language", "zh", "fake.yaml",
                               "--approve", "--approved-by", "test"])
            self.assertEqual(rc, cli.EXIT_OK)
            self.assertEqual(captured.get("language"), "zh")

    def test_report_hook_both_engines_honour_language(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            cfg = _legacy_cfg(td, report_lang="en")
            cfg.report.auto = True
            cfg.report.format = "md"
            result = {"success": True, "message": "ok", "files": []}
            returned = report_hook.attach_optional_report(
                cfg, dict(result), engine="legacy")
            self.assertTrue(returned["auto_report"]["ok"], returned["auto_report"])
            md = Path(returned["auto_report"]["files"][0]).read_text(encoding="utf-8")
            self.assertTrue(md.startswith("# CFD Simulation Report"))
            self.assertIsNone(_CJK_RE.search(md), md)

            snap = RCF._v2_snapshot(td, "hook_context", 0.0, clean=False)
            snap_path = td / "hook_context_result_snapshot.json"
            snap_path.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
            ctx_cfg = SimulationConfig.from_dict({
                "name": "hook_context", "output_dir": str(td / "ctx_out"),
                "report": {"auto": True, "format": "md", "language": "en"}})
            returned2 = report_hook.attach_optional_report(
                ctx_cfg,
                {"success": True, "files": [], "snapshot_path": str(snap_path)},
                engine="report-context")
            self.assertTrue(returned2["auto_report"]["ok"], returned2["auto_report"])
            ctx_md = Path(returned2["auto_report"]["files"][0]).read_text(encoding="utf-8")
            self.assertTrue(ctx_md.startswith("# CFD Research Report Summary:"))
            self.assertIsNone(_CJK_RE.search(ctx_md), ctx_md)
            # Explicit hook language overrides cfg.report.language.
            cfg2 = _legacy_cfg(td, report_lang="en")
            cfg2.report.auto = True
            cfg2.report.format = "md"
            returned3 = report_hook.attach_optional_report(
                cfg2, dict(result), engine="legacy", language="zh")
            md3 = Path(returned3["auto_report"]["files"][0]).read_text(encoding="utf-8")
            self.assertTrue(md3.startswith("# CFD 仿真报告"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
