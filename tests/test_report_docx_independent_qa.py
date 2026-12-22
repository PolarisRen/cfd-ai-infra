# -*- coding: utf-8 -*-
"""Independent QA tests for the built-in DOCX report exporter (coverage gaps).

Complements ``tests/test_report_docx_export.py`` without modifying it or any
production code.  All fixtures/output live in ``tempfile.TemporaryDirectory``;
no solver/Fluent/network is started and no real data directory is read/written.

Run: python tests/test_report_docx_independent_qa.py
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS_DIR))

from cfdautopipe import cli, report_context as RC, report_exporters as RE, report_service as RS  # noqa: E402
import test_report_wiring as RTW  # noqa: E402  (synthetic fixture builders only)

GEN_AT = "2026-12-20T12:00:00Z"


def _write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(cli, "_setup_logging", lambda verbose: None), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


def _open_docx(data: bytes):
    from docx import Document
    return Document(io.BytesIO(data))


class IndependentDocxQATests(unittest.TestCase):
    def _pass_inputs(self, td):
        """Create synthetic PASS plan/snapshot/stability files under td."""
        td = Path(td)
        plan, snaps, st, cids = RTW._pass_fixture(td)
        run_dir = td / "run"
        run_dir.mkdir()
        snap_files = []
        for i, snap in enumerate(snaps):
            snap_files.append(_write_json(run_dir / f"snap_{i}_result_snapshot.json", snap))
        plan_path = _write_json(td / "plan.json", plan)
        st_path = _write_json(td / "stability.json", st)
        return plan, snaps, st, cids, run_dir, snap_files, plan_path, st_path

    def test_import_and_markdown_work_without_python_docx(self):
        """Missing optional python-docx must not break import or Markdown; DOCX fails cleanly."""
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            _, _, _, _, _, snap_files, plan_path, st_path = self._pass_inputs(td)
            out_root = td / "no_docx_out"
            snap_list = [str(p) for p in snap_files]
            script = "\n".join([
                "import json, sys",
                f"sys.path.insert(0, {str(ROOT)!r})",
                "class BlockDocx:",
                "    def find_spec(self, fullname, path=None, target=None):",
                "        if fullname == 'docx' or fullname.startswith('docx.'):",
                "            raise ModuleNotFoundError(fullname + ' blocked by QA import hook')",
                "        return None",
                "sys.meta_path.insert(0, BlockDocx())",
                f"from pathlib import Path",
                "from cfdautopipe import report_context as RC, report_exporters as RE, report_service as RS",
                "assert not any(n == 'docx' or n.startswith('docx.') for n in sys.modules)",
                "for heavy in ('ansys', 'ansys.fluent.core', 'fluent', 'pyfluent',",
                "              'cfdautopipe.solve', 'cfdautopipe.stability',",
                "              'cfdautopipe.report_hook', 'cfdautopipe.report'):",
                "    assert sys.modules.get(heavy) is None, heavy",
                f"snaps = {snap_list!r}",
                f"plan = {str(plan_path)!r}",
                f"st = {str(st_path)!r}",
                f"out_root = Path({str(out_root)!r})",
                f"gen_at = {GEN_AT!r}",
                "snap = snaps[0]",
                "ctx = RC.build_report_context(snaps, plan=plan, stability_result=st, generated_at=gen_at)",
                "assert ctx['status'] == 'PASS', (ctx['status'], ctx.get('errors'))",
                "md = RE.render_markdown(ctx)",
                "assert '内置 Markdown exporter' in md and '内置 DOCX exporter' not in md",
                "assert isinstance(RE.get_exporter('docx'), RE.DocxExporter)",
                "assert RE.get_exporter('docx').output_format == 'docx'",
                "try:",
                "    RE.render_docx_bytes(ctx)",
                "except RuntimeError as exc:",
                "    assert 'python-docx is required' in str(exc) and 'blocked by QA import hook' in str(exc), str(exc)",
                "else:",
                "    raise AssertionError('render_docx_bytes must fail without python-docx')",
                "out_root.mkdir(parents=True, exist_ok=True)",
                "direct_out = out_root / 'direct.docx'",
                "direct_man = out_root / 'direct.manifest.json'",
                "man = RE.export_report(ctx, direct_out, manifest_path=direct_man, exporter='docx', generated_at=gen_at)",
                "assert man['ok'] is False and man['status'] == 'failed' and man['output'] is None",
                "assert [e['code'] for e in man['errors']] == ['render_error'], man['errors']",
                "assert 'python-docx is required' in man['errors'][0]['message']",
                "assert not direct_out.exists() and direct_man.is_file()",
                "assert json.loads(direct_man.read_text(encoding='utf-8')) == man",
                "md_out = out_root / 'direct.md'",
                "man_md = RE.export_report(ctx, md_out, exporter='md', generated_at=gen_at)",
                "assert man_md['ok'] is True and md_out.read_text(encoding='utf-8') == md",
                "assert man_md['output']['format'] == 'md' and man_md['output']['encoding'] == 'utf-8'",
                "s_md = RS.export_report_files(snaps, plan=plan, stability_result=st,",
                "                             output_dir=str(out_root / 'svc_md'), generated_at=gen_at)",
                "assert s_md['ok'] is True and s_md['context_status'] == 'PASS'",
                "assert Path(s_md['output']).suffix == '.md' and Path(s_md['output']).is_file()",
                "s_docx = RS.export_report_files(snaps, plan=plan, stability_result=st,",
                "                               output_dir=str(out_root / 'svc_docx'),",
                "                               exporter='docx', generated_at=gen_at)",
                "assert s_docx['ok'] is False and s_docx['status'] == 'failed' and s_docx['output'] is None",
                "assert [e['code'] for e in s_docx['errors']] == ['render_error'], s_docx['errors']",
                "assert 'python-docx is required' in s_docx['errors'][0]['message']",
                "svc_names = sorted(p.name for p in (out_root / 'svc_docx').iterdir())",
                "assert len(svc_names) == 1 and svc_names[0].endswith('.manifest.json'), svc_names",
                "failed_disk = json.loads((out_root / 'svc_docx' / svc_names[0]).read_text(encoding='utf-8'))",
                "assert failed_disk['ok'] is False and failed_disk['output'] is None",
                "assert failed_disk['manifest_written'] is True",
                "assert not any(p.suffix == '.docx' for p in out_root.rglob('*'))",
                "assert not any(n == 'docx' or n.startswith('docx.') for n in sys.modules)",
                "print('NO_DOCX_OK')",
            ])
            env = dict(os.environ, PYTHONIOENCODING="utf-8")
            proc = subprocess.run([sys.executable, "-c", script], cwd=str(ROOT), env=env,
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
            self.assertIn("NO_DOCX_OK", proc.stdout)
            self.assertTrue((out_root / "direct.manifest.json").is_file())
            self.assertFalse((out_root / "direct.docx").exists())
            self.assertTrue((out_root / "direct.md").is_file())
            self.assertTrue((out_root / "svc_md").is_dir())
            svc_docx_names = [p.name for p in (out_root / "svc_docx").iterdir()]
            self.assertEqual(len(svc_docx_names), 1)
            self.assertTrue(svc_docx_names[0].endswith(".manifest.json"))
            self.assertFalse(list(out_root.rglob("*.docx")))

    def test_binary_exporter_type_checks_bytearray_and_service_failure_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            _, snaps, _, _, _, snap_files, plan_path, st_path = self._pass_inputs(td)
            snap_paths = [str(p) for p in snap_files]
            ctx = RC.build_report_context(snap_paths, plan=str(plan_path), stability_result=str(st_path),
                                          generated_at=GEN_AT)
            self.assertEqual(ctx["status"], "PASS", ctx.get("errors"))
            ctx_before = copy.deepcopy(ctx)
            snap_before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in snap_files}

            class ReturnsStr:
                name = "qa_str"; version = "1"; output_format = "docx"
                media_type = RE.DOCX_EXPORTER_MEDIA_TYPE
                encoding = "binary"

                def render_bytes(self, context):
                    return "not-bytes"

            class ReturnsNone:
                name = "qa_none"; version = "1"; output_format = "docx"
                media_type = RE.DOCX_EXPORTER_MEDIA_TYPE

                def render_bytes(self, context):
                    return None

            class ReturnsByteArray:
                name = "qa_bytes"; version = "1"; output_format = "docx"
                media_type = RE.DOCX_EXPORTER_MEDIA_TYPE
                encoding = "binary"

                def render_bytes(self, context):
                    return bytearray(b"PK\x03\x04qa-bytearray")

            for label, exp_obj in (("str", ReturnsStr()), ("none", ReturnsNone())):
                out = td / f"bad_type_{label}.docx"
                man = RE.export_report(ctx, out, exporter=exp_obj, generated_at=GEN_AT)
                self.assertFalse(man["ok"])
                self.assertEqual(man["status"], "failed")
                self.assertIsNone(man["output"])
                self.assertEqual([e["code"] for e in man["errors"]], ["render_error"])
                self.assertIn("non-bytes", man["errors"][0]["message"])
                self.assertFalse(out.exists())
                self.assertEqual(list(td.glob(f".bad_type_{label}.docx.*")), [])
                self.assertEqual(ctx, ctx_before)

            keep = td / "existing_report.docx"
            keep.write_bytes(b"KEEP-OLD-BYTES")
            man_keep = RE.export_report(ctx, keep, exporter=ReturnsStr(), generated_at=GEN_AT)
            self.assertFalse(man_keep["ok"])
            self.assertEqual(keep.read_bytes(), b"KEEP-OLD-BYTES")

            ba_payload = b"PK\x03\x04qa-bytearray"
            ba_out = td / "bytearray_out.docx"
            ba_man = RE.export_report(ctx, ba_out, exporter=ReturnsByteArray(), generated_at=GEN_AT)
            self.assertTrue(ba_man["ok"], ba_man)
            self.assertEqual(ba_out.read_bytes(), ba_payload)
            self.assertEqual(ba_man["output"]["format"], "docx")
            self.assertEqual(ba_man["output"]["encoding"], "binary")
            self.assertEqual(ba_man["output"]["media_type"], RE.DOCX_EXPORTER_MEDIA_TYPE)
            self.assertEqual(ba_man["output"]["bytes"], len(ba_payload))
            self.assertEqual(ba_man["output"]["sha256"], hashlib.sha256(ba_payload).hexdigest())
            self.assertEqual(ba_man["output_bytes"], len(ba_payload))
            self.assertEqual(ba_man["output_sha256"], ba_man["output"]["sha256"])

            # Service layer: binary/unknown failures clean the report placeholder;
            # the failed manifest is retained as the audit record.
            svc_fail = td / "svc_fail"
            svc_fail.mkdir()
            explicit_out = svc_fail / "explicit.docx"
            explicit_man = svc_fail / "explicit.manifest.json"
            s = RS.export_report_files(str(snap_files[0]), plan=str(plan_path),
                                       stability_result=str(st_path),
                                       output=str(explicit_out), manifest=str(explicit_man),
                                       exporter=ReturnsStr(), generated_at=GEN_AT)
            self.assertFalse(s["ok"])
            self.assertEqual(s["status"], "failed")
            self.assertIsNone(s["output"])
            self.assertEqual(s["manifest_path"], str(explicit_man))
            self.assertFalse(explicit_out.exists())
            self.assertTrue(explicit_man.is_file() and explicit_man.stat().st_size > 0)
            self.assertEqual(sorted(p.name for p in svc_fail.iterdir()), ["explicit.manifest.json"])
            disk = json.loads(explicit_man.read_text(encoding="utf-8"))
            self.assertFalse(disk["ok"])
            self.assertIsNone(disk["output"])
            self.assertTrue(disk["manifest_written"])
            self.assertEqual([e["code"] for e in disk["errors"]], ["render_error"])

            unknown_dir = svc_fail / "unknown"
            s2 = RS.export_report_files(str(snap_files[0]), plan=str(plan_path),
                                        stability_result=str(st_path), output_dir=str(unknown_dir),
                                        exporter="qa-no-such-exporter", generated_at=GEN_AT)
            self.assertFalse(s2["ok"])
            self.assertIsNone(s2["output"])
            self.assertIn("exporter_not_available", [e["code"] for e in s2["errors"]])
            files2 = sorted(p.name for p in unknown_dir.iterdir())
            self.assertEqual(len(files2), 1)
            self.assertTrue(files2[0].endswith(".manifest.json"))
            self.assertFalse(any(n.endswith(".docx") or n.endswith(".md") for n in files2))
            self.assertEqual(list(td.rglob(".*")), [])

            # Existing DOCX output is never overwritten by a failing export.
            s3 = RS.export_report_files(str(snap_files[0]), plan=str(plan_path),
                                        stability_result=str(st_path), output=str(keep),
                                        exporter=ReturnsStr(), generated_at=GEN_AT)
            self.assertFalse(s3["ok"])
            self.assertEqual(keep.read_bytes(), b"KEEP-OLD-BYTES")
            self.assertIn("output_exists", [e["code"] for e in s3["errors"]])

            self.assertEqual(ctx, ctx_before)
            for p, digest in snap_before.items():
                self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), digest)

    def test_docx_determinism_across_processes_and_cli_default_paths(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            _, snaps, _, _, run_dir, snap_files, plan_path, st_path = self._pass_inputs(td)
            snap_paths = [str(p) for p in snap_files]
            ctx = RC.build_report_context(snap_paths, plan=str(plan_path), stability_result=str(st_path),
                                          generated_at=GEN_AT)
            self.assertEqual(ctx["status"], "PASS", ctx.get("errors"))
            ctx_before = copy.deepcopy(ctx)
            data1 = RE.render_docx_bytes(ctx)
            data2 = RE.render_docx_bytes(copy.deepcopy(ctx))
            self.assertEqual(data1, data2)
            self.assertTrue(data1.startswith(b"PK"))
            self.assertEqual(ctx, ctx_before)

            digest = hashlib.sha256(data1).hexdigest()
            script = "\n".join([
                "import hashlib, sys",
                f"sys.path.insert(0, {str(ROOT)!r})",
                "from cfdautopipe import report_context as RC, report_exporters as RE",
                f"ctx = RC.build_report_context({snap_paths!r}, plan={str(plan_path)!r},",
                f"                               stability_result={str(st_path)!r}, generated_at={GEN_AT!r})",
                "data = RE.render_docx_bytes(ctx)",
                "print(hashlib.sha256(data).hexdigest(), len(data))",
            ])
            for seed in ("1", "987654321"):
                env = dict(os.environ, PYTHONHASHSEED=seed, PYTHONIOENCODING="utf-8")
                proc = subprocess.run([sys.executable, "-c", script], cwd=str(ROOT), env=env,
                                      capture_output=True, text=True, timeout=120)
                self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
                sub_digest, sub_len = proc.stdout.strip().split()
                self.assertEqual(sub_digest, digest)
                self.assertEqual(int(sub_len), len(data1))

            # CLI --format docx with default output naming (.docx + sibling manifest).
            docx_dir = td / "cli_docx_default"
            rc, stdout, stderr = _run_cli([
                "report-export", str(run_dir), "--plan", str(plan_path),
                "--stability", str(st_path), "--format", "docx",
                "--out-dir", str(docx_dir), "--json"])
            self.assertEqual(rc, 0, (stdout, stderr))
            payload = json.loads(stdout)
            self.assertTrue(payload["ok"])
            out = Path(payload["output"])
            man_path = Path(payload["manifest_path"])
            self.assertEqual(out.suffix, ".docx")
            self.assertEqual(out.parent, docx_dir)
            self.assertTrue(out.is_file())
            self.assertEqual(man_path, out.with_name(out.stem + ".manifest.json"))
            self.assertEqual(sorted(p.name for p in docx_dir.iterdir()),
                             sorted([out.name, man_path.name]))
            doc = _open_docx(out.read_bytes())
            self.assertTrue(any("CFD 研究报告摘要" in p.text for p in doc.paragraphs))
            self.assertGreaterEqual(len(doc.tables), 1)
            self.assertIn("不启动求解器、不重算物理量", doc.sections[0].footer.paragraphs[0].text)
            disk_man = json.loads(man_path.read_text(encoding="utf-8"))
            self.assertEqual(disk_man, payload["manifest"])
            self.assertEqual(disk_man["output"]["format"], "docx")
            self.assertEqual(disk_man["output"]["encoding"], "binary")
            self.assertEqual(disk_man["output"]["media_type"], RE.DOCX_EXPORTER_MEDIA_TYPE)
            self.assertEqual(disk_man["output"]["bytes"], len(out.read_bytes()))
            self.assertEqual(disk_man["output"]["sha256"], hashlib.sha256(out.read_bytes()).hexdigest())

            # CLI default remains Markdown (.md).
            md_dir = td / "cli_md_default"
            rc2, stdout2, stderr2 = _run_cli([
                "report-export", str(run_dir), "--plan", str(plan_path),
                "--stability", str(st_path), "--out-dir", str(md_dir), "--json"])
            self.assertEqual(rc2, 0, (stdout2, stderr2))
            payload2 = json.loads(stdout2)
            self.assertTrue(payload2["ok"])
            md_out = Path(payload2["output"])
            self.assertEqual(md_out.suffix, ".md")
            self.assertTrue(md_out.read_text(encoding="utf-8").startswith("# CFD 研究报告摘要："))
            self.assertEqual(payload2["manifest"]["output"]["format"], "md")

            # CLI --format docx --no-manifest: DOCX written, no manifest file.
            single = td / "single_cli.docx"
            rc3, stdout3, stderr3 = _run_cli([
                "report-export", str(run_dir), "--plan", str(plan_path),
                "--stability", str(st_path), "--format", "docx",
                "--out", str(single), "--no-manifest", "--json"])
            self.assertEqual(rc3, 0, (stdout3, stderr3))
            payload3 = json.loads(stdout3)
            self.assertTrue(payload3["ok"])
            self.assertEqual(Path(payload3["output"]), single)
            self.assertIsNone(payload3["manifest_path"])
            self.assertTrue(single.is_file())
            self.assertFalse(single.with_name(single.stem + ".manifest.json").exists())
            self.assertEqual(payload3["output_sha256"], hashlib.sha256(single.read_bytes()).hexdigest())
            self.assertFalse(payload3["manifest"]["manifest_written"])

            # Same-second DOCX collisions get distinct _2 names for report + manifest.
            from cfdautopipe.report_service import _stamp_utc as real_stamp
            collision_dir = td / "collision"
            fixed_stamp = "20261220T120000Z"
            with mock.patch.object(RS, "_stamp_utc", return_value=fixed_stamp):
                s1 = RS.export_report_files(str(snap_files[0]), plan=str(plan_path),
                                            stability_result=str(st_path),
                                            output_dir=str(collision_dir), exporter="docx",
                                            generated_at=GEN_AT)
                s2 = RS.export_report_files(str(snap_files[0]), plan=str(plan_path),
                                            stability_result=str(st_path),
                                            output_dir=str(collision_dir), exporter="docx",
                                            generated_at=GEN_AT)
            self.assertTrue(s1["ok"] and s2["ok"])
            p1, p2 = Path(s1["output"]), Path(s2["output"])
            self.assertTrue(p1.name.endswith(f"_report_{fixed_stamp}.docx"), p1.name)
            self.assertEqual(p2.name, f"{p1.stem}_2{p1.suffix}")
            self.assertEqual(Path(s1["manifest_path"]).name, p1.stem + ".manifest.json")
            self.assertEqual(Path(s2["manifest_path"]).name, p2.stem + ".manifest.json")
            self.assertEqual(len(list(collision_dir.iterdir())), 4)
            self.assertTrue(all(p.is_file() and p.stat().st_size > 0 for p in collision_dir.iterdir()))
            # Same inputs + same generated_at stay byte-identical even at _2 name.
            self.assertEqual(hashlib.sha256(p1.read_bytes()).hexdigest(),
                             hashlib.sha256(p2.read_bytes()).hexdigest())
            _open_docx(p1.read_bytes())
            _open_docx(p2.read_bytes())
            self.assertIs(real_stamp, RS._stamp_utc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
