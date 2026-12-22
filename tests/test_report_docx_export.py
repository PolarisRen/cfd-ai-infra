# -*- coding: utf-8 -*-
"""Offline tests for the decoupled built-in DOCX report exporter.

Only synthetic fixtures under ``tempfile.TemporaryDirectory`` are used.  No
solver/Fluent, network, or real data directory is touched.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import ast
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS_DIR))

from cfdautopipe import cli  # noqa: E402
from cfdautopipe import report_context as RC  # noqa: E402
from cfdautopipe import report_exporters as RE  # noqa: E402
from cfdautopipe import report_service as RS  # noqa: E402
import test_report_wiring as RTW  # noqa: E402


def _write_json(path, obj):
    path = Path(path)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _pass_ctx(td):
    plan, snaps, st, cids = RTW._pass_fixture(Path(td))
    ctx = RC.build_report_context(snaps, plan=plan, stability_result=st)
    return ctx, plan, snaps, st


def _open_docx(data: bytes):
    from docx import Document
    return Document(io.BytesIO(data))


class ReportDocxExportTests(unittest.TestCase):
    def test_docx_exporter_protocol_determinism_and_content_parity(self):
        with tempfile.TemporaryDirectory() as td:
            ctx, _, _, _ = _pass_ctx(td)
            before = copy.deepcopy(ctx)
            exp = RE.get_exporter("docx")
            self.assertIsInstance(exp, RE.DocxExporter)
            self.assertEqual(exp.output_format, "docx")
            self.assertEqual(exp.media_type, RE.DOCX_EXPORTER_MEDIA_TYPE)
            self.assertEqual(exp.encoding, "binary")
            desc = exp.describe()
            self.assertEqual(desc["template_id"], RE.DOCX_TEMPLATE_ID)
            data1 = exp.render_bytes(ctx)
            data2 = RE.render_docx_bytes(ctx)
            self.assertEqual(data1, data2)
            self.assertTrue(data1.startswith(b"PK"))
            self.assertEqual(ctx, before)
            self.assertEqual(ctx["context_hash"], RC.compute_context_hash(ctx))

            with zipfile.ZipFile(io.BytesIO(data1)) as z:
                self.assertIsNone(z.testzip())
                names = z.namelist()
                self.assertNotIn("word/vbaProject.bin", names)
                self.assertFalse(any("oleObject" in n.lower() for n in names))
                rels = "".join(z.read(n).decode("utf-8", "ignore") for n in names if n.endswith(".rels"))
                self.assertNotIn('TargetMode="External"', rels)
                self.assertNotIn("http://", rels.replace("http://schemas.", "").replace("http://purl.", ""))

            doc = _open_docx(data1)
            text = "\n".join(p.text for p in doc.paragraphs)
            md = RE.render_markdown(ctx)
            self.assertIn("CFD 研究报告摘要：", text)
            self.assertIn("Overall context status: PASS", text)
            self.assertIn("Overall context status: PASS", md)
            self.assertIn("研究目标与方案", text)
            self.assertIn("来源与哈希", text)
            self.assertIn("内置 DOCX exporter", text)
            self.assertNotIn("内置 Markdown exporter", text)
            notrun_paras = [p for p in doc.paragraphs
                            if "无 trim 结果" in p.text or "无登记图件" in p.text]
            self.assertTrue(notrun_paras)
            for p in notrun_paras:
                self.assertFalse(p.text.strip().startswith("_"), p.text)
                self.assertFalse(p.text.strip().endswith("_"), p.text)
                self.assertTrue(any(r.italic for r in p.runs if r.text), p.text)
            self.assertFalse(any(p.text.strip().startswith("_") and p.text.strip().endswith("_")
                                 for p in doc.paragraphs))
            self.assertIn("不启动求解器、不重算物理量", doc.sections[0].footer.paragraphs[0].text)
            expected_tables = sum(1 for line in md.splitlines()
                                  if line.strip().startswith("|") and "---" in line)
            self.assertEqual(len(doc.tables), expected_tables)
            self.assertGreaterEqual(len(doc.tables), 1)
            table_text = "\n".join(c.text for t in doc.tables for row in t.rows for c in row.cells)
            self.assertIn("case_id", table_text)
            self.assertEqual(doc.core_properties.author, "CFDAutoPipe")
            self.assertEqual(doc.core_properties.title, "CFD 研究报告摘要")
            self.assertAlmostEqual(doc.sections[0].page_width.cm, 29.7, places=3)
            # python-docx must stay optional: no module-level import in the exporter.
            tree = ast.parse((ROOT / "cfdautopipe" / "report_exporters.py").read_text(encoding="utf-8"))
            top_mods = []
            for node in tree.body:
                if isinstance(node, ast.Import):
                    top_mods.extend(a.name for a in node.names)
                elif isinstance(node, ast.ImportFrom):
                    top_mods.append(node.module or "")
            self.assertNotIn("docx", [m.split(".")[0] for m in top_mods])

    def test_export_report_docx_manifest_and_failure_semantics(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            ctx, _, _, _ = _pass_ctx(td)
            out = td / "report.docx"
            man_path = td / "report.manifest.json"
            man = RE.export_report(ctx, out, manifest_path=man_path, exporter="docx",
                                   generated_at="2026-12-20T12:00:00Z")
            self.assertTrue(man["ok"], man)
            self.assertIn(man["status"], ("completed", "completed_with_warnings"))
            self.assertEqual(man["exporter_name"], RE.DOCX_EXPORTER_NAME)
            self.assertEqual(man["template_id"], RE.DOCX_TEMPLATE_ID)
            self.assertEqual(man["output"]["format"], "docx")
            self.assertEqual(man["output"]["media_type"], RE.DOCX_EXPORTER_MEDIA_TYPE)
            self.assertEqual(man["output"]["encoding"], "binary")
            data = out.read_bytes()
            self.assertEqual(man["output"]["bytes"], len(data))
            self.assertEqual(man["output_sha256"], hashlib.sha256(data).hexdigest())
            self.assertTrue(man_path.is_file())
            disk_man = json.loads(man_path.read_text(encoding="utf-8"))
            self.assertEqual(disk_man["output_sha256"], man["output_sha256"])
            doc = _open_docx(data)
            self.assertTrue(any("CFD 研究报告摘要" in p.text for p in doc.paragraphs))

            # Invalid exporter is structured, writes nothing, and leaves no output.
            bad_out = td / "bad.docx"
            bad = RE.export_report(ctx, bad_out, exporter="no-such-exporter")
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["status"], "failed")
            self.assertFalse(bad_out.exists())
            self.assertIn("exporter_not_available", [e["code"] for e in bad["errors"]])

            # A broken binary exporter fails through the same manifest path.
            class BrokenBinary:
                name = "broken_binary"
                version = "0"
                output_format = "docx"
                media_type = RE.DOCX_EXPORTER_MEDIA_TYPE

                def render_bytes(self, context):
                    raise RuntimeError("mock binary render failure")

            bad2 = RE.export_report(ctx, td / "bad2.docx", exporter=BrokenBinary())
            self.assertFalse(bad2["ok"])
            self.assertEqual(bad2["errors"][0]["code"], "render_error")
            self.assertFalse((td / "bad2.docx").exists())

    def test_service_default_docx_extension_and_cli_format(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            ctx, plan, snaps, st = _pass_ctx(td)
            run_dir = td / "run"
            run_dir.mkdir()
            for i, snap in enumerate(snaps):
                _write_json(run_dir / f"snap_{i}_result_snapshot.json", snap)
            plan_path = _write_json(td / "plan.json", plan)
            st_path = _write_json(td / "stability.json", st)
            before_hashes = {p: hashlib.sha256(p.read_bytes()).hexdigest()
                             for p in list(run_dir.iterdir()) + [plan_path, st_path]}

            out_dir = td / "out_docx"
            summary = RS.export_report_files(
                str(run_dir), plan=str(plan_path), stability_result=str(st_path),
                output_dir=str(out_dir), exporter="docx",
                generated_at="2026-12-20T12:00:00Z")
            self.assertTrue(summary["ok"], summary)
            out = Path(summary["output"])
            self.assertEqual(out.parent, out_dir)
            self.assertEqual(out.suffix, ".docx")
            self.assertTrue(out.is_file())
            self.assertEqual(Path(summary["manifest_path"]), out.with_name(out.stem + ".manifest.json"))
            self.assertTrue(Path(summary["manifest_path"]).is_file())
            self.assertFalse(any(p.suffix == ".md" for p in out_dir.iterdir()))
            doc = _open_docx(out.read_bytes())
            self.assertGreaterEqual(len(doc.tables), 1)
            for p, digest in before_hashes.items():
                self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), digest)

            # Default remains Markdown (backward compatible).
            md_dir = td / "out_md"
            md_summary = RS.export_report_files(
                str(run_dir), plan=str(plan_path), stability_result=str(st_path),
                output_dir=str(md_dir), generated_at="2026-12-20T12:00:00Z")
            self.assertTrue(md_summary["ok"], md_summary)
            self.assertEqual(Path(md_summary["output"]).suffix, ".md")
            self.assertEqual(Path(md_summary["output"]).read_text(encoding="utf-8")[:2], "# ")

            # CLI --format docx: same outer service path, explicit output.
            cli_out = td / "cli_report.docx"
            cli_man = td / "cli_report.manifest.json"
            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(cli, "_setup_logging", lambda verbose: None), \
                    contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                rc = cli.main(["report-export", str(run_dir), "--plan", str(plan_path),
                               "--stability", str(st_path), "--format", "docx",
                               "--out", str(cli_out), "--manifest", str(cli_man), "--json"])
            self.assertEqual(rc, 0, (stdout.getvalue(), stderr.getvalue()))
            payload = json.loads(stdout.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(Path(payload["output"]), cli_out)
            self.assertTrue(cli_out.is_file() and cli_man.is_file())
            self.assertEqual(cli_out.read_bytes()[:2], b"PK")
            _open_docx(cli_out.read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
