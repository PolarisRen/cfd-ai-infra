# -*- coding: utf-8 -*-
"""Focused offline tests for the generic report-pipeline fixes.

All fixtures and outputs live in tempfile.TemporaryDirectory; no solver,
Fluent, network, real data directory, or existing report is touched.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import struct
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS_DIR))

from cfdautopipe import cli, report, report_context as RC, report_exporters as RE  # noqa: E402
from cfdautopipe import report_service as RS  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402
import test_report_context as RCF  # noqa: E402

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _open_docx(data: bytes):
    from docx import Document
    return Document(io.BytesIO(data))


def _png(width: int = 320, height: int = 180) -> bytes:
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            row += bytes(((x * 255) // max(1, width - 1),
                          (y * 255) // max(1, height - 1), 128))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


def _ctx_with_figures(figures):
    ctx = {
        "schema_version": "1.1",
        "case_id": "synthetic-figure-case",
        "sections": {},
        "tables": {},
        "figures": list(figures),
        "meta": {"lang": "zh", "generated_at": "2026-12-21T00:00:00Z"},
        "status": "PASS",
        "analysis_type": "steady_static_stability_trim",
    }
    ctx["context_hash"] = RC.compute_context_hash(ctx)
    return ctx


def _transient_snapshot(td: Path, *, warnings=None):
    snap = RCF._v2_snapshot(td, "cyl2d", 0.0, clean=False)
    snap["analysis_type"] = "transient_time_dependent"
    if warnings is not None:
        snap["warnings"] = list(warnings)
    return snap


class DocxFigureEmbeddingTests(unittest.TestCase):
    def test_default_embedding_is_off_and_does_not_read_files(self):
        ctx = _ctx_with_figures([{"path": "does_not_exist.png",
                                  "caption": "missing but default mode",
                                  "kind": "other"}])
        data = RE.render_docx_bytes(ctx)
        doc = _open_docx(data)
        self.assertEqual(len(doc.inline_shapes), 0)
        self.assertNotIn("图 1", "\n".join(p.text for p in doc.paragraphs))

    def test_embed_validates_sha_resolves_relative_path_and_puts_caption_after_image(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            fig_dir = td / "figs"
            fig_dir.mkdir()
            img = fig_dir / "good.png"
            payload = _png()
            img.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()
            ctx = _ctx_with_figures([{
                "path": "good.png", "caption": "速度云图（合成）", "kind": "other",
                "sha256": digest.upper(), "exists": True,
            }])
            data1 = RE.render_docx_bytes(ctx, embed_figures=True, figure_base_dir=fig_dir)
            data2 = RE.DocxExporter().render_bytes(
                copy.deepcopy(ctx), embed_figures=True, figure_base_dir=str(fig_dir))
            self.assertEqual(data1, data2)
            self.assertEqual(ctx["context_hash"], RC.compute_context_hash(ctx))
            with zipfile.ZipFile(io.BytesIO(data1)) as z:
                self.assertIsNone(z.testzip())
                media = [n for n in z.namelist() if n.startswith("word/media/")]
                self.assertEqual(len(media), 1)
                self.assertEqual(z.read(media[0]), payload)
            doc = _open_docx(data1)
            section = doc.sections[0]
            content_width = int(section.page_width - section.left_margin - section.right_margin)
            self.assertEqual(len(doc.inline_shapes), 1)
            self.assertLessEqual(int(doc.inline_shapes[0].width), content_width)
            paras = doc.paragraphs
            cap_idx = next(i for i, p in enumerate(paras) if p.text.startswith("图 1"))
            self.assertIn("速度云图（合成）", paras[cap_idx].text)
            prev_xml = paras[cap_idx - 1]._p.xml
            self.assertIn("w:drawing", prev_xml)
            self.assertNotIn("w:drawing", paras[cap_idx]._p.xml)

    def test_invalid_missing_remote_and_mismatched_figures_are_skipped_not_embedded(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            good = td / "good.png"
            good_data = _png(80, 60)
            good.write_bytes(good_data)
            good_sha = hashlib.sha256(good_data).hexdigest()
            wrong = td / "wrong.png"
            wrong.write_bytes(_png(60, 40))
            ctx = _ctx_with_figures([
                {"path": "good.png", "caption": "有效图（未声明 SHA）", "kind": "other"},
                {"path": "wrong.png", "caption": "哈希不符图", "kind": "other",
                 "sha256": "0" * 64},
                {"path": "missing.png", "caption": "缺失图", "kind": "other"},
                {"path": "https://example.invalid/a.png", "caption": "远程图",
                 "kind": "other"},
            ])
            ctx["figures"][0]["sha256"] = good_sha
            ctx["context_hash"] = RC.compute_context_hash(ctx)
            out = td / "nested" / "report.docx"
            man = RE.export_report(
                ctx, out, exporter="docx", embed_figures=True, figure_base_dir=td,
                generated_at="2026-12-21T00:00:00Z")
            self.assertTrue(man["ok"], man)
            self.assertEqual(man["status"], "completed_with_warnings", man["warnings"])
            self.assertTrue(man["completed_with_warnings"])
            self.assertEqual(man["output"]["bytes"], out.stat().st_size)
            self.assertEqual(man["output"]["sha256"], hashlib.sha256(out.read_bytes()).hexdigest())
            info = man["figure_embedding"]
            self.assertEqual([e["path"] for e in info["embedded"]], ["good.png"])
            self.assertEqual(info["embedded"][0]["sha256"], good_sha)
            self.assertTrue(info["embedded"][0]["sha256_verified"])
            reasons = {s["path"]: s["reason"] for s in info["skipped"]}
            self.assertEqual(reasons["wrong.png"], "sha256_mismatch")
            self.assertEqual(reasons["missing.png"], "not_found")
            self.assertEqual(reasons["https://example.invalid/a.png"], "remote_path_not_allowed")
            self.assertTrue(any("figure_not_embedded: wrong.png" in w for w in man["warnings"]))
            self.assertTrue(any("figure_not_embedded: missing.png" in w for w in man["warnings"]))
            self.assertEqual(len(_open_docx(out.read_bytes()).inline_shapes), 1)

    def test_skipped_figures_and_missing_declared_sha_are_reported_in_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            good = td / "good.png"
            good.write_bytes(_png(64, 32))
            ctx = _ctx_with_figures([
                {"path": "good.png", "caption": "无 SHA 图", "kind": "other"},
                {"path": "missing.png", "caption": "缺失图", "kind": "other"},
            ])
            out = td / "report.docx"
            man = RE.export_report(ctx, out, exporter="docx", embed_figures=True,
                                   figure_base_dir=td,
                                   generated_at="2026-12-21T00:00:00Z")
            self.assertTrue(man["ok"], man)
            self.assertTrue(man["completed_with_warnings"])
            self.assertEqual(man["status"], "completed_with_warnings")
            self.assertEqual(len(man["figure_embedding"]["embedded"]), 1)
            self.assertEqual(man["figure_embedding"]["skipped"][0]["reason"], "not_found")
            self.assertTrue(any("figure_not_embedded: missing.png" in w for w in man["warnings"]))
            self.assertTrue(any("figure_sha256_not_declared: good.png" in w for w in man["warnings"]))

    def test_embedding_with_non_docx_exporter_fails_explicitly(self):
        ctx = _ctx_with_figures([])
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "report.md"
            man = RE.export_report(ctx, out, exporter="md", embed_figures=True)
            self.assertFalse(man["ok"])
            self.assertEqual(man["errors"][0]["code"], "figure_embedding_unsupported")
            self.assertFalse(out.exists())

    def test_service_and_cli_forward_embedding_options_from_snapshot_artifacts(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            img = td / "velocity.png"
            payload = _png(128, 72)
            img.write_bytes(payload)
            fx = td / "fx"
            fx.mkdir()
            snap = RCF._v2_snapshot(fx, "embedcase", 0.0, clean=True)
            snap["artifacts"].append({
                "role": "velocity", "path": str(img), "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(), "exists": True,
            })
            out = td / "service.docx"
            summary = RS.export_report_files(
                snap, output=str(out), exporter="docx", embed_figures=True,
                generated_at="2026-12-21T00:00:00Z")
            self.assertTrue(summary["ok"], summary)
            self.assertEqual(len(_open_docx(out.read_bytes()).inline_shapes), 1)
            self.assertEqual(len(summary["manifest"]["figure_embedding"]["embedded"]), 1)

            cli_out = td / "cli.docx"
            snap_path = td / "cli_snapshot.json"
            snap_path.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(cli, "_setup_logging", lambda verbose: None), \
                    contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                rc = cli.main(["report-export", str(snap_path),
                               "--format", "docx", "--embed-figures",
                               "--out", str(cli_out), "--no-manifest", "--json"])
            self.assertEqual(rc, 0, (stdout.getvalue(), stderr.getvalue()))
            payload_json = json.loads(stdout.getvalue())
            self.assertTrue(payload_json["ok"])
            self.assertEqual(len(_open_docx(cli_out.read_bytes()).inline_shapes), 1)


class TransientAndLegacyReportTests(unittest.TestCase):
    def test_transient_context_is_labelled_terminal_instantaneous_not_main_result(self):
        with tempfile.TemporaryDirectory() as td:
            snap = _transient_snapshot(Path(td))
            ctx = RC.build_report_context(snap, generated_at="2026-12-21T00:00:00Z")
            self.assertEqual(ctx["analysis_type"], "transient_time_dependent")
            self.assertEqual(ctx["cases"][0]["analysis_type"], "transient_time_dependent")
            md = RE.render_markdown(ctx)
            self.assertIn("瞬态读数提示", md)
            self.assertIn("末步瞬时值", md)
            self.assertIn("CL（末步瞬时）", md)
            self.assertIn("不是周期平均", md)
            self.assertIn("执行完成，不等于残差收敛", md)
            self.assertNotIn("主要结果", md)
            doc = _open_docx(RE.render_docx_bytes(ctx))
            text = "\n".join(p.text for p in doc.paragraphs)
            self.assertIn("瞬态读数提示", text)
            self.assertIn("CL（末步瞬时）", "\n".join(c.text for t in doc.tables for row in t.rows for c in row.cells))

    def test_plan_template_id_does_not_override_explicit_transient_analysis_type(self):
        with tempfile.TemporaryDirectory() as td:
            snap = _transient_snapshot(Path(td))
            plan = {
                "plan_id": "p1", "plan_hash": "h1",
                "template": {"id": "fin_static_stability_trim", "version": "1"},
                "cases": [], "study": {},
            }
            ctx = RC.build_report_context(
                snap, plan=plan, generated_at="2026-12-21T00:00:00Z")
            self.assertEqual(ctx["analysis_type"], "transient_time_dependent")

    def test_hidden_legacy_reference_warning_is_clarified_at_render_time(self):
        with tempfile.TemporaryDirectory() as td:
            snap = _transient_snapshot(
                Path(td), warnings=["⚠️ 参考值为默认值，CL/CD 量纲无效"])
            ctx = RC.build_report_context(snap, generated_at="2026-12-21T00:00:00Z")
            md = RE.render_markdown(ctx)
            self.assertNotIn("量纲无效", md)
            self.assertIn("需确认是否为有意设置", md)
            self.assertIn("CL/CD 仅作暂定", md)
            # The original snapshot mapping is not mutated by the renderer.
            self.assertEqual(snap["warnings"], ["⚠️ 参考值为默认值，CL/CD 量纲无效"])

    def test_legacy_transient_report_labels_instantaneous_and_unmet_residual(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = SimulationConfig.from_dict({
                "name": "cyl", "output_dir": td, "dimension": "2d",
                "fluid": {"time": "transient", "viscosity_model": "laminar",
                          "density": 1.0, "viscosity": 0.01},
                "solve": {"max_iterations": 1200, "transient_time_step": 0.05,
                          "convergence": {"residuals": 1e-5}},
                "results": {"forces": ["wall"],
                            "reference": {"velocity": 1.0, "density": 1.0,
                                          "area": 1.0, "length": 1.0}},
            })
            Path(td, "cyl_workflow.json").write_text(json.dumps({
                "config": {"fluid": {"time": "transient", "viscosity_model": "laminar"},
                           "solve": {"max_iterations": 1200}}}), encoding="utf-8")
            Path(td, "cyl_residuals.json").write_text(json.dumps({
                "continuity": [1.0, 7.8e-4], "x-velocity": [1.0, 1.5e-8],
                "y-velocity": [1.0, 1.5e-8]}), encoding="utf-8")
            Path(td, "cyl_forces.json").write_text(json.dumps({
                "CL": 0.0631, "CD": 1.3651}), encoding="utf-8")
            md = report.build_report(cfg, status="success", no_timestamp=True)
            self.assertIn("末步瞬时力系数（单时刻；不代表周期平均、饱和统计或时间平均）", md)
            self.assertIn("末步瞬时升力系数 CL = 0.0631", md)
            self.assertIn("末步瞬时阻力系数 CD = 1.3651", md)
            self.assertNotIn("**主要结果**", md)
            self.assertNotIn("升力系数 CL = 0.0631**", md)
            self.assertIn("末步残差 7.8e-04 高于判据 1.0e-05（未达收敛判据）", md)
            self.assertNotIn("残差收敛至", md)
            self.assertNotIn("未生成边界层（BL=0）", md)
            self.assertNotIn("未生成湍流边界层", md)
            self.assertIn("需确认是否为有意设置", md)
            self.assertNotIn("量纲无效", md)
            self.assertNotIn("（待填）", md)
            self.assertNotIn("命名责任在网格生成阶段", md)
            self.assertIn("运行状态：成功（仅表示求解流程执行完成", md)
            self.assertIn("配置最多 1200 个时间步", md)

    def test_legacy_steady_all_ones_reference_marks_coefficients_provisional(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = SimulationConfig.from_dict({
                "name": "unitref", "output_dir": td, "dimension": "2d",
                "fluid": {"time": "steady", "viscosity_model": "laminar"},
                "solve": {"convergence": {"residuals": 1e-5}},
                "results": {"forces": ["wall"],
                            "reference": {"velocity": 1.0, "density": 1.0,
                                          "area": 1.0, "length": 1.0}},
            })
            Path(td, "unitref_forces.json").write_text(
                json.dumps({"CL": 0.5, "CD": 1.0}), encoding="utf-8")
            md = report.build_report(cfg, no_timestamp=True)
            self.assertIn("主要结果（参考值待确认，CL/CD 仅作暂定）", md)
            self.assertIn("需确认是否为有意设置", md)
            self.assertNotIn("量纲无效", md)
            self.assertNotIn("未生成边界层", md)

    def test_turbulent_no_inflation_layer_still_gets_relevant_caveat(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = SimulationConfig.from_dict({
                "name": "turb", "output_dir": td,
                "fluid": {"time": "steady", "viscosity_model": "k-omega-sst"},
            })
            md = report.build_report(cfg, no_timestamp=True)
            self.assertIn("未生成湍流边界层", md)
            self.assertIn("近壁分辨", md)


if __name__ == "__main__":
    unittest.main(verbosity=2)
