"""Node / HTTP / headless-Edge QA for default field slices and focus confirmation.

Scope: isolated synthetic fixtures for the default 2D/3D field slices and the
user-confirmed focus UI on the public read-only workbench variant.  All writes
during tests go to a temporary data root / job focus ledger; no repository data
file is created or modified.  No solver is launched and no external network is
used.  Browser checks require Node + Edge + a local React runtime
(``CFDAUTOPIPE_TEST_REACT_DIR``) and are skipped explicitly when absent.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe import job_progress as JP  # noqa: E402
from cfdautopipe import workbench_api as W  # noqa: E402

CLIENT = ROOT / "integrations" / "dsh" / "cfd-workbench-public" / "client.js"
CLIENT_PUBLIC = CLIENT
REAL_FOCUS = Path(tempfile.gettempdir()) / "cfdautopipe_field_focus_ui_no_real_focus.json"
NODE = shutil.which("node")
_FALLBACK_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


def _extract_js_function(src: str, name: str) -> str:
    start = src.index("function %s(" % name)
    m = re.search(r"\)\s*\{", src[start:])
    assert m, name
    brace = start + m.end() - 1
    depth = 0
    quote = None
    esc = False
    for i in range(brace, len(src)):
        ch = src[i]
        if quote:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote:
                quote = None
            continue
        if ch in "'\"`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
    raise AssertionError("unbalanced function: " + name)


def _run_node_program(program: str, *, timeout: int = 30) -> str:
    assert NODE, "node executable required"
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "qa_field_focus.mjs"
        path.write_text(program, encoding="utf-8")
        proc = subprocess.run([NODE, str(path)], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=env, timeout=timeout)
    assert proc.returncode == 0, "node failed: %s\n%s\n%s" % (
        proc.returncode, (proc.stdout or "")[-1200:], (proc.stderr or "")[-2500:])
    return proc.stdout


@contextmanager
def _clean_workbench_env():
    keys = (
        "CFDAUTOPIPE_JOB_FOCUS_FILE", "CFDAUTOPIPE_JOB_FOCUS_PATH",
        "CFDAUTOPIPE_DATA_ROOT", "CFDAUTOPIPE_STORAGE_ROOT",
        "CFDAUTOPIPE_JOB_STORE_DIR", "CFDAUTOPIPE_ANS_RUNS_DIR",
        "CFDAUTOPIPE_WORKBENCH_ALLOWED_ORIGINS",
        "CFDAUTOPIPE_JOB_STALE_AFTER_S",
    )
    with mock.patch.dict(os.environ, {}, clear=False):
        for k in keys:
            os.environ.pop(k, None)
        yield


def _file_state(path: Path):
    if not path.exists():
        return None
    st = path.stat()
    return (hashlib.sha256(path.read_bytes()).hexdigest(), st.st_mtime_ns, st.st_size)


def _http_json(port: int, method: str, path: str, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    hdrs = dict(headers or {})
    raw = None
    if body is not None:
        raw = json.dumps(body)
        hdrs.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=raw, headers=hdrs)
    resp = conn.getresponse()
    data = resp.read()
    out_headers = dict(resp.getheaders())
    conn.close()
    try:
        obj = json.loads(data.decode("utf-8"))
    except Exception:
        obj = None
    return resp.status, out_headers, obj, data


# ---------------------------------------------------------------------------
# 1. Static safety + contract for both clients
# ---------------------------------------------------------------------------
def test_static_field_slices_and_focus_editor_contract():
    assert NODE
    for label, path in (("public", CLIENT_PUBLIC),):
        src = path.read_text(encoding="utf-8")
        proc = subprocess.run([NODE, "--check", str(path)], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=30)
        assert proc.returncode == 0, (label, proc.stderr[-1200:])
        assert "function FieldSlicesPanel(" in src, label
        assert "function fieldSliceSafePngUrl(" in src, label
        assert "function FocusConfirmPanel(" in src, label
        assert "function FocusArea(" in src, label
        assert src.count("fetch(") == 1 and src.count("method: 'POST'") == 1, label
        assert "postJson('/api/preflight'" in src and "postJson('/api/job_focus'" in src, label
        assert "getJson('/api/job_focus/options')" in src, label
        assert "h(FieldSlicesPanel, { fieldSlices, jobId: job.job_id || jobId, T, solver: jobSolverOf(job) })" in src, label
        assert "h(FocusArea, { focus: detailFocus, jobId: job.job_id || jobId, T, onFocusChanged })" in src, label
        # Read-only display of slices only uses the controlled derived URL.
        fs_src = _extract_js_function(src, "FieldSlicesPanel")
        for bad in ("innerHTML", "dangerouslySetInnerHTML", "iframe", "window.open",
                    "fetch(", "http://", "https://", "data:image"):
            assert bad not in fs_src, (label, bad)
        assert "src: API + v.pngUrl" in fs_src
        assert "referrerPolicy: 'no-referrer'" in fs_src
        assert "onError:" in fs_src and "fieldSlicesPngFailed" in fs_src
        safe_src = _extract_js_function(src, "fieldSliceSafePngUrl")
        assert r"^\/api\/jobs\/([A-Za-z0-9][A-Za-z0-9_.-]{0,79})\/field_slices\/([A-Za-z0-9][A-Za-z0-9_.-]{0,159}\.png)$" in safe_src
        assert "m[1] !== jobId" in safe_src and "m[2].indexOf('..')" in safe_src
        # Confirmation panel never preselects options and only POSTs on explicit click.
        conf_src = _extract_js_function(src, "FocusConfirmPanel")
        assert "React.useState([])" in conf_src
        assert "postJson('/api/job_focus', payload)" in conf_src
        assert "disabled: saving || !selected.length" in conf_src
        assert "role: 'region'" in conf_src and "aria-labelledby" in conf_src
        assert "e.key === 'Escape'" in conf_src
        for bad in ("innerHTML", "dangerouslySetInnerHTML", "iframe", "window.open", "autoFocus"):
            assert bad not in conf_src, (label, bad)
        for key in ("fieldSlicesTitle:", "fieldSlicesTitle\":",
                    "focusChoose:", "focusChoose\":", "focusSaved:", "focusSaved\":"):
            if key in src:
                break
        else:
            raise AssertionError((label, "missing slice/focus copy"))
        # Bilingual entries: each new key exists in both ZH and EN dictionaries.
        for key in ("fieldSlicesTitle", "fieldSlicesNote", "fieldSlicesVarVelocity",
                    "fieldSlicesVarPressure", "focusChoose", "focusSaved"):
            count = src.count(key + ":") + src.count('"' + key + '":')
            assert count == 2, (label, key, count)


# ---------------------------------------------------------------------------
# 2. Node pure/render tests for FieldSlicesPanel on synthetic fixtures
# ---------------------------------------------------------------------------
def _field_slice_node_out(client_path: Path, *, public: bool) -> dict:
    src = client_path.read_text(encoding="utf-8")
    sup = re.search(r"const SUPERSCRIPT = \{.*?\};", src, re.S).group(0)
    names = ["toNum", "fmtSci", "fieldSliceSafePngUrl", "fieldSliceVarLabel",
             "fieldSlicePlaneLabel", "fieldSlicesModel", "fieldSlicesSummaryText",
             "fieldSlicesEmptyReason", "FieldSlicesPanel"]
    fns = "\n".join(_extract_js_function(src, n) for n in names)
    if public:
        pub_start = src.index("function publicScrubText(")
        pub_end = src.index("function publicText(", pub_start)
        fns = "const PUBLIC_HIDDEN = '[hidden]';\n" + src[pub_start:pub_end] + "\n" + fns
    T = {
        "fieldSlicesTitle": "默认速度 / 压力场", "fieldSlicesNotSampledShort": "未采样",
        "fieldSlicesDisabledShort": "已关闭", "fieldSlicesUnavailableShort": "不可用",
        "fieldSlicesPartialShort": "部分可用", "fieldSlicesPlanesUnit": "个面",
        "fieldSlicesVarsUnit": "个变量", "fieldSlicesVarsSep": "：",
        "fieldSlicesVarVelocity": "速度幅值", "fieldSlicesVarPressure": "压力",
        "fieldSlicesPlane": "切片面", "fieldSlicesPlaneXY": "XY 面",
        "fieldSlicesPlaneYZ": "YZ 面", "fieldSlicesPlaneZX": "ZX 面",
        "fieldSlicesNormal": "法向", "fieldSlicesShow": "展开查看", "fieldSlicesHide": "收起",
        "fieldSlicesNotSampled": "该运行未采样默认速度/压力场；不显示占位图。",
        "fieldSlicesStarNotWired": "该 STAR-CCM+ 运行没有默认终态场切片记录（旧任务需显式回填；新运行在终态后只读导出，不是求解期实时）；不显示占位图。",
        "fieldSlicesDisabled": "默认场切片已在配置中关闭。",
        "fieldSlicesUnavailable": "默认场切片采样不可用",
        "fieldSlicesMin": "最小", "fieldSlicesMax": "最大", "fieldSlicesMean": "均值",
        "fieldSlicesVarUnavailable": "该变量在此切片不可用",
        "fieldSlicesPngFailed": "切片图加载失败；请确认本地工作台 API 在线后重试。",
        "fieldSlicesPngRejected": "该变量图片未通过受控后端 URL 校验，已拒绝加载。",
        "fieldSlicesNoPng": "后端未提供该变量的 PNG 图。",
        "fieldSlicesNote": "仅展示真实终态采样 PNG，不补点、不伪造。",
    }

    def var(name, url, available=True, png=True):
        return {
            "available": available, "unit": ("m/s" if name == "velocity-magnitude" else "Pa"),
            "min": 0.0, "max": 10.0, "mean": 5.0,
            "png": ({"url": url} if png else None),
            "png_reason": ("" if png else "no png"),
        }

    def sl(sid, axis, plane, pos, base):
        return {
            "id": sid, "axis": axis, "plane": plane, "position": pos, "unit": "m",
            "status": "ok",
            "variables": {
                "velocity-magnitude": var("velocity-magnitude", f"/api/jobs/{base}/field_slices/{sid}_velocity-magnitude.png"),
                "pressure": var("pressure", f"/api/jobs/{base}/field_slices/{sid}_pressure.png"),
            },
        }

    fixtures = {
        "two": {"status": "sampled", "available": True, "dimension": "2d",
                "slices": [sl("xy_plane", "z", "xy", 0, "j2d")]},
        "three": {"status": "sampled", "available": True, "dimension": "3d",
                  "slices": [sl("x_mid", "x", "yz", 0.5, "j3d"),
                             sl("y_mid", "y", "zx", -1.0, "j3d"),
                             sl("z_mid", "z", "xy", 0.25, "j3d")]},
        "not": {"status": "not_sampled", "available": False, "slices": [],
                "reason": "no_field_slices_event"},
        "disabled": {"status": "disabled", "available": False, "slices": [],
                     "reason": "results.field_slices.enabled is false"},
        "unavailable": {"status": "unavailable", "available": False, "slices": [],
                        "reason": "no field samples", "errors": [{"stage": "sample", "error": "C:\\secret\\x"}]},
        "star_contract": {"status": "not_sampled", "available": False, "supported": False,
                          "driver": "starccm_generic", "slices": [],
                          "reason": "unsupported_starccm_field_slices"},
        "near_zero": {"status": "sampled", "available": True, "dimension": "2d",
                      "slices": [sl("xy_plane", "z", "xy", 2.7755575615628914e-17, "jnz")]},
        "star_sampled": {"status": "sampled", "available": True, "dimension": "3d",
                         "driver": "starccm", "supported": True,
                         "source": "starccm_final_export_backfill",
                         "source_stage": "final_result", "realtime": False,
                         "live_step": False,
                         "slices": [sl("x_mid", "x", "yz", 0.5, "jstar"),
                                    sl("y_mid", "y", "zx", -1.0, "jstar"),
                                    sl("z_mid", "z", "xy", 0.25, "jstar")]},
        "badslice": {"status": "sampled", "available": True, "dimension": "2d",
                     "slices": [{"id": "xy_plane", "axis": "z", "plane": "xy", "position": 0,
                                 "status": "unavailable", "reason": "slice not sampled",
                                 "variables": {
                                     "pressure": var("pressure", "/api/jobs/jbad/field_slices/xy_plane_pressure.png"),
                                 }}]},
        "badurl": {"status": "sampled", "available": True, "dimension": "2d",
                   "slices": [{"id": "a", "axis": "z", "plane": "xy", "position": 0,
                               "status": "ok", "variables": {
                                   "pressure": var("pressure", "https://evil.example/a.png"),
                                   "velocity-magnitude": var("velocity-magnitude", "/api/jobs/other/field_slices/x.png")}}]},
        "partial": {"status": "partial", "available": True, "dimension": "2d",
                    "slices": [{"id": "xy_plane", "axis": "z", "plane": "xy", "position": 0,
                                "status": "partial",
                                "variables": {
                                    "velocity-magnitude": var("velocity-magnitude", "/api/jobs/jpart/field_slices/xy_plane_velocity-magnitude.png"),
                                    "pressure": var("pressure", "", available=False, png=False),
                                }}]},
    }
    program = "\n".join([
        "const API = 'http://127.0.0.1:8765';",
        sup,
        "const h = (type, props, ...children) => ({ type, props: props || {}, children });",
        "const React = { useState: (v) => [typeof v === 'function' ? v() : v, () => {}] };",
        "const T = " + json.dumps(T, ensure_ascii=False) + ";",
        "const fixtures = " + json.dumps(fixtures, ensure_ascii=False) + ";",
        fns,
        r"""
        const walk = (n, out = []) => { if (n == null) return out; if (Array.isArray(n)) { n.forEach(x => walk(x, out)); return out; } if (typeof n === 'object') { out.push(n); walk(n.children, out); } return out; };
        const txt = (n) => { if (n == null || n === true || n === false) return ''; if (typeof n === 'string' || typeof n === 'number') return String(n); if (Array.isArray(n)) return n.map(txt).join(' '); if (typeof n === 'object') return txt(n.children); return ''; };
        const cls = (n) => String((n && n.props && n.props.className) || '');
        const jobFor = { two: 'j2d', three: 'j3d', near_zero: 'jnz', badurl: 'j2d', partial: 'jpart', badslice: 'jbad', star_sampled: 'jstar' };
        const out = { model: {}, render: {} };
        for (const [k, f] of Object.entries(fixtures)) {
          const jid = jobFor[k] || 'j1';
          const m = fieldSlicesModel(f, jid);
          const solver = (k === 'not' || k === 'star_sampled') ? 'starccm' : 'fluent';
          out.model[k] = { state: m.state, status: m.status, dimension: m.dimension,
            n: m.slices.length, axes: m.slices.map(s => s.axis), planes: m.slices.map(s => s.plane),
            varIds: m.varIds, pngs: m.slices.flatMap(s => s.vars.map(v => v.pngUrl)),
            rawPngs: m.slices.flatMap(s => s.vars.map(v => v.rawPngUrl)),
            summary: fieldSlicesSummaryText(m, T), reason: fieldSlicesEmptyReason(m, T, solver),
            errors: m.errors };
          const node = FieldSlicesPanel({ fieldSlices: f, jobId: jid, T, solver });
          const nodes = walk(node);
          out.render[k] = { type: node.type, cls: cls(node), text: txt(node),
            summaryText: txt(nodes.filter(n => n.props && n.props['data-slices-summary'] === 'true')),
            summaryStatic: txt(nodes.filter(n => cls(n) === 'cfdwb-slices-summary-static')),
            imgs: nodes.filter(n => n.type === 'img').map(n => ({ src: n.props.src, alt: n.props.alt || '', loading: n.props.loading || '', referrerPolicy: n.props.referrerPolicy || '' })),
            figures: nodes.filter(n => n.type === 'figure').map(n => ({ variable: n.props['data-variable'], available: n.props['data-slice-available'], text: txt(n) })),
            sliceCards: nodes.filter(n => cls(n) === 'cfdwb-slice-card').map(n => ({ axis: n.props['data-slice-axis'], plane: n.props['data-slice-plane'], text: txt(n) })),
            fallbacks: nodes.filter(n => cls(n) === 'cfdwb-slice-fallback').map(txt),
            states: nodes.filter(n => n.props && n.props['data-slices-state']).map(n => n.props['data-slices-state']) };
        }
        const missing = fieldSlicesModel(undefined, 'j_missing');
        const missingNode = FieldSlicesPanel({ fieldSlices: undefined, jobId: 'j_missing', T, solver: 'fluent' });
        out.missing = { state: missing.state, summary: fieldSlicesSummaryText(missing, T),
          reason: fieldSlicesEmptyReason(missing, T, 'fluent'), text: txt(missingNode),
          imgs: walk(missingNode).filter(n => n.type === 'img').length };
        const starMissing = FieldSlicesPanel({ fieldSlices: undefined, jobId: 'j_star', T, solver: 'starccm' });
        out.starMissingText = txt(starMissing);
        const starContract = fieldSlicesModel(fixtures.star_contract, 'jstar');
        out.starContract = { state: starContract.state, supported: starContract.supported, driver: starContract.driver,
          reason: fieldSlicesEmptyReason(starContract, T, 'fluent'),
          rendered: txt(FieldSlicesPanel({ fieldSlices: fixtures.star_contract, jobId: 'jstar', T, solver: 'fluent' })) };
        out.safe = {
          ok: fieldSliceSafePngUrl('j2d', '/api/jobs/j2d/field_slices/xy_plane_pressure.png'),
          external: fieldSliceSafePngUrl('j2d', 'https://evil.example/a.png'),
          traversal: fieldSliceSafePngUrl('j2d', '/api/jobs/j2d/field_slices/../a.png'),
          otherJob: fieldSliceSafePngUrl('j2d', '/api/jobs/other/field_slices/a.png'),
          nonPng: fieldSliceSafePngUrl('j2d', '/api/jobs/j2d/field_slices/a.txt'),
        };
        process.stdout.write(JSON.stringify(out));
        """,
    ])
    return json.loads(_run_node_program(program))


def test_node_field_slices_models_and_rendering_public_client():
    for label, path, is_public in (("public", CLIENT_PUBLIC, True),):
        out = _field_slice_node_out(path, public=is_public)
        m2 = out["model"]["two"]
        assert m2["state"] == "ok" and m2["dimension"] == "2d", (label, m2)
        assert m2["n"] == 1 and m2["axes"] == ["z"] and m2["planes"] == ["xy"], (label, m2)
        assert m2["varIds"] == ["velocity-magnitude", "pressure"], (label, m2)
        assert "2D · 1 个面 · 2 个变量：速度幅值 / 压力" in m2["summary"], (label, m2["summary"])
        assert len(m2["pngs"]) == 2 and all(
            isinstance(u, str) and u.startswith("/api/jobs/j2d/field_slices/") for u in m2["pngs"]), (label, m2)
        r2 = out["render"]["two"]
        assert r2["type"] == "details" and r2["states"] == ["ok"], (label, r2)
        assert "2D · 1 个面 · 2 个变量" in r2["summaryText"], (label, r2["summaryText"])
        assert len(r2["sliceCards"]) == 1 and len(r2["figures"]) == 2 and len(r2["imgs"]) == 2, (label, r2)
        assert [f["variable"] for f in r2["figures"]] == ["velocity-magnitude", "pressure"], (label, r2)
        assert all(i["src"].startswith("http://127.0.0.1:8765/api/jobs/j2d/field_slices/") for i in r2["imgs"]), (label, r2)
        assert all(i["referrerPolicy"] == "no-referrer" for i in r2["imgs"]), (label, r2)
        assert "最小" in r2["figures"][0]["text"] and "最大" in r2["figures"][0]["text"], (label, r2)

        m3 = out["model"]["three"]
        assert m3["state"] == "ok" and m3["dimension"] == "3d", (label, m3)
        assert m3["n"] == 3 and m3["axes"] == ["x", "y", "z"], (label, m3)
        assert m3["planes"] == ["yz", "zx", "xy"], (label, m3)
        assert m3["varIds"] == ["velocity-magnitude", "pressure"], (label, m3)
        assert "3D · 3 个面 · 2 个变量" in m3["summary"], (label, m3["summary"])
        assert len(m3["pngs"]) == 6 and all(
            isinstance(u, str) and u.startswith("/api/jobs/j3d/field_slices/") for u in m3["pngs"]), (label, m3)
        r3 = out["render"]["three"]
        assert len(r3["sliceCards"]) == 3 and len(r3["figures"]) == 6 and len(r3["imgs"]) == 6, (label, r3)
        assert [c["axis"] for c in r3["sliceCards"]] == ["x", "y", "z"], (label, r3)
        assert [c["plane"] for c in r3["sliceCards"]] == ["yz", "zx", "xy"], (label, r3)
        assert all(i["src"].startswith("http://127.0.0.1:8765/api/jobs/j3d/field_slices/") for i in r3["imgs"]), (label, r3)

        rz = out["render"]["near_zero"]
        assert len(rz["sliceCards"]) == 1, (label, rz)
        assert "法向 Z=0 m" in rz["sliceCards"][0]["text"], (label, rz["sliceCards"])
        assert "e-" not in rz["sliceCards"][0]["text"] and "Z=0.0000" not in rz["sliceCards"][0]["text"], (label, rz["sliceCards"])
        ms = out["model"]["star_sampled"]
        assert ms["state"] == "ok" and ms["dimension"] == "3d", (label, ms)
        assert ms["n"] == 3 and ms["axes"] == ["x", "y", "z"] and ms["planes"] == ["yz", "zx", "xy"], (label, ms)
        assert ms["varIds"] == ["velocity-magnitude", "pressure"], (label, ms)
        assert "3D · 3 个面 · 2 个变量" in ms["summary"], (label, ms["summary"])
        assert len(ms["pngs"]) == 6 and all(
            isinstance(u, str) and u.startswith("/api/jobs/jstar/field_slices/") for u in ms["pngs"]), (label, ms)
        rs = out["render"]["star_sampled"]
        assert rs["states"] == ["ok"], (label, rs)
        assert len(rs["sliceCards"]) == 3 and len(rs["figures"]) == 6 and len(rs["imgs"]) == 6, (label, rs)
        assert all(i["src"].startswith("http://127.0.0.1:8765/api/jobs/jstar/field_slices/") for i in rs["imgs"]), (label, rs)
        assert "未接入" not in rs["text"] and "尚未接入" not in rs["text"], (label, rs["text"][:160])

        for key in ("not", "disabled", "unavailable", "badslice"):
            assert out["render"][key]["imgs"] == [], (label, key, out["render"][key])
            assert out["render"][key]["figures"] == [], (label, key, out["render"][key])
        assert out["model"]["not"]["state"] == "not_sampled", (label, out["model"]["not"])
        assert "未采样" in out["model"]["not"]["summary"], (label, out["model"]["not"])
        assert "STAR-CCM+" in out["model"]["not"]["reason"], (label, out["model"]["not"])
        assert "STAR-CCM+" in out["render"]["not"]["text"], (label, out["render"]["not"])
        assert out["model"]["disabled"]["state"] == "disabled" and "关闭" in out["model"]["disabled"]["reason"], label
        assert out["model"]["unavailable"]["state"] == "unavailable" and "不可用" in out["model"]["unavailable"]["reason"], label
        if is_public:
            assert "C:\\secret" not in out["model"]["unavailable"]["reason"], (label, out["model"]["unavailable"])
            assert "secret" not in out["render"]["unavailable"]["text"], (label, out["render"]["unavailable"])
        assert out["missing"]["state"] == "missing" and out["missing"]["imgs"] == 0, (label, out["missing"])
        assert "未采样" in out["missing"]["summary"] and "不显示占位图" in out["missing"]["reason"], (label, out["missing"])
        assert "STAR-CCM+" in out["starMissingText"], (label, out["starMissingText"])
        assert out["starContract"]["state"] == "not_sampled" and out["starContract"]["supported"] is False, (label, out["starContract"])
        assert "STAR-CCM+" in out["starContract"]["reason"] and "STAR-CCM+" in out["starContract"]["rendered"], (label, out["starContract"])
        assert out["model"]["badslice"]["state"] == "unavailable" and "不可用" in out["model"]["badslice"]["summary"], (label, out["model"]["badslice"])
        if is_public:
            assert "slice not sampled" in out["render"]["badslice"]["text"], (label, out["render"]["badslice"])
        else:
            assert "slice not sampled" in out["render"]["badslice"]["text"], (label, out["render"]["badslice"])

        bad = out["model"]["badurl"]
        assert bad["n"] == 1 and bad["pngs"] == [None, None] and bad["varIds"] == ["velocity-magnitude", "pressure"], (label, bad)
        assert out["render"]["badurl"]["imgs"] == [], (label, out["render"]["badurl"])
        assert any("未通过受控后端 URL 校验" in x for x in out["render"]["badurl"]["fallbacks"]), (label, out["render"]["badurl"])
        assert "https://evil.example" not in json.dumps(out["render"]["badurl"]), (label, out["render"]["badurl"])
        part = out["model"]["partial"]
        assert part["state"] == "partial" and "部分可用" in part["summary"], (label, part)
        rp = out["render"]["partial"]
        assert len(rp["imgs"]) == 1 and len(rp["figures"]) == 2, (label, rp)
        assert any("该变量在此切片不可用" in x for x in rp["fallbacks"]), (label, rp)
        safe = out["safe"]
        assert safe["ok"] == "/api/jobs/j2d/field_slices/xy_plane_pressure.png", (label, safe)
        assert all(safe[k] is None for k in ("external", "traversal", "otherJob", "nonPng")), (label, safe)


# ---------------------------------------------------------------------------
# 3. Synthetic STAR sampled fixture is covered above; no real run data is used
# ---------------------------------------------------------------------------

def _find_edge():
    for c in (os.environ.get("CFDAUTOPIPE_TEST_EDGE"),
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if c and Path(c).is_file():
            return c
    return None


def _find_react_assets():
    env_dir = os.environ.get("CFDAUTOPIPE_TEST_REACT_DIR")
    if env_dir:
        r = Path(env_dir) / "react.production.min.js"
        rd = Path(env_dir) / "react-dom.production.min.js"
        if r.is_file() and rd.is_file():
            return r, rd
    for react in sorted((ROOT / "docs").glob("**/react.production.min.js")):
        react_dom = react.with_name("react-dom.production.min.js")
        if react_dom.is_file():
            return react, react_dom
    return None, None


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _write_test_png(path: Path, phase: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (240, 150), (20, 30, 55))
        draw = ImageDraw.Draw(img)
        for x in range(0, 240, 2):
            t = x / 239.0
            r = int(30 + 170 * t)
            g = int(75 + 105 * abs(0.5 - t) + 25 * phase)
            b = int(200 - 120 * t)
            draw.rectangle([x, 0, x + 2, 150], fill=(min(r, 255), min(g, 255), min(b, 255)))
        draw.ellipse([60 + 12 * phase, 45, 150 + 12 * phase, 105], outline=(245, 245, 245), width=2)
        img.save(path, "PNG")
    except Exception:
        path.write_bytes(_FALLBACK_PNG)


def _slice_png_info(job_id: str, fname: str, path: Path) -> dict:
    raw = path.read_bytes()
    return {
        "file": "field_slices/" + fname,
        "url": "/api/jobs/%s/field_slices/%s" % (job_id, fname),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
    }


def _make_slice_summary(job_id: str, store: Path, *, dimension: str, slices: list,
                        tmpl: str) -> dict:
    out_slices = []
    for idx, (sid, axis, plane, pos) in enumerate(slices):
        vvars = {}
        for vname, unit, vmin, vmax, vmean in (
                ("velocity-magnitude", "m/s", 0.01, 1.465, 0.992),
                ("pressure", "Pa", -20.5, 35.25, 1.125)):
            fname = "%s_%s_%s.png" % (tmpl, sid, vname)
            fpath = store / job_id / "field_slices" / fname
            _write_test_png(fpath, idx)
            vvars[vname] = {
                "unit": unit, "available": True,
                "min": vmin, "max": vmax, "mean": vmean,
                "sample_count": 1200, "binned_count": 240,
                "png": _slice_png_info(job_id, fname, fpath),
            }
        out_slices.append({
            "id": sid, "axis": axis, "plane": plane, "position": pos, "unit": "m",
            "status": "ok", "nx": 96, "ny": 72, "sample_count": 1200,
            "variables": vvars,
            "pngs": {k: v["png"] for k, v in vvars.items()},
        })
    return {
        "available": True, "status": "sampled", "dimension": dimension,
        "policy": ("default_2d_single_xy" if dimension == "2d" else "default_3d_three_orthogonal"),
        "variables": ["velocity-magnitude", "pressure"],
        "units": {"velocity-magnitude": "m/s", "pressure": "Pa"},
        "center": [1.0, 0.0, 0.0],
        "center_source": "qa_fixture", "surface_unit": "m",
        "slices": out_slices,
    }


def _make_field_focus_ui_fixtures(td: Path) -> dict:
    store = td / "store"
    data = td / "data"
    ansr = data / "runs" / "ansr"
    store.mkdir(parents=True)
    ansr.mkdir(parents=True)
    sidecar = td / "focus_sidecar.json"
    now = datetime.now(timezone.utc)
    iso = lambda ago: (now - timedelta(seconds=ago)).isoformat()

    def seed(job_id: str, study_id: str, title: str, *, solver: str = "fluent"):
        meta = {
            "job_id": job_id, "study_id": study_id, "study_title": title,
            "route": "B", "case_id": "case_" + job_id,
            "goal_summary": "Isolated synthetic QA fixture (no real solve)",
            "owner_label": ("starccm" if solver == "starccm" else "qa"),
            "solver": solver,
        }
        w = JP.ProgressWriter(store, meta=meta, clock=lambda: now - timedelta(seconds=1))
        assert not w.errors, w.errors
        ts = iso(40)
        w.job_created(status="queued", ts=ts)
        w.status_changed("running", ts=ts)
        w.stage_started("iterate", ts=ts)
        return w, ts

    def finish(w, ts, *, iterations: int = 12):
        w.job_finished(
            "completed_with_warnings",
            outcome={"grade": "diagnostic_only", "convergence_claimed": False,
                     "verification_level": "QA_UI_FIXTURE_DIAGNOSTIC"},
            warnings=[], cleanup={"status": "done", "cleanup_ok": True, "residue_count": 0},
            iterations_completed=iterations, finished_at=ts, elapsed_s=2.5, ts=ts)

    ids = {"two": "qa_slice_2d", "three": "qa_slice_3d",
           "star": "qa_slice_star", "plain": "qa_slice_plain"}

    # 2D: one XY face, two real PNGs, plus live/final force samples for focus values.
    w, ts = seed(ids["two"], "qa_study_2d", "QA 2D 默认场切片（一个 XY 面）")
    w.sample_batch(
        residuals={"continuity": [0.2, 0.05]},
        forces={"CL": 0.42, "CD": 0.08, "forces_complete": True},
        iteration=2, ts=iso(25))
    summary2d = _make_slice_summary(
        ids["two"], store, dimension="2d", tmpl="qa2d",
        slices=[("xy_plane", "z", "xy", 0.0)])
    assert w.field_slices(summary2d, ts=iso(20)) is not None
    finish(w, ts)

    # 3D: three orthogonal faces X/Y/Z, two PNGs each.
    w, ts = seed(ids["three"], "qa_study_3d", "QA 3D 默认场切片（三个正交面）")
    summary3d = _make_slice_summary(
        ids["three"], store, dimension="3d", tmpl="qa3d",
        slices=[("x_mid", "x", "yz", 0.5),
                ("y_mid", "y", "zx", -1.0),
                ("z_mid", "z", "xy", 0.25)])
    assert w.field_slices(summary3d, ts=iso(20)) is not None
    finish(w, ts)

    # STAR-CCM+ (no terminal slice record yet) and a plain older-style job.
    w, ts = seed(ids["star"], "starccm_sphere_3d", "QA STAR-CCM+ 默认场切片（旧任务待显式回填）",
                 solver="starccm")
    finish(w, ts)
    w, ts = seed(ids["plain"], "qa_study_plain", "QA 旧任务（无切片事件）")
    finish(w, ts)

    return {
        "store": store, "data": data, "ansr": ansr, "sidecar": sidecar,
        "ids": ids, "real_focus_before": _file_state(REAL_FOCUS),
    }


def _field_focus_harness_html(api_port: int) -> str:
    return r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>CFD workbench field slices + focus confirmation QA</title>
<link rel="icon" href="data:,">
<style>
  html, body { margin: 0; padding: 0; width: 100%; min-height: 100%; background: #F3F5FB; }
  html[data-host-theme="dark"] { background: #080D1B; }
  #root { width: 100%; min-height: 100vh; }
  #root > div { height: auto !important; overflow: visible !important; min-height: 100vh; }
</style>
</head>
<body>
<div id="root"></div>
<script src="/react.production.min.js"></script>
<script src="/react-dom.production.min.js"></script>
<script>
(function () {
  var API_PORT = __API_PORT__;
  var params = new URLSearchParams(location.search);
  var lang = params.get('lang') || 'zh-CN';
  document.documentElement.lang = lang;
  var realFetch = window.fetch.bind(window);
  window.__QA_REQUESTS__ = [];
  window.__QA_FOCUS_FAILURE__ = false;
  window.__QA_OPTIONS_FAILURE__ = false;
  window.fetch = function (url, options) {
    var u = String(url);
    var method = String((options && options.method) || 'GET').toUpperCase();
    if (u.indexOf('http://127.0.0.1:8765/api/') === 0) {
      u = 'http://127.0.0.1:' + API_PORT + u.slice('http://127.0.0.1:8765'.length);
    }
    window.__QA_REQUESTS__.push({ method: method, url: u });
    if (method === 'POST' && u.indexOf('/api/job_focus') >= 0 && window.__QA_FOCUS_FAILURE__) {
      return Promise.resolve(new Response(JSON.stringify({ ok: false, message: 'forced focus failure' }),
        { status: 500, headers: { 'Content-Type': 'application/json' } }));
    }
    if (u.indexOf('/api/job_focus/options') >= 0 && window.__QA_OPTIONS_FAILURE__) {
      return Promise.resolve(new Response(JSON.stringify({ ok: false, message: 'forced options failure' }),
        { status: 500, headers: { 'Content-Type': 'application/json' } }));
    }
    return realFetch(u, options);
  };
  var registrations = {};
  var mainComponent = null;
  window.__ModuleLoader__ = {
    load: function (mod) {
      var exports = mod.factory(function (name) {
        if (name === 'react') return window.React;
        throw new Error('QA harness require: unsupported module ' + name);
      });
      registrations[mod.id] = exports;
    }
  };
  var script = document.createElement('script');
  script.src = '/client.js?t=' + Date.now();
  script.onload = function () {
    var mod = registrations['@local/cfd-workbench'];
    if (!mod || !mod.apply) throw new Error('module did not register');
    var ctx = {
      get: function () { return undefined; },
      slots: {
        inject: function (key, cb) { return cb(); },
        register: function (def, component) {
          if (def.name === 'main') mainComponent = component;
          return function () {};
        }
      }
    };
    mod.apply(ctx);
    if (!mainComponent) throw new Error('main component not registered');
    ReactDOM.createRoot(document.getElementById('root')).render(React.createElement(mainComponent));
  };
  script.onerror = function () { throw new Error('failed to load /client.js'); };
  document.body.appendChild(script);
})();
</script>
</body>
</html>
""".replace("__API_PORT__", str(int(api_port)))


_FIELD_FOCUS_BROWSER_DRIVER = r"""
import fs from 'node:fs';
import { spawn } from 'node:child_process';

const env = process.env;
const EDGE = env.QA_EDGE;
const HTTP_PORT = Number(env.QA_HTTP_PORT);
const API_PORT = Number(env.QA_API_PORT);
const CDP_PORT = Number(env.QA_CDP_PORT);
const OUT_JSON = env.QA_OUT_JSON;
const J2D = env.QA_J2D;
const J3D = env.QA_J3D;
const JSTAR = env.QA_JSTAR;
const JPLAIN = env.QA_JPLAIN;
const BASE = 'http://127.0.0.1:' + HTTP_PORT;
const API_BASE = 'http://127.0.0.1:' + API_PORT;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const report = { checks: {}, failures: [], pageErrors: [], apiRequests: [], networkUrls: [], notes: [] };
function check(name, cond, detail) {
  report.checks[name] = { ok: !!cond, detail: detail === undefined ? null : detail };
  if (!cond) report.failures.push({ name, detail: detail === undefined ? null : detail });
}
function finish(code) {
  try { fs.writeFileSync(OUT_JSON, JSON.stringify(report, null, 2)); } catch (e) {}
  try { if (ws) ws.close(); } catch (e) {}
  try { if (edge) edge.kill(); } catch (e) {}
  process.exit(code);
}

const profile = env.QA_PROFILE_DIR;
fs.rmSync(profile, { recursive: true, force: true });
const edge = spawn(EDGE, [
  '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  '--disable-extensions', '--disable-background-networking', '--disable-sync',
  '--user-data-dir=' + profile, '--remote-debugging-port=' + CDP_PORT,
  '--remote-debugging-address=127.0.0.1', '--window-size=1440,1000', 'about:blank'
], { stdio: 'ignore' });

let ws = null, seq = 0;
const pending = new Map();
let sendCmd = null;
const pageErrors = report.pageErrors;
const apiRequests = report.apiRequests;
async function connect() {
  let list = null;
  for (let i = 0; i < 120; i++) {
    try {
      const r = await fetch('http://127.0.0.1:' + CDP_PORT + '/json/list');
      list = await r.json();
      if (list.some((x) => x.type === 'page')) break;
    } catch (e) { /* waiting for DevTools */ }
    await sleep(150);
  }
  const page = list && list.find((x) => x.type === 'page');
  if (!page) throw new Error('no Edge page target on CDP port ' + CDP_PORT);
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) {
      const { resolve, reject } = pending.get(m.id);
      pending.delete(m.id);
      if (m.error) reject(new Error(JSON.stringify(m.error))); else resolve(m.result);
    } else if (m.method === 'Runtime.exceptionThrown') {
      pageErrors.push('EXC: ' + (m.params.exceptionDetails.exception && m.params.exceptionDetails.exception.description || m.params.exceptionDetails.text));
    } else if (m.method === 'Log.entryAdded' && m.params.entry.level === 'error') {
      pageErrors.push('LOG: ' + m.params.entry.text);
    } else if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') {
      pageErrors.push('CONSOLE: ' + m.params.args.map((a) => a.value || a.description || '').join(' '));
    } else if (m.method === 'Network.requestWillBeSent') {
      const u = m.params.request.url;
      if (u.indexOf('/api/') >= 0) apiRequests.push({ method: m.params.request.method, url: u });
      if (u.indexOf('http') === 0) report.networkUrls.push(u);
    } else if (m.method === 'Fetch.requestPaused') {
      const req = m.params && m.params.request;
      const u = (req && req.url) || '';
      let nextUrl = u;
      if (u.indexOf('http://127.0.0.1:8765/') === 0) {
        nextUrl = API_BASE + u.slice('http://127.0.0.1:8765'.length);
      }
      if (sendCmd) sendCmd('Fetch.continueRequest', { requestId: m.params.requestId, url: nextUrl }).catch(() => {});
    }
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  await send('Page.enable'); await send('Runtime.enable');
  await send('Log.enable'); await send('Network.enable');
  sendCmd = send;
  await send('Fetch.enable', { patterns: [{ urlPattern: 'http://127.0.0.1:8765/*', requestStage: 'Request' }] });
  return send;
}
let send = null;
async function ev(expr) {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error('eval failed: ' + JSON.stringify(r.exceptionDetails.exception || r.exceptionDetails));
  return r.result.value;
}
async function waitFor(cond, timeout = 12000) {
  const t = Date.now();
  while (Date.now() - t < timeout) {
    try { if (await ev(cond)) return true; } catch (e) { /* retry */ }
    await sleep(100);
  }
  throw new Error('timeout waiting for: ' + cond);
}
async function viewport(w, h) {
  await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: false });
}
const READY = "document.readyState==='complete' && !!document.querySelector('.cfdwb-root') && !!document.querySelector('.cfdwb-detail-head') && !!document.querySelector('[data-detail-focus]') && !document.querySelector('.cfdwb-jobs-skel')";
const READY_LIST = "document.readyState==='complete' && !!document.querySelector('.cfdwb-root') && document.querySelectorAll('.cfdwb-jobs-jobcard, .cfdwb-run-card').length===4 && !document.querySelector('.cfdwb-jobs-skel')";
async function gotoJob(id) {
  await send('Page.navigate', { url: BASE + '/index.html?lang=zh-CN&t=' + Date.now() + '#tab=tasks&job=' + encodeURIComponent(id) });
  await waitFor(READY, 15000);
  await sleep(350);
}
const SLICE_QUERY = `(() => {
  const clean = (x) => x ? String(x.innerText || '').replace(/\\s+/g, ' ').trim() : '';
  const block = document.querySelector('.cfdwb-field-slices-block');
  if (!block) return { present: false };
  const root = block.querySelector('[data-field-slices]');
  const det = block.querySelector('details.cfdwb-slices');
  const summary = block.querySelector('[data-slices-summary]') || block.querySelector('.cfdwb-slices-summary-static');
  const imgs = [...block.querySelectorAll('img.cfdwb-slice-img')];
  return {
    present: true, state: root ? root.getAttribute('data-slices-state') : null,
    open: det ? det.open : null, summary: clean(summary),
    text: clean(block), cards: block.querySelectorAll('.cfdwb-slice-card').length,
    axes: [...block.querySelectorAll('.cfdwb-slice-card')].map(x => x.getAttribute('data-slice-axis')),
    planes: [...block.querySelectorAll('.cfdwb-slice-card')].map(x => x.getAttribute('data-slice-plane')),
    figures: [...block.querySelectorAll('.cfdwb-slice-figure')].map(x => x.getAttribute('data-variable')),
    imgs: imgs.map(i => ({ src: i.getAttribute('src') || '', alt: i.getAttribute('alt') || '', nw: i.naturalWidth, complete: i.complete })),
    fallbacks: [...block.querySelectorAll('.cfdwb-slice-fallback')].map(clean),
    sliceEmpty: block.querySelectorAll('.cfdwb-slices-empty').length,
  };
})()`;

try {
  send = await connect();
  await viewport(1440, 1000);
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await send('Page.navigate', { url: BASE + '/index.html?lang=zh-CN&t=' + Date.now() + '#tab=tasks' });
  await waitFor(READY_LIST, 15000);
  await sleep(350);
  const list = await ev(`(() => {
    const cards = [...document.querySelectorAll('.cfdwb-jobs-jobcard, .cfdwb-run-card')];
    return { count: cards.length, boxes: document.querySelectorAll('.cfdwb-focus-box').length,
      buttons: [...document.querySelectorAll('[data-focus-open]')].map(b => (b.innerText || '').trim()),
      configured: [...document.querySelectorAll('.cfdwb-focus-box')].map(b => b.getAttribute('data-focus-configured')) };
  })()`);
  check('task_list_shows_unconfirmed_focus_entry_without_preselection',
    list.count === 4 && list.boxes === 4 && list.buttons.length === 4 &&
    list.buttons.every(b => b === '选择关注指标') && list.configured.every(c => c === 'false'), list);

  // ---- 2D detail: one XY face, velocity + pressure, real PNGs only ----
  await gotoJob(J2D);
  const before2d = await ev(SLICE_QUERY);
  check('2d_field_slices_collapsed_summary_one_face_two_variables',
    before2d.present && before2d.state === 'ok' && before2d.open === false &&
    before2d.summary.includes('2D') && before2d.summary.includes('1 个面') &&
    before2d.summary.includes('2 个变量') && before2d.summary.includes('速度幅值') &&
    before2d.summary.includes('压力') && before2d.cards === 1 && before2d.axes.join(',') === 'z' &&
    before2d.planes.join(',') === 'xy', before2d);
  await ev(`(() => { const d = document.querySelector('.cfdwb-field-slices-block details.cfdwb-slices'); if (d) { d.querySelector('summary').click(); d.scrollIntoView({ block: 'center' }); } return !!(d && d.open); })()`);
  await waitFor(`(() => { const imgs = [...document.querySelectorAll('.cfdwb-field-slices-block img.cfdwb-slice-img')]; return imgs.length === 2 && imgs.every(i => i.complete && i.naturalWidth > 0); })()`, 12000);
  const expanded2d = await ev(SLICE_QUERY);
  check('2d_field_slices_expands_two_real_backend_pngs',
    expanded2d.open === true && expanded2d.cards === 1 && expanded2d.imgs.length === 2 &&
    expanded2d.figures.join(',') === 'velocity-magnitude,pressure' &&
    expanded2d.imgs.every(i => i.nw > 0 && (i.src.startsWith(API_BASE + '/api/jobs/' + J2D + '/field_slices/') || i.src.startsWith('http://127.0.0.1:8765/api/jobs/' + J2D + '/field_slices/')) && i.src.endsWith('.png')) &&
    expanded2d.imgs.every(i => i.src.indexOf('..') < 0 && i.alt.indexOf('XY') >= 0) &&
    expanded2d.text.includes('m/s') && expanded2d.text.includes('Pa'), expanded2d);
  await ev("window.scrollTo(0, 0)");

  // ---- Focus confirmation on the same job ----
  const f0 = await ev(`(() => {
    const clean = (x) => x ? String(x.innerText || '').replace(/\\s+/g, ' ').trim() : '';
    const area = document.querySelector('[data-detail-focus]');
    const box = area && area.querySelector('.cfdwb-focus-box');
    const btn = area && area.querySelector('[data-focus-open]');
    return { present: !!area, configured: box ? box.getAttribute('data-focus-configured') : null,
      title: clean(box && box.querySelector('.cfdwb-focus-title')),
      text: clean(box), button: clean(btn), expanded: btn ? btn.getAttribute('aria-expanded') : null };
  })()`);
  check('detail_focus_starts_as_unconfirmed_system_placeholder',
    f0.present && f0.configured === 'false' && f0.title === '系统占位指标（尚未由用户确认）' &&
    f0.text.includes('连续性残差') && f0.text.includes('横滚力矩 Mx') &&
    f0.text.includes('选择关注指标') && f0.button === '选择关注指标' && f0.expanded === 'false' &&
    f0.text.includes('不代表项目目标或用户选择'), f0);

  await ev(`document.querySelector('[data-detail-focus] [data-focus-open]').click()`);
  await waitFor(`(() => { const p = document.querySelector('[data-focus-confirm]'); return !!p && p.querySelectorAll('[data-metric-checkbox]').length >= 20; })()`, 12000);
  const panel0 = await ev(`(() => {
    const clean = (x) => x ? String(x.innerText || '').replace(/\\s+/g, ' ').trim() : '';
    const p = document.querySelector('[data-focus-confirm]');
    const boxes = [...p.querySelectorAll('[data-metric-checkbox]')];
    const ids = boxes.map(b => b.getAttribute('data-metric-checkbox'));
    const submit = p.querySelector('[data-focus-submit]');
    return { role: p.getAttribute('role'), labelled: p.getAttribute('aria-labelledby'),
      total: boxes.length, ids, checked: boxes.filter(b => b.checked).map(b => b.getAttribute('data-metric-checkbox')),
      submitDisabled: submit ? submit.disabled : null, submitText: clean(submit),
      selectedText: clean(p.querySelector('.cfdwb-focus-selected')), text: clean(p),
      focusRequestCount: (window.__QA_REQUESTS__ || []).filter(r => r.method === 'POST' && r.url.indexOf('/api/job_focus') >= 0).length };
  })()`);
  const requiredIds = ['lift_to_drag', 'reattachment_length_ratio', 'max_mach', 'shock_position_xc', 'continuity', 'CD', 'CL'];
  check('focus_panel_lists_registry_options_with_no_preselection_and_disabled_confirm',
    panel0.role === 'region' && panel0.labelled === 'cfdwb-focus-panel-' + J2D + '-title' &&
    panel0.total >= 20 && requiredIds.every(id => panel0.ids.includes(id)) &&
    panel0.checked.length === 0 && panel0.submitDisabled === true &&
    panel0.selectedText.includes('已选择 0 / 4 项') && panel0.focusRequestCount === 0 &&
    panel0.text.includes('系统占位默认值不会自动提交'), panel0);

  // Cancel keeps state unchanged and never POSTs.
  await ev(`document.querySelector('[data-focus-confirm] .cfdwb-focus-panel-close').click()`);
  await waitFor(`!document.querySelector('[data-focus-confirm]')`, 5000);
  const afterCancel = await ev(`(() => {
    const box = document.querySelector('[data-detail-focus] .cfdwb-focus-box');
    return { configured: box ? box.getAttribute('data-focus-configured') : null,
      panel: !!document.querySelector('[data-focus-confirm]'),
      posts: (window.__QA_REQUESTS__ || []).filter(r => r.method === 'POST' && r.url.indexOf('/api/job_focus') >= 0).length };
  })()`);
  check('focus_cancel_keeps_unconfirmed_state_and_posts_nothing',
    afterCancel.configured === 'false' && afterCancel.panel === false && afterCancel.posts === 0, afterCancel);

  // Options failure shows a real error, not fake options.
  await ev(`window.__QA_OPTIONS_FAILURE__ = true; document.querySelector('[data-detail-focus] [data-focus-open]').click()`);
  await waitFor(`(() => { const e = document.querySelector('[data-focus-confirm] .cfdwb-focus-panel-error'); return !!e && e.getAttribute('role') === 'alert'; })()`, 8000);
  const optionsFail = await ev(`(() => {
    const clean = (x) => x ? String(x.innerText || '').replace(/\\s+/g, ' ').trim() : '';
    const p = document.querySelector('[data-focus-confirm]');
    return { error: clean(p && p.querySelector('.cfdwb-focus-panel-error')),
      checkboxes: p ? p.querySelectorAll('[data-metric-checkbox]').length : -1 };
  })()`);
  check('focus_options_load_failure_is_explicit_and_has_no_fake_options',
    optionsFail.checkboxes === 0 && optionsFail.error.includes('可用指标读取失败') &&
    optionsFail.error.includes('forced options failure'), optionsFail);
  await ev(`window.__QA_OPTIONS_FAILURE__ = false; document.querySelector('[data-focus-confirm] .cfdwb-focus-panel-close').click()`);
  await waitFor(`!document.querySelector('[data-focus-confirm]')`, 5000);

  // Open again, select 2 metrics, confirm; verify refresh and real status.
  await ev(`document.querySelector('[data-detail-focus] [data-focus-open]').click()`);
  await waitFor(`(() => { const p = document.querySelector('[data-focus-confirm]'); return !!p && p.querySelectorAll('[data-metric-checkbox]').length >= 20; })()`, 10000);
  await ev(`document.querySelector('[data-metric-checkbox="lift_to_drag"]').click()`);
  await waitFor(`document.querySelector('[data-metric-checkbox="lift_to_drag"]').checked && !document.querySelector('[data-focus-submit]').disabled`, 4000);
  await ev(`document.querySelector('[data-metric-checkbox="CL"]').click()`);
  await waitFor(`document.querySelector('[data-metric-checkbox="CL"]').checked && document.querySelector('.cfdwb-focus-selected').innerText.indexOf('2 / 4') >= 0`, 4000);
  const panelReady = await ev(`(() => {
    const p = document.querySelector('[data-focus-confirm]');
    const checked = [...p.querySelectorAll('[data-metric-checkbox]')].filter(b => b.checked).map(b => b.getAttribute('data-metric-checkbox'));
    return { checked, submitDisabled: p.querySelector('[data-focus-submit]').disabled };
  })()`);
  check('focus_panel_tracks_user_selection_before_confirm',
    panelReady.checked.slice().sort().join(',') === 'CL,lift_to_drag' && panelReady.submitDisabled === false, panelReady);
  await ev(`document.querySelector('[data-focus-submit]').click()`);
  await waitFor(`(() => { const a = document.querySelector('[data-detail-focus]'); const b = a && a.querySelector('.cfdwb-focus-box'); return !!b && b.getAttribute('data-focus-configured') === 'true' && !!a.querySelector('.cfdwb-focus-saved'); })()`, 10000);
  await sleep(250);
  const saved = await ev(`(() => {
    const clean = (x) => x ? String(x.innerText || '').replace(/\\s+/g, ' ').trim() : '';
    const a = document.querySelector('[data-detail-focus]');
    const box = a.querySelector('.cfdwb-focus-box');
    const items = [...a.querySelectorAll('.cfdwb-focus-item')];
    return { configured: box.getAttribute('data-focus-configured'), title: clean(box.querySelector('.cfdwb-focus-title')),
      ids: items.map(i => i.getAttribute('data-metric-id')), count: items.length,
      values: items.map(i => clean(i.querySelector('.cfdwb-focus-value'))), text: clean(a),
      savedText: clean(a.querySelector('.cfdwb-focus-saved')), button: !!a.querySelector('[data-focus-open]'),
      panel: !!document.querySelector('[data-focus-confirm]'),
      posts: (window.__QA_REQUESTS__ || []).filter(r => r.method === 'POST' && r.url.indexOf('/api/job_focus') >= 0).length,
      detailRefreshes: (window.__QA_REQUESTS__ || []).filter(r => r.method === 'GET' && r.url.indexOf('/api/jobs/' + ${JSON.stringify(J2D)}) >= 0).length };
  })()`);
  check('focus_confirm_posts_once_and_refreshes_to_configured_order_and_values',
    saved.configured === 'true' && saved.title === '关注指标（按设定顺序）' &&
    saved.ids.join(',') === 'lift_to_drag,CL' && saved.count === 2 &&
    saved.values[0].includes('5.25') && saved.values[1].includes('0.42') &&
    saved.savedText.includes('已保存关注指标') && saved.button === false && saved.panel === false &&
    saved.posts === 1 && saved.detailRefreshes >= 2, saved);

  // ---- 3D detail: three orthogonal faces, six real backend PNGs ----
  await gotoJob(J3D);
  const before3d = await ev(SLICE_QUERY);
  check('3d_field_slices_collapsed_summary_three_faces_two_variables',
    before3d.present && before3d.state === 'ok' && before3d.open === false &&
    before3d.summary.includes('3D') && before3d.summary.includes('3 个面') &&
    before3d.summary.includes('2 个变量') && before3d.cards === 3 &&
    before3d.axes.join(',') === 'x,y,z' && before3d.planes.join(',') === 'yz,zx,xy', before3d);
  await ev(`(() => { const d = document.querySelector('.cfdwb-field-slices-block details.cfdwb-slices'); if (d) { d.querySelector('summary').click(); d.scrollIntoView({ block: 'center' }); } return !!(d && d.open); })()`);
  await waitFor(`(() => { const imgs = [...document.querySelectorAll('.cfdwb-field-slices-block img.cfdwb-slice-img')]; return imgs.length === 6 && imgs.every(i => i.complete && i.naturalWidth > 0); })()`, 15000);
  const expanded3d = await ev(SLICE_QUERY);
  check('3d_field_slices_expands_six_real_backend_pngs_on_three_orthogonal_faces',
    expanded3d.open === true && expanded3d.cards === 3 && expanded3d.imgs.length === 6 &&
    expanded3d.axes.join(',') === 'x,y,z' && expanded3d.planes.join(',') === 'yz,zx,xy' &&
    expanded3d.figures.length === 6 &&
    expanded3d.imgs.every(i => i.nw > 0 && (i.src.startsWith(API_BASE + '/api/jobs/' + J3D + '/field_slices/') || i.src.startsWith('http://127.0.0.1:8765/api/jobs/' + J3D + '/field_slices/')) && i.src.endsWith('.png')) &&
    expanded3d.imgs.every(i => i.alt.includes('XY') || i.alt.includes('YZ') || i.alt.includes('ZX')), expanded3d);
  await ev(`(() => { const img = document.querySelector('.cfdwb-field-slices-block img.cfdwb-slice-img'); if (img) img.dispatchEvent(new Event('error')); return !!img; })()`);
  await waitFor(`(() => { const fb = document.querySelector('.cfdwb-field-slices-block .cfdwb-slice-fallback'); return !!fb && (fb.innerText || '').indexOf('切片图加载失败') >= 0; })()`, 5000);
  const imgFail = await ev(`(() => { const blk = document.querySelector('.cfdwb-field-slices-block'); return { imgs: blk.querySelectorAll('img.cfdwb-slice-img').length, fallbacks: blk.querySelectorAll('.cfdwb-slice-fallback').length, text: blk.innerText.replace(/\\s+/g, ' ').trim() }; })()`);
  check('field_slice_png_load_failure_shows_explicit_fallback',
    imgFail.imgs === 5 && imgFail.fallbacks === 1 && imgFail.text.includes('切片图加载失败'), imgFail);

  // ---- Focus failure path + max-4 disable + cancel ----
  await ev(`document.querySelector('[data-detail-focus] [data-focus-open]').click()`);
  await waitFor(`(() => { const p = document.querySelector('[data-focus-confirm]'); return !!p && p.querySelectorAll('[data-metric-checkbox]').length >= 20; })()`, 10000);
  for (const mid of ['drag', 'CL', 'CD', 'continuity']) {
    await ev(`document.querySelector('[data-metric-checkbox="${mid}"]').click()`);
    await sleep(80);
  }
  await waitFor(`document.querySelector('.cfdwb-focus-selected').innerText.indexOf('4 / 4') >= 0`, 4000);
  const max4 = await ev(`(() => {
    const boxes = [...document.querySelectorAll('[data-focus-confirm] [data-metric-checkbox]')];
    const checked = boxes.filter(b => b.checked).map(b => b.getAttribute('data-metric-checkbox'));
    const uncheckedDisabled = boxes.filter(b => !b.checked).every(b => b.disabled);
    const checkedEnabled = boxes.filter(b => b.checked).every(b => !b.disabled);
    return { checked, uncheckedDisabled, checkedEnabled, total: boxes.length };
  })()`);
  check('focus_panel_caps_selection_at_four_and_disables_more',
    max4.checked.length === 4 && max4.uncheckedDisabled && max4.checkedEnabled && max4.total > 4, max4);
  await ev(`window.__QA_FOCUS_FAILURE__ = true; document.querySelector('[data-focus-submit]').click()`);
  await waitFor(`(() => { const e = document.querySelector('[data-focus-confirm] .cfdwb-focus-panel-error'); return !!e && e.innerText.indexOf('forced focus failure') >= 0; })()`, 8000);
  const failed = await ev(`(() => {
    const clean = (x) => x ? String(x.innerText || '').replace(/\\s+/g, ' ').trim() : '';
    const box = document.querySelector('[data-detail-focus] .cfdwb-focus-box');
    const p = document.querySelector('[data-focus-confirm]');
    const submit = p && p.querySelector('[data-focus-submit]');
    return { error: clean(p && p.querySelector('.cfdwb-focus-panel-error')),
      configured: box ? box.getAttribute('data-focus-configured') : null,
      panel: !!p, checked: p ? [...p.querySelectorAll('[data-metric-checkbox]')].filter(b => b.checked).length : -1,
      saved: !!document.querySelector('.cfdwb-focus-saved'), submitDisabled: submit ? submit.disabled : null };
  })()`);
  check('focus_post_failure_is_explicit_and_keeps_unconfirmed_state',
    failed.error.includes('forced focus failure') && failed.configured === 'false' &&
    failed.panel === true && failed.checked === 4 && failed.saved === false &&
    failed.submitDisabled === false, failed);
  await ev(`window.__QA_FOCUS_FAILURE__ = false; document.querySelector('[data-focus-confirm] .cfdwb-focus-panel-close').click()`);
  await waitFor(`!document.querySelector('[data-focus-confirm]')`, 5000);
  const afterFailCancel = await ev(`(() => {
    const box = document.querySelector('[data-detail-focus] .cfdwb-focus-box');
    return { configured: box ? box.getAttribute('data-focus-configured') : null,
      saved: !!document.querySelector('.cfdwb-focus-saved') };
  })()`);
  check('focus_failure_cancel_returns_to_placeholder', afterFailCancel.configured === 'false' && afterFailCancel.saved === false, afterFailCancel);

  // ---- STAR-CCM+ and plain legacy jobs: explicit empty state, no images ----
  await gotoJob(JSTAR);
  const star = await ev(SLICE_QUERY);
  check('starccm_field_slices_explicit_empty_state_no_fake_image',
    star.present && star.state === 'not_sampled' && star.sliceEmpty === 1 &&
    star.cards === 0 && star.imgs.length === 0 && star.summary.includes('未采样') &&
    star.text.includes('STAR-CCM+') && star.text.includes('没有默认终态场切片记录') &&
    star.text.includes('旧任务需显式回填') && star.text.includes('只读导出') &&
    !star.text.includes('未接入') && !star.text.includes('尚未接入') && star.text.includes('不显示占位图'), star);
  await gotoJob(JPLAIN);
  const plain = await ev(SLICE_QUERY);
  check('legacy_job_field_slices_explicit_not_sampled_no_fake_image',
    plain.present && plain.state === 'not_sampled' && plain.sliceEmpty === 1 &&
    plain.cards === 0 && plain.imgs.length === 0 && plain.summary.includes('未采样') &&
    plain.text.includes('该运行未采样默认速度/压力场') && plain.text.includes('不显示占位图'), plain);

  // Mobile 390 layout check on the 3D detail with slices expanded.
  await gotoJob(J3D);
  await ev(`(() => { const d = document.querySelector('.cfdwb-field-slices-block details.cfdwb-slices'); if (d && !d.open) d.querySelector('summary').click(); })()`);
  await viewport(390, 844);
  await sleep(450);
  const mobile = await ev(`(() => ({ overflow: document.documentElement.scrollWidth - window.innerWidth, imgs: document.querySelectorAll('.cfdwb-slice-img').length }))()`);
  check('mobile_390_field_slices_no_horizontal_overflow', mobile.overflow <= 1 && mobile.imgs === 6, mobile);
  await viewport(1440, 1000);

  // Final guard: only loopback URLs, and the expected real /api/job_focus writes.
  const external = report.networkUrls.filter(u => u.indexOf('http://127.0.0.1:') !== 0 && u.indexOf('http://localhost:') !== 0);
  const focusPosts = apiRequests.filter(r => r.method === 'POST' && r.url.indexOf('/api/job_focus') >= 0);
  const nonFocusPosts = apiRequests.filter(r => r.method === 'POST' && r.url.indexOf('/api/job_focus') >= 0 ? false : r.url.indexOf('/api/job_focus') < 0 && r.method !== 'GET');
  check('network_only_loopback_and_only_expected_focus_posts',
    external.length === 0 && focusPosts.length === 1 && nonFocusPosts.length === 0, {
      external, focusPosts: focusPosts.length, nonFocusPosts });
  check('no_page_errors', pageErrors.length === 0, pageErrors);
  await sleep(150);
  finish(report.failures.length === 0 && pageErrors.length === 0 ? 0 : 1);
} catch (e) {
  report.failures.push({ name: 'driver_exception', detail: String(e && e.stack || e) });
  try {
    if (send) report.notes.push(await ev("({body: String(document.body && document.body.innerText || '').slice(0, 2200), hash: location.hash, root: !!document.querySelector('.cfdwb-root'), detail: !!document.querySelector('.cfdwb-detail-head'), focusArea: !!document.querySelector('[data-detail-focus]'), slices: !!document.querySelector('[data-field-slices]'), skel: !!document.querySelector('.cfdwb-jobs-skel'), reqs: (window.__QA_REQUESTS__ || []).slice(-18)})"));
  } catch (diagErr) { report.notes.push('diag failed: ' + String(diagErr)); }
  finish(1);
} finally {
  try { if (ws) ws.close(); } catch (e) {}
  try { if (edge) edge.kill(); } catch (e) {}
}
"""


def test_browser_headless_edge_field_slices_and_focus_confirm_isolated():
    edge = _find_edge()
    react, react_dom = _find_react_assets()
    if not (NODE and edge and react and react_dom):
        print("  SKIP field/focus browser scenario (needs node + Edge + bundled React runtime):",
              {"node": bool(NODE), "edge": edge, "react": bool(react and react_dom)})
        return
    td = Path(tempfile.mkdtemp(prefix="field_focus_ui_"))
    api_srv = static_srv = None
    api_thread = static_thread = None
    try:
        fx = _make_field_focus_ui_fixtures(td)
        with _clean_workbench_env():
            os.environ.update({
                "CFDAUTOPIPE_JOB_STORE_DIR": str(fx["store"]),
                "CFDAUTOPIPE_JOB_FOCUS_FILE": str(fx["sidecar"]),
                "CFDAUTOPIPE_DATA_ROOT": str(fx["data"]),
                "CFDAUTOPIPE_ANS_RUNS_DIR": str(fx["ansr"]),
            })
            artifacts_fixture = {"ok": True, "total_groups": 0, "shown": 0,
                                 "totals": {"project_runs": 0, "output_dirs": 0, "ansr_runs": 0},
                                 "roots": [], "recent": []}
            examples_fixture = {"ok": True, "root": str(ROOT), "examples": []}
            with mock.patch.object(W, "_central_data_root", lambda *a, **k: fx["data"]), \
                    mock.patch.object(W, "_artifacts_overview", lambda limit=12: artifacts_fixture), \
                    mock.patch.object(W, "_env_overview", lambda: []), \
                    mock.patch.object(W, "_recent_runs", lambda limit=5: {"ok": True, "total": 0, "runs": []}), \
                    mock.patch.object(W, "examples", lambda: examples_fixture):
                sanity = W.jobs_list(status="all", limit=50)
                assert sanity["ok"] is True, sanity
                by_id = {j["job_id"]: j for j in sanity["jobs"]}
                assert set(by_id) == set(fx["ids"].values()), sorted(by_id)
                assert by_id[fx["ids"]["star"]]["solver"] == "starccm", by_id[fx["ids"]["star"]]
                assert not fx["sidecar"].exists()
                api_srv = W.make_server("127.0.0.1", 0)
                api_port = api_srv.server_address[1]
                api_thread = threading.Thread(target=api_srv.serve_forever,
                                              kwargs={"poll_interval": 0.05}, daemon=True)
                api_thread.start()
                api_base = "http://127.0.0.1:%d" % api_port
                # Validate fixture payload and real PNG endpoint before launching Edge.
                code, _, detail, _ = _http_json(api_port, "GET", "/api/jobs/" + fx["ids"]["two"],
                                                headers={"Origin": api_base})
                assert code == 200 and detail["ok"] is True, (code, detail)
                fs2 = detail["job"]["metrics"]["field_slices"]
                assert fs2["available"] is True and fs2["status"] == "sampled" and len(fs2["slices"]) == 1, fs2
                assert fs2["slices"][0]["axis"] == "z" and fs2["slices"][0]["plane"] == "xy", fs2
                assert set(fs2["slices"][0]["variables"]) == {"velocity-magnitude", "pressure"}, fs2
                code, _, detail3, _ = _http_json(api_port, "GET", "/api/jobs/" + fx["ids"]["three"],
                                                 headers={"Origin": api_base})
                fs3 = detail3["job"]["metrics"]["field_slices"]
                assert fs3["available"] is True and fs3["status"] == "sampled" and len(fs3["slices"]) == 3, fs3
                assert [s["axis"] for s in fs3["slices"]] == ["x", "y", "z"], fs3
                assert [s["plane"] for s in fs3["slices"]] == ["yz", "zx", "xy"], fs3
                assert all(set(s["variables"]) == {"velocity-magnitude", "pressure"} for s in fs3["slices"]), fs3
                code, _, star_detail, _ = _http_json(api_port, "GET", "/api/jobs/" + fx["ids"]["star"],
                                                     headers={"Origin": api_base})
                star_fs = star_detail["job"]["metrics"]["field_slices"]
                assert star_fs["available"] is False and star_fs["status"] == "not_sampled", star_fs
                assert star_detail["job"]["solver"] == "starccm", star_detail["job"].get("solver")
                code, hdrs, png_obj, png_raw = _http_json(
                    api_port, "GET", fs2["slices"][0]["variables"]["velocity-magnitude"]["png"]["url"])
                assert code == 200 and png_raw.startswith(b"\x89PNG\r\n\x1a\n"), (code, hdrs, png_obj)
                assert hdrs.get("Content-Type") == "image/png", hdrs
                # Path traversal/arbitrary artifact endpoint stays 404.
                for bad in ("/api/jobs/%s/field_slices/../secret.png" % fx["ids"]["two"],
                            "/api/jobs/%s/field_slices/not-there.png" % fx["ids"]["two"]):
                    code, _, _, _ = _http_json(api_port, "GET", bad)
                    assert code == 404, (bad, code)

                client_bytes = CLIENT.read_bytes()
                react_bytes = react.read_bytes()
                react_dom_bytes = react_dom.read_bytes()

                class Handler(BaseHTTPRequestHandler):
                    def log_message(self, fmt, *args):
                        pass

                    def do_GET(self):  # noqa: N802
                        path = self.path.split("?")[0]
                        if path in ("/", "/index.html"):
                            body, ctype = (_field_focus_harness_html(api_port).encode("utf-8"),
                                           "text/html; charset=utf-8")
                        elif path == "/client.js":
                            body, ctype = client_bytes, "text/javascript; charset=utf-8"
                        elif path == "/react.production.min.js":
                            body, ctype = react_bytes, "text/javascript; charset=utf-8"
                        elif path == "/react-dom.production.min.js":
                            body, ctype = react_dom_bytes, "text/javascript; charset=utf-8"
                        else:
                            self.send_response(404)
                            self.end_headers()
                            return
                        self.send_response(200)
                        self.send_header("Content-Type", ctype)
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(body)

                static_srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
                http_port = static_srv.server_address[1]
                static_thread = threading.Thread(target=static_srv.serve_forever,
                                                 kwargs={"poll_interval": 0.05}, daemon=True)
                static_thread.start()
                cdp_port = _free_port()
                driver = td / "field_focus_browser_driver.mjs"
                driver.write_text(_FIELD_FOCUS_BROWSER_DRIVER, encoding="utf-8")
                out_json = td / "browser_report.json"
                env = dict(os.environ)
                env.update({
                    "QA_EDGE": edge, "QA_HTTP_PORT": str(http_port), "QA_API_PORT": str(api_port),
                    "QA_CDP_PORT": str(cdp_port), "QA_OUT_JSON": str(out_json),
                    "QA_PROFILE_DIR": str(td / "edge-profile-field-focus"),
                    "QA_J2D": fx["ids"]["two"], "QA_J3D": fx["ids"]["three"],
                    "QA_JSTAR": fx["ids"]["star"], "QA_JPLAIN": fx["ids"]["plain"],
                })
                try:
                    proc = subprocess.run([NODE, str(driver)], cwd=str(td), env=env,
                                          capture_output=True, text=True, encoding="utf-8",
                                          errors="replace", timeout=45)
                except subprocess.TimeoutExpired as exc:
                    raise AssertionError("field/focus browser scenario timed out: %s" % (exc,))
                report = json.loads(out_json.read_text(encoding="utf-8")) if out_json.is_file() else None
                assert report is not None, (
                    "browser driver produced no report\nSTDOUT:%s\nSTDERR:%s" % (
                        (proc.stdout or "")[-1500:], (proc.stderr or "")[-2500:]))
                failures = report.get("failures", [])
                checks = report.get("checks", {})
                assert proc.returncode == 0 and not failures, (
                    "field/focus browser failed (exit %s): %s\nPAGE ERRORS: %s\nNOTES: %s\nSTDERR: %s" % (
                        proc.returncode, json.dumps(failures, ensure_ascii=False)[:5000],
                        json.dumps(report.get("pageErrors"), ensure_ascii=False)[:1500],
                        json.dumps(report.get("notes"), ensure_ascii=False)[:2500],
                        (proc.stderr or "")[-1000:]))
                assert not report.get("pageErrors"), report.get("pageErrors")
                required = (
                    "task_list_shows_unconfirmed_focus_entry_without_preselection",
                    "2d_field_slices_collapsed_summary_one_face_two_variables",
                    "2d_field_slices_expands_two_real_backend_pngs",
                    "detail_focus_starts_as_unconfirmed_system_placeholder",
                    "focus_panel_lists_registry_options_with_no_preselection_and_disabled_confirm",
                    "focus_cancel_keeps_unconfirmed_state_and_posts_nothing",
                    "focus_options_load_failure_is_explicit_and_has_no_fake_options",
                    "focus_panel_tracks_user_selection_before_confirm",
                    "focus_confirm_posts_once_and_refreshes_to_configured_order_and_values",
                    "3d_field_slices_collapsed_summary_three_faces_two_variables",
                    "3d_field_slices_expands_six_real_backend_pngs_on_three_orthogonal_faces",
                    "field_slice_png_load_failure_shows_explicit_fallback",
                    "focus_panel_caps_selection_at_four_and_disables_more",
                    "focus_post_failure_is_explicit_and_keeps_unconfirmed_state",
                    "focus_failure_cancel_returns_to_placeholder",
                    "starccm_field_slices_explicit_empty_state_no_fake_image",
                    "legacy_job_field_slices_explicit_not_sampled_no_fake_image",
                    "mobile_390_field_slices_no_horizontal_overflow",
                    "network_only_loopback_and_only_expected_focus_posts",
                    "no_page_errors",
                )
                missing = [n for n in required if not (isinstance(checks.get(n), dict) and checks[n].get("ok") is True)]
                assert not missing, ("missing/not ok browser checks", missing,
                                     json.dumps(checks, ensure_ascii=False)[:4000])
                # Only the temp ledger got the explicit user selection; failed POST wrote nothing.
                ledger = json.loads(fx["sidecar"].read_text(encoding="utf-8"))
                assert list(ledger["jobs"].keys()) == [fx["ids"]["two"]], ledger
                assert ledger["jobs"][fx["ids"]["two"]]["metrics"] == ["lift_to_drag", "CL"], ledger
                assert ledger["studies"] == {} and ledger["trials"] == {}, ledger
                assert not list(td.glob("**/*.tmp")), "no atomic-write temp leftovers expected"
                assert _file_state(REAL_FOCUS) == fx["real_focus_before"], "real focus ledger changed!"
                print("  ok  field/focus browser scenario: %d checks (isolated ports HTTP %d / API %d)" % (
                    len(checks), http_port, api_port))
    finally:
        for srv in (static_srv, api_srv):
            if srv is not None:
                try:
                    srv.shutdown()
                    srv.server_close()
                except Exception:
                    pass
        for th in (static_thread, api_thread):
            if th is not None:
                th.join(timeout=3)
        shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        t0 = time.time()
        fn()
        print("  ok  %s (%.2fs)" % (fn.__name__, time.time() - t0))
    print("all field/focus UI tests passed (%d)" % len(fns))
