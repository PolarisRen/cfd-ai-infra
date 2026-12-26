"""Independent QA regression for workbench per-job focus metrics.

Scope: read-only verification of the focus sidecar / resolver / read-only API
annotations and the overview focus UI.  No business module is changed here and
no real data ledger is written: every write test targets a temporary root
below the system temporary directory and is removed afterwards.  The browser
scenario uses its own isolated loopback API on an ephemeral port and its own
headless Edge profile (never port 8765 and never the real data root).

Run:  .venv\\Scripts\\python.exe tests/test_job_focus.py
"""
from __future__ import annotations

import contextlib
import hashlib
import http.client
import io
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from cfdautopipe import job_focus as JF  # noqa: E402
from cfdautopipe import job_progress as JP  # noqa: E402
from cfdautopipe import workbench_api as W  # noqa: E402
import _ui_qa as TU  # noqa: E402

CLIENT = ROOT / "integrations" / "dsh" / "cfd-workbench-public" / "client.js"
QA_SCRATCH = Path(tempfile.gettempdir()) / "cfdautopipe_ui_watch_qa"
QA_TMP = QA_SCRATCH / "temp"
REAL_DATA = ROOT / "data"
REAL_FOCUS = Path(tempfile.gettempdir()) / "cfdautopipe_job_focus_never_real.json"

_ENV_KEYS = (
    "CFDAUTOPIPE_JOB_FOCUS_FILE", "CFDAUTOPIPE_JOB_FOCUS_PATH",
    "CFDAUTOPIPE_JOB_STORE_DIR", "CFDAUTOPIPE_DATA_ROOT",
    "CFDAUTOPIPE_ANS_RUNS_DIR",
)
_FOCUS_KEYS = (
    "schema_version", "registry_version", "configured", "source", "requested",
    "metrics_requested", "effective_metrics", "default", "default_metrics",
    "max_metrics", "note", "updated_at", "metrics",
)
_METRIC_KEYS = (
    "id", "label", "unit", "category", "availability", "timing", "available",
    "value", "source_stage", "stage_label", "iteration", "at", "source_field",
    "reason",
)


@contextlib.contextmanager
def _scratch_tmp(prefix: str):
    QA_TMP.mkdir(parents=True, exist_ok=True)
    td = Path(tempfile.mkdtemp(prefix=prefix, dir=str(QA_TMP)))
    try:
        yield td
    finally:
        shutil.rmtree(td, ignore_errors=True)


@contextlib.contextmanager
def _env_clean():
    with mock.patch.dict(os.environ, {}, clear=False):
        for key in _ENV_KEYS:
            os.environ.pop(key, None)
        yield


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _scratch_env(extra: dict | None = None) -> dict:
    env = dict(os.environ)
    for key in _ENV_KEYS + ("TEMP", "TMP", "TMPDIR"):
        env.pop(key, None)
    QA_TMP.mkdir(parents=True, exist_ok=True)
    env.update({"TEMP": str(QA_TMP), "TMP": str(QA_TMP), "TMPDIR": str(QA_TMP),
                "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    for key, val in (extra or {}).items():
        env[str(key)] = str(val)
    return env


def _run_cli(args, *, env_extra: dict | None = None, timeout: int = 30):
    return subprocess.run(
        [sys.executable, "-m", "cfdautopipe.job_focus", *args],
        cwd=str(ROOT), env=_scratch_env(env_extra), capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=timeout)


def _run_node_program(program, *, timeout=30):
    if not TU.NODE:
        raise AssertionError("node not available")
    with _scratch_tmp("node_") as td:
        script = td / "qa_focus_check.mjs"
        script.write_text(program, encoding="utf-8")
        proc = subprocess.run(
            [TU.NODE, str(script)], cwd=str(td), env=_scratch_env(),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout)
    assert proc.returncode == 0, (
        "node program failed (%s)\nSTDOUT:\n%s\nSTDERR:\n%s" % (
            proc.returncode, proc.stdout[-1200:], proc.stderr[-2500:]))
    return proc.stdout


def _call_main(args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = JF.main(list(args))
    return rc, out.getvalue(), err.getvalue()


def _iso_at(now, seconds_ago):
    return (now - timedelta(seconds=seconds_ago)).isoformat(timespec="seconds")


def _metrics_by_id(focus):
    return {m["id"]: m for m in focus["metrics"]}


def _focus_ids(focus):
    return [m["id"] for m in focus["metrics"]]


def _empty_cfg():
    return {"version": 1, "jobs": {}, "studies": {}, "trials": {}}


def _job_cfg(metrics, job_id="*"):
    cfg = _empty_cfg()
    cfg["jobs"][job_id] = {"metrics": list(metrics)}
    return cfg


def _fake_resolver(td: Path):
    r = JF._FocusResolver(data_root=td, store_dir=td / "store")
    arts = {}
    r._artifacts = lambda detail: arts.get(
        str(detail.get("job_id") or ""),
        {"meta": None, "run_dir": None, "snapshot": None, "result": None})
    return r, arts


def _resolve_job(resolver, job_id, *, status="completed", config=None,
                 reconstructed=False, metrics=None, **extra):
    job = {"job_id": job_id, "status": status, "study_id": "study_" + job_id,
           "case_id": "case_" + job_id, "study_title": "QA focus " + job_id}
    if reconstructed:
        job["reconstructed"] = True
    if metrics is not None:
        job["metrics"] = metrics
    job.update(extra)
    cfg = config if config is not None else _empty_cfg()
    if isinstance(cfg, dict) and "*" in (cfg.get("jobs") or {}):
        cfg = _empty_cfg()
        cfg["jobs"][job_id] = config["jobs"]["*"]
    return resolver.resolve(job, detail=job, config=cfg)


def _seed_running(store: Path, job_id: str, *, study_id: str | None = None,
                  title: str | None = None, meta_extra: dict | None = None):
    now = datetime.now(timezone.utc)
    meta = {
        "job_id": job_id,
        "study_id": study_id or ("study_" + job_id),
        "study_title": title or ("QA focus fixture " + job_id),
        "route": "B",
        "case_id": "case_" + job_id,
        "goal_summary": "Isolated synthetic QA focus fixture (not real compute)",
        "owner_label": "qa",
    }
    if meta_extra:
        meta.update(meta_extra)
    w = JP.ProgressWriter(store, meta=meta, clock=lambda: now - timedelta(seconds=1))
    assert not w.errors, w.errors
    iso = lambda s: _iso_at(now, s)
    w.job_created(status="queued", ts=iso(120))
    w.status_changed("running", ts=iso(119))
    w.stage_started("iterate", ts=iso(30))
    return w, iso, now


def _finish_job(w, iso, status, *, ts_ago=10, **kw):
    ts = iso(ts_ago)
    if status == "completed_with_warnings":
        w.warning("W_QA_DIAG", "QA diagnostic fixture warning", ts=iso(ts_ago + 1))
    elif status == "failed":
        w.warning("W_QA_FAIL", "QA failure fixture warning", ts=iso(ts_ago + 1))
    w.job_finished(status, ts=ts, **kw)


def _fingerprint_tree(root: Path):
    out = []
    if not root.exists():
        return [("<missing>", False, -1, -1, None)]
    for p in sorted(root.rglob("*")):
        st = p.stat()
        h = None
        if p.is_file() and st.st_size <= 2 * 1024 * 1024:
            h = hashlib.sha256(p.read_bytes()).hexdigest()
        out.append((p.relative_to(root).as_posix(), p.is_dir(), st.st_size,
                    st.st_mtime_ns, h))
    return out


def _file_state(path: Path):
    if not path.exists():
        return None
    st = path.stat()
    return (st.st_size, st.st_mtime_ns,
            hashlib.sha256(path.read_bytes()).hexdigest())


def _http_call(port, method, path, *, headers=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=20)
    try:
        hdrs = dict(headers or {})
        raw = None
        if body is not None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 1. Registry: 22 unique ids, fields, categories, units and source fields
# ---------------------------------------------------------------------------
def test_registry_contract_22_metrics():
    expected = [
        "lift", "drag", "side_force", "roll_moment", "pitch_moment", "yaw_moment",
        "CL", "CD", "Cx", "continuity", "energy", "x_velocity", "y_velocity",
        "z_velocity", "nut", "total_force_x", "total_force_y", "total_force_z",
        "lift_to_drag", "reattachment_length_ratio", "max_mach", "shock_position_xc",
    ]
    assert len(JF.METRIC_IDS) == len(JF.METRIC_REGISTRY) == len(JF.registry_rows()) == 22
    assert list(JF.METRIC_IDS) == expected
    assert len(set(expected)) == 22
    rows = JF.registry_rows()
    required_spec = ("id", "label_zh", "label_en", "unit", "category", "timing",
                     "source_field", "availability_zh", "availability_en",
                     "note_zh", "note_en")
    required_row = ("id", "label", "label_zh", "label_en", "unit", "category",
                    "timing", "availability", "source_field", "availability_zh",
                    "availability_en")
    for row in rows:
        assert row["id"] in expected
        for key in required_row:
            assert isinstance(row.get(key), str) and row[key].strip(), (row["id"], key)
        spec = JF.METRIC_REGISTRY[row["id"]]
        for key in required_spec:
            value = spec.get(key)
            if key in ("note_zh", "note_en"):
                assert value is None or (isinstance(value, str) and value.strip())
            else:
                assert isinstance(value, str) and value.strip(), (row["id"], key)
        assert row["label"] == spec["label_zh"] and row["availability"] == spec["timing"]
    categories = {}
    for mid, spec in JF.METRIC_REGISTRY.items():
        categories.setdefault(spec["category"], []).append(mid)
    assert set(categories["force"]) == {
        "lift", "drag", "side_force", "total_force_x", "total_force_y", "total_force_z"}
    assert set(categories["moment"]) == {"roll_moment", "pitch_moment", "yaw_moment"}
    assert set(categories["coefficient"]) == {
        "CL", "CD", "Cx", "lift_to_drag", "reattachment_length_ratio",
        "max_mach", "shock_position_xc"}
    assert set(categories["residual"]) == {
        "continuity", "energy", "x_velocity", "y_velocity", "z_velocity", "nut"}
    for mid in ("lift", "drag", "side_force", "total_force_x", "total_force_y", "total_force_z"):
        assert JF.METRIC_REGISTRY[mid]["unit"] == "N", mid
    for mid in ("roll_moment", "pitch_moment", "yaw_moment"):
        assert JF.METRIC_REGISTRY[mid]["unit"] == "N·m", mid
    for mid in ("CL", "CD", "Cx"):
        spec = JF.METRIC_REGISTRY[mid]
        assert spec["unit"] == "1" and spec["category"] == "coefficient", mid
    assert JF.METRIC_REGISTRY["CL"]["timing"] == "live_step_or_final_result"
    assert JF.METRIC_REGISTRY["CD"]["timing"] == "live_step_or_final_result"
    assert JF.METRIC_REGISTRY["Cx"]["timing"] == "final_result"
    for mid in ("continuity", "energy", "x_velocity", "y_velocity", "z_velocity", "nut"):
        assert JF.METRIC_REGISTRY[mid]["unit"] == "1", mid
    reg = JF.METRIC_REGISTRY
    assert reg["lift"]["timing"] == "final_result"
    assert reg["lift"]["source_field"] == "snapshot.forces.wind_N.lift"
    assert "wind_N.lift" in reg["lift"]["availability_zh"] or "风轴" in reg["lift"]["availability_zh"]
    assert "Fx" in reg["lift"]["note_zh"] or "X 向" in reg["lift"]["note_zh"]
    assert reg["drag"]["source_field"] == "snapshot.forces.wind_N.drag"
    assert reg["side_force"]["source_field"] == "snapshot.forces.wind_N.side"
    assert reg["Cx"]["timing"] == "final_result"
    assert "raw_forces.net['net-total-force-coeff'][0]" in reg["Cx"]["source_field"]
    assert reg["roll_moment"]["source_field"].startswith("moments.net_total_moment[0]")
    assert "snapshot.moments.body_Nm.Mx" in reg["roll_moment"]["source_field"]
    assert reg["pitch_moment"]["source_field"].startswith("moments.net_total_moment[1]")
    assert reg["yaw_moment"]["source_field"].startswith("moments.net_total_moment[2]")
    assert reg["total_force_x"]["source_field"].startswith("events.forces.net_total[0]")
    ld = reg["lift_to_drag"]
    assert ld["label_zh"] == "升阻比 L/D" and ld["label_en"] == "Lift-to-drag ratio"
    assert ld["unit"] == "1" and ld["category"] == "coefficient"
    assert ld["timing"] == "live_step_or_final_result"
    assert "CL/CD" in ld["source_field"]
    rl = reg["reattachment_length_ratio"]
    assert rl["label_zh"] == "再附着长度 RL/h"
    assert rl["label_en"] == "Reattachment length RL/h"
    assert rl["unit"] == "1" and rl["category"] == "coefficient"
    assert rl["timing"] == "final_result"
    assert "rl_from_tauw_probes" in rl["source_field"]
    mm = reg["max_mach"]
    assert mm["label_zh"] == "最大 Mach" and mm["label_en"] == "Maximum Mach"
    assert mm["unit"] == "1" and mm["category"] == "coefficient"
    assert mm["timing"] == "final_result"
    assert "focus_metrics.json:max_mach" in mm["source_field"]
    assert "field_mach_number.csv" in mm["source_field"]
    sp = reg["shock_position_xc"]
    assert sp["label_zh"] == "上表面激波位置 x/c"
    assert sp["label_en"] == "Upper-surface shock location x/c"
    assert sp["unit"] == "1" and sp["category"] == "coefficient"
    assert sp["timing"] == "final_result"
    assert "focus_metrics.json:shock_position_xc" in sp["source_field"]
    assert "shock_upper_from_Cp.x_over_c" in sp["source_field"]
    assert JF.validate_metrics(
        "max_mach,shock_position_xc,lift_to_drag,reattachment_length_ratio") == [
        "max_mach", "shock_position_xc", "lift_to_drag", "reattachment_length_ratio"]
    assert JF.validate_metrics(
        "lift_to_drag,reattachment_length_ratio,lift,CL") == [
        "lift_to_drag", "reattachment_length_ratio", "lift", "CL"]
    try:
        JF.validate_metrics(
            "lift_to_drag,reattachment_length_ratio,max_mach,shock_position_xc,CL")
        raise AssertionError("MAX_METRICS must remain 4")
    except JF.FocusConfigError:
        pass
    assert tuple(JF.DEFAULT_METRIC_IDS) == ("continuity", "total_force_x", "roll_moment")
    assert JF.MAX_METRICS == 4
    assert JF.FOCUS_SCHEMA_VERSION == "workbench.job_focus.v1"
    assert JF.FOCUS_CONFIG_VERSION == 1 and JF.FOCUS_FILENAME == "job_focus.json"


# ---------------------------------------------------------------------------
# 2. Ledger path precedence + atomic replace + fail-closed invalid ledger
# ---------------------------------------------------------------------------
def test_ledger_path_precedence_and_atomic_write():
    from cfdautopipe.paths import centralized_data_root
    with _scratch_tmp("ledger_") as td, _env_clean():
        root_a, root_b = td / "rootA", td / "rootB"
        cfg, env_file, env_path = td / "explicit.json", td / "env_file.json", td / "env_path.json"
        assert JF.focus_file_path(root_a) == root_a / "job_focus.json"
        assert JF.focus_file_path() == centralized_data_root(ROOT) / "job_focus.json"
        os.environ["CFDAUTOPIPE_JOB_FOCUS_PATH"] = str(env_path)
        assert JF.focus_file_path(root_a) == env_path
        os.environ["CFDAUTOPIPE_JOB_FOCUS_FILE"] = str(env_file)
        assert JF.focus_file_path(root_a) == env_file
        assert JF.focus_file_path(root_a, config_path=cfg) == cfg
        assert JF.focus_file_path(root_a, config_path="") == env_file
        assert JF.focus_file_path(root_b, env_override=False) == root_b / "job_focus.json"
        # API-style read precedence: env file beats <data_root>/job_focus.json.
        _write_json(env_file, {"version": 1, "jobs": {"j": {"metrics": ["lift"]}},
                               "studies": {}, "trials": {}})
        _write_json(root_a / "job_focus.json",
                    {"version": 1, "jobs": {"j": {"metrics": ["drag"]}},
                     "studies": {}, "trials": {}})
        assert JF.load_config(root_a)["jobs"]["j"]["metrics"] == ["lift"]
        assert JF.load_config(config_path=cfg)["jobs"] == {}
        assert JF.load_config(root_a, config_path=root_a / "job_focus.json")["jobs"]["j"]["metrics"] == ["drag"]
        # Explicit write target is not diverted by env and leaves other files intact.
        before_env = env_file.read_bytes()
        before_root = (root_a / "job_focus.json").read_bytes()
        res = JF.set_focus(["nut"], job_id="atomic_target", config_path=cfg,
                           now="2027-01-02T03:04:05Z")
        assert res["ok"] is True and res["config_path"] == str(cfg)
        raw = _read_json(cfg)
        assert raw == {"version": 1,
                       "jobs": {"atomic_target": {"metrics": ["nut"],
                                                  "updated_at": "2027-01-02T03:04:05Z"}},
                       "studies": {}, "trials": {}}
        assert env_file.read_bytes() == before_env
        assert (root_a / "job_focus.json").read_bytes() == before_root

    with _scratch_tmp("atomic_") as td, _env_clean():
        cfg = td / "job_focus.json"
        first = JF.set_focus(["lift"], job_id="job_a", config_path=cfg,
                             now="2026-01-01T00:00:00Z")
        assert first["ok"] is True
        cfg_before_b = cfg.read_bytes()
        seen = {}
        real_replace = os.replace

        def spy_replace(src, dst):
            seen["src"] = Path(src)
            seen["dst"] = Path(dst)
            seen["same_dir"] = seen["src"].parent == cfg.parent
            seen["src_exists"] = seen["src"].exists()
            seen["payload"] = _read_json(seen["src"])
            return real_replace(src, dst)

        with mock.patch.object(JF.os, "replace", side_effect=spy_replace):
            JF.set_focus(["drag", "drag", "lift"], job_id="job_b", note="  hello  ",
                         config_path=cfg, now="2026-01-02T00:00:00Z")
        assert seen["src_exists"] is True and seen["same_dir"] is True and seen["dst"] == cfg
        assert seen["src"].name.startswith(".job_focus.json.") and seen["src"].name.endswith(".tmp")
        assert seen["payload"]["jobs"]["job_b"]["metrics"] == ["drag", "lift"]
        assert seen["payload"]["jobs"]["job_b"]["note"] == "hello"
        final = _read_json(cfg)
        assert final["jobs"]["job_a"]["metrics"] == ["lift"]
        assert final["jobs"]["job_b"]["metrics"] == ["drag", "lift"]
        assert [p.name for p in td.iterdir() if p.name.endswith(".tmp")] == []
        # A failed replace leaves the previous valid ledger intact and cleans the temp file.
        good = cfg.read_bytes()
        with mock.patch.object(JF.os, "replace", side_effect=OSError("simulated replace failure")):
            try:
                JF.set_focus(["nut"], job_id="job_c", config_path=cfg)
                raise AssertionError("set_focus must propagate a failed atomic replace")
            except OSError:
                pass
        assert cfg.read_bytes() == good
        assert [p.name for p in td.iterdir() if p.name.endswith(".tmp")] == []
        # clear also uses temp+replace; a no-op clear idempotently rewrites nothing.
        clear_seen = {}

        def spy_clear(src, dst):
            clear_seen["src"] = Path(src)
            clear_seen["dst"] = Path(dst)
            return real_replace(src, dst)

        with mock.patch.object(JF.os, "replace", side_effect=spy_clear):
            cleared = JF.clear_focus(job_id="job_b", config_path=cfg)
        assert cleared["ok"] is True and cleared["removed"] is True
        assert clear_seen["dst"] == cfg and clear_seen["src"].parent == cfg.parent
        assert "job_b" not in _read_json(cfg)["jobs"]
        after_clear = cfg.read_bytes()
        noop = JF.clear_focus(job_id="job_b", config_path=cfg)
        assert noop["removed"] is False and cfg.read_bytes() == after_clear
        assert [p.name for p in td.iterdir() if p.name.endswith(".tmp")] == []
        # Tolerant reads never crash on bad ledgers; writes fail closed without overwriting.
        for bad_bytes in (b"{not json", b"[]", b'{"version": 2, "jobs": {}}'):
            bad = td / "bad_ledger.json"
            bad.write_bytes(bad_bytes)
            loaded = JF.load_config(config_path=bad)
            assert loaded == _empty_cfg(), bad_bytes
            for call in (
                lambda: JF.set_focus(["lift"], job_id="bad_job", config_path=bad),
                lambda: JF.clear_focus(job_id="bad_job", config_path=bad),
            ):
                try:
                    call()
                    raise AssertionError("write must refuse invalid ledger: %r" % (bad_bytes,))
                except JF.FocusConfigError:
                    pass
                assert bad.read_bytes() == bad_bytes
        missing = td / "never_created.json"
        assert JF.load_config(config_path=missing) == _empty_cfg()
        assert not missing.exists()
        assert JF.clear_focus(job_id="nope", config_path=missing)["removed"] is False
        assert not missing.exists()


# ---------------------------------------------------------------------------
# 3. CLI set/list/clear over job/study/trial selectors, repeat/override/idempotent
# ---------------------------------------------------------------------------
def test_cli_set_list_clear_selectors_precedence_and_persistence():
    with _scratch_tmp("cli_") as td, _env_clean():
        cfg = td / "state" / "focus.json"
        env_file = td / "env_focus.json"
        root_dir = td / "root_override"
        # Real subprocess invocation of ``python -m cfdautopipe.job_focus``.
        p = _run_cli(
            ["set", "--job-id", "job_a", "--metrics", "lift,roll_moment,lift",
             "--note", "note A", "--config", str(cfg)],
            env_extra={"CFDAUTOPIPE_JOB_FOCUS_FILE": str(env_file)})
        assert p.returncode == 0, p.stderr
        res = json.loads(p.stdout)
        assert res["ok"] is True and res["action"] == "set"
        assert res["target"] == {"type": "job_id", "id": "job_a"}
        assert res["entry"]["metrics"] == ["lift", "roll_moment"]
        assert res["config_path"] == str(cfg)
        assert not env_file.exists()
        on_disk = _read_json(cfg)
        assert set(on_disk) == {"version", "jobs", "studies", "trials"} and on_disk["version"] == 1
        assert on_disk["jobs"]["job_a"]["metrics"] == ["lift", "roll_moment"]
        assert on_disk["jobs"]["job_a"]["note"] == "note A"
        assert on_disk["jobs"]["job_a"]["updated_at"]
        p = _run_cli(["list", "--config", str(cfg)],
                     env_extra={"CFDAUTOPIPE_JOB_FOCUS_FILE": str(env_file)})
        assert p.returncode == 0, p.stderr
        assert json.loads(p.stdout) == on_disk
        # --config wins over env for study/trial writes too (future job selectors).
        rc, out, err = _call_main(
            ["set", "--study-id", "study_future", "--metrics", "drag,CL",
             "--note", "future study", "--config", str(cfg)])
        assert rc == 0 and err == ""
        assert json.loads(out)["target"] == {"type": "study_id", "id": "study_future"}
        rc, out, err = _call_main(
            ["set", "--trial-id", "trial_future", "--metrics", "nut",
             "--config", str(cfg)])
        assert rc == 0
        assert json.loads(out)["target"] == {"type": "trial_id", "id": "trial_future"}
        state = _read_json(cfg)
        assert state["studies"]["study_future"]["metrics"] == ["drag", "CL"]
        assert state["trials"]["trial_future"]["metrics"] == ["nut"]
        assert set(state["jobs"]) == {"job_a"}  # future selectors do not create jobs
        # CLI env override is honoured when no explicit --config/--data-root is given.
        with mock.patch.dict(os.environ, {"CFDAUTOPIPE_JOB_FOCUS_FILE": str(env_file)}, clear=False):
            rc, out, err = _call_main(
                ["set", "--study-id", "study_env", "--metrics", "energy"])
            assert rc == 0, err
            assert _read_json(env_file)["studies"]["study_env"]["metrics"] == ["energy"]
            # Explicit CLI --data-root is a deliberate override over the env alias.
            rc, out, err = _call_main(
                ["set", "--trial-id", "trial_root", "--metrics", "yaw_moment",
                 "--data-root", str(root_dir)])
            assert rc == 0, err
            rooted = _read_json(root_dir / "job_focus.json")
            assert rooted["trials"]["trial_root"]["metrics"] == ["yaw_moment"]
            assert "trial_root" not in _read_json(env_file)["trials"]
        # list on a missing ledger is tolerant (empty schema, rc 0, no file creation).
        missing = td / "missing_list.json"
        rc, out, err = _call_main(["list", "--config", str(missing)])
        assert rc == 0 and json.loads(out) == _empty_cfg() and not missing.exists()
        # Repeated set replaces (does not append) metrics/note; clear is idempotent.
        rc, out, err = _call_main(
            ["set", "--job-id", "job_a", "--metrics", "Cx,drag", "--note", "second",
             "--config", str(cfg)])
        assert rc == 0
        entry = _read_json(cfg)["jobs"]["job_a"]
        assert entry["metrics"] == ["Cx", "drag"] and entry["note"] == "second"
        p = _run_cli(["clear", "--job-id", "job_a", "--config", str(cfg)])
        assert p.returncode == 0, p.stderr
        cleared = json.loads(p.stdout)
        assert cleared["ok"] is True and cleared["action"] == "clear" and cleared["removed"] is True
        after_clear = _read_json(cfg)
        assert "job_a" not in after_clear["jobs"]
        assert after_clear["studies"]["study_future"]["metrics"] == ["drag", "CL"]
        assert after_clear["trials"]["trial_future"]["metrics"] == ["nut"]
        before_second = cfg.read_bytes()
        p = _run_cli(["clear", "--job-id", "job_a", "--config", str(cfg)])
        assert p.returncode == 0 and json.loads(p.stdout)["removed"] is False
        assert cfg.read_bytes() == before_second
        # Clearing absent selectors in an absent ledger writes nothing and succeeds.
        rc, out, err = _call_main(
            ["clear", "--study-id", "unknown_study", "--config", str(td / "no_file.json")])
        assert rc == 0 and json.loads(out)["removed"] is False
        assert not (td / "no_file.json").exists()


# ---------------------------------------------------------------------------
# 4. CLI validation: bad metrics/note/selector & corrupt ledger never writes
# ---------------------------------------------------------------------------
def test_cli_validation_rejects_bad_inputs_without_writing():
    with _scratch_tmp("invalid_") as td, _env_clean():
        cfg = td / "job_focus.json"
        bad_cases = [
            ["set", "--job-id", "badjob", "--metrics", ""],
            ["set", "--job-id", "badjob", "--metrics", ","],
            ["set", "--job-id", "badjob", "--metrics", "lift,no_such_metric"],
            ["set", "--job-id", "badjob", "--metrics", "lift,drag,roll_moment,CL,CD"],
            ["set", "--job-id", "badjob"],
            ["set", "--metrics", "lift"],
            ["set", "--job-id", "badjob", "--study-id", "s", "--metrics", "lift"],
            ["set", "--study-id", "s", "--trial-id", "t", "--metrics", "lift"],
            ["set", "--job-id", "../evil", "--metrics", "lift"],
            ["set", "--job-id", "..\\evil", "--metrics", "lift"],
            ["set", "--job-id", "bad job", "--metrics", "lift"],
            ["set", "--job-id", ".hidden", "--metrics", "lift"],
            ["set", "--job-id", "a" * 81, "--metrics", "lift"],
            ["set", "--job-id", "badjob", "--metrics", "lift", "--note", "x" * 501],
            ["set", "--job-id", "badjob", "--metrics", "lift", "--note", "bad\ncontrol"],
            ["set", "--study-id", "   ", "--metrics", "lift"],
            ["set", "--trial-id", "bad\tid", "--metrics", "lift"],
            ["set", "--study-id", "s" * 201, "--metrics", "lift"],
        ]
        for args in bad_cases:
            rc, out, err = _call_main(args + ["--config", str(cfg)])
            assert rc != 0, (args, rc, out, err)
            assert not cfg.exists(), args
        # Direct validator semantics: dedupe preserving order, 4 distinct allowed,
        # >4 distinct / empty / unknown / non-string rejected.
        assert JF.validate_metrics("CL,lift,CL,drag,lift") == ["CL", "lift", "drag"]
        assert JF.validate_metrics(["lift,lift", "drag", "CL,CL", "nut"]) == [
            "lift", "drag", "CL", "nut"]
        for bad in (None, "", ",", "lift,bogus", "lift,drag,CL,nut,energy",
                    ["lift", 3], 5, {"lift": True}):
            try:
                JF.validate_metrics(bad)
                raise AssertionError("validate_metrics accepted %r" % (bad,))
            except JF.FocusConfigError:
                pass
        # Duplicates inside four distinct ids are accepted and stored once in order.
        rc, out, err = _call_main(
            ["set", "--job-id", "dedupe_job", "--metrics", "lift,lift,drag,drag,CL,CL,nut",
             "--config", str(cfg)])
        assert rc == 0, err
        assert _read_json(cfg)["jobs"]["dedupe_job"]["metrics"] == ["lift", "drag", "CL", "nut"]
        # Bad JSON and wrong-shape ledgers: list tolerant rc 0; set/clear fail closed.
        for bad_bytes in (b"{bad", b"[]", b'{"version": 99, "jobs": {}}'):
            bad_cfg = td / "bad_cli.json"
            bad_cfg.write_bytes(bad_bytes)
            rc, out, err = _call_main(["list", "--config", str(bad_cfg)])
            assert rc == 0 and json.loads(out) == _empty_cfg(), bad_bytes
            rc, out, err = _call_main(
                ["set", "--job-id", "badledger", "--metrics", "lift", "--config", str(bad_cfg)])
            assert rc == 2 and "job_focus error" in err, (bad_bytes, rc, out, err)
            assert bad_cfg.read_bytes() == bad_bytes
            rc, out, err = _call_main(["clear", "--job-id", "badledger", "--config", str(bad_cfg)])
            assert rc == 2 and bad_cfg.read_bytes() == bad_bytes
        # Tolerant read: unknown ids ignored, duplicates deduped, order kept, capped at 4.
        tolerant = td / "tolerant.json"
        _write_json(tolerant, {
            "version": 1, "studies": {}, "trials": {},
            "jobs": {
                "mixed": {"metrics": ["bogus", "lift", "lift", "drag", "CL", "nut", "energy"]},
                "all_bad": {"metrics": ["bogus", "nope"]},
                "list_form": ["continuity", "Cx", "continuity"],
            }})
        loaded = JF.load_config(config_path=tolerant)
        assert loaded["jobs"]["mixed"]["metrics"] == ["lift", "drag", "CL", "nut"]
        assert "all_bad" not in loaded["jobs"]
        assert loaded["jobs"]["list_form"]["metrics"] == ["continuity", "Cx"]


# ---------------------------------------------------------------------------
# 5. Extraction honesty: lift/side/normalized force, moments, Cx, missing values
# ---------------------------------------------------------------------------
def test_extraction_lift_side_and_normalized_force_boundaries():
    with _scratch_tmp("lift_") as td:
        r, arts = _fake_resolver(td)
        cfg = _job_cfg(["lift", "drag", "side_force", "total_force_x"])

        # (a) Body force exists, wind-axis lift does not: never substitute Fx/Fy/Fz.
        arts["j1"] = {"meta": None, "run_dir": None, "result": None,
                      "snapshot": {"forces": {"body_N": {"Fx": 123.0, "Fy": 456.0, "Fz": 789.0},
                                              "forces_complete": True}}}
        f = _resolve_job(r, "j1", config=cfg)
        m = _metrics_by_id(f)
        assert f["configured"] is True and f["source"] == "job"
        assert f["effective_metrics"] == ["lift", "drag", "side_force", "total_force_x"]
        for mid in ("lift", "drag"):
            assert m[mid]["available"] is False and m[mid]["value"] is None
            assert m[mid]["reason"] == "not_reported"
        assert m["side_force"]["available"] is False and m["side_force"]["value"] is None
        assert m["side_force"]["reason"] == "not_applicable"
        assert m["side_force"]["stage_label"] == "不适用（缺失）"
        assert m["total_force_x"]["available"] is True and m["total_force_x"]["value"] == 123.0
        assert m["total_force_x"]["value"] != m["lift"]["value"]
        assert m["lift"]["value"] != 123.0 and m["lift"]["value"] != 456.0
        assert "body_N.Fx" in m["total_force_x"]["source_field"]
        assert m["total_force_x"]["source_stage"] == "final_result"
        assert m["total_force_x"]["stage_label"] == "最终结果·仅终态"

        # (b) Final snapshot wind_N is authoritative; side null is explicit N/A.
        arts["j2"] = {"meta": None, "run_dir": None, "result": None,
                      "snapshot": {"forces": {
                          "body_N": {"Fx": 999.0, "Fy": 999.0, "Fz": 999.0},
                          "wind_N": {"drag": 12.5, "lift": 55.5, "side": None},
                          "forces_complete": True}}}
        f = _resolve_job(r, "j2", config=cfg)
        m = _metrics_by_id(f)
        assert m["lift"]["available"] is True and m["lift"]["value"] == 55.5
        assert m["lift"]["source_field"] == "snapshot.forces.wind_N.lift"
        assert m["lift"]["source_stage"] == "final_result"
        assert m["lift"]["stage_label"] == "最终结果·仅终态"
        assert m["lift"]["unit"] == "N" and m["lift"]["timing"] == "final_result"
        assert m["drag"]["available"] is True and m["drag"]["value"] == 12.5
        assert m["drag"]["source_field"] == "snapshot.forces.wind_N.drag"
        assert m["side_force"]["available"] is False and m["side_force"]["value"] is None
        assert m["side_force"]["reason"] == "not_applicable"
        assert m["side_force"]["stage_label"] == "不适用（缺失）"
        assert m["total_force_x"]["value"] == 999.0  # raw body component, not lift/drag
        assert m["total_force_x"]["value"] != m["lift"]["value"]

        # (c)/(d) Normalized result net_total x flow_direction is accepted only when
        # forces_complete is true; the projection rotates drag/lift consistently.
        arts["j3"] = {"meta": None, "run_dir": None, "snapshot": None,
                      "result": {"forces": {"forces_complete": True,
                                            "net_total": [3.0, 4.0, 0.0],
                                            "flow_direction": [1.0, 0.0, 0.0]}}}
        m = _metrics_by_id(_resolve_job(r, "j3", config=cfg))
        assert m["drag"]["available"] is True and m["drag"]["value"] == 3.0
        assert m["lift"]["available"] is True and m["lift"]["value"] == 4.0
        assert m["side_force"]["available"] is False
        assert m["total_force_x"]["value"] == 3.0 and m["total_force_x"]["value"] != m["lift"]["value"]
        assert "normalized net_total" in m["lift"]["source_field"]
        assert "flow_direction" in m["lift"]["source_field"]
        assert m["lift"]["source_stage"] == "final_result"
        arts["j3b"] = {"meta": None, "run_dir": None, "snapshot": None,
                       "result": {"forces": {"forces_complete": True,
                                             "net_total": [3.0, 4.0, 0.0],
                                             "flow_direction": [0.0, 1.0, 0.0]}}}
        m = _metrics_by_id(_resolve_job(r, "j3b", config=cfg))
        assert m["drag"]["value"] == 4.0 and m["lift"]["value"] == -3.0
        for jid, bad_forces in (
            ("j4", {"forces_complete": False, "net_total": [3.0, 4.0, 0.0],
                    "flow_direction": [1.0, 0.0, 0.0]}),
            ("j4b", {"forces_complete": False,
                     "wind_N": {"drag": 12.5, "lift": 55.5, "side": 1.0}}),
        ):
            if jid == "j4":
                arts[jid] = {"meta": None, "run_dir": None, "snapshot": None,
                             "result": {"forces": bad_forces}}
            else:
                arts[jid] = {"meta": None, "run_dir": None, "snapshot": {"forces": bad_forces},
                             "result": None}
            m = _metrics_by_id(_resolve_job(r, jid, config=cfg))
            assert m["lift"]["available"] is False and m["lift"]["value"] is None, jid
            assert m["drag"]["available"] is False and m["drag"]["value"] is None, jid
            assert m["total_force_x"]["available"] is False and m["total_force_x"]["value"] is None, jid

        # (e) Running job with real body/latest force events but no wind_N: lift and
        # drag wait for final result; total_force_x is live.  CL/CD remain live by contract.
        running_metrics = {
            "forces": {
                "net": {"net_total": {"x": 100.0, "y": 410.5, "z": -320.25},
                        "CL": 0.42, "CD": 0.081, "forces_complete": True},
                "samples": [{"i": 1, "at": "2026-12-20T00:00:01Z",
                             "values": {"net_total": {"x": 100.0, "y": 410.5, "z": -320.25},
                                        "CL": 0.42, "CD": 0.081}}],
            },
            "moments": {},
            "residuals": {},
        }
        f = _resolve_job(r, "j5", status="running", config=cfg, metrics=running_metrics)
        m = _metrics_by_id(f)
        for mid in ("lift", "drag", "side_force"):
            assert m[mid]["available"] is False and m[mid]["value"] is None, mid
            assert m[mid]["reason"] == "awaiting_final_result", mid
            assert m[mid]["stage_label"] == "等待最终结果", mid
        assert m["total_force_x"]["available"] is True and m["total_force_x"]["value"] == 100.0
        assert m["total_force_x"]["source_stage"] == "live_step"
        assert m["total_force_x"]["stage_label"] == "第 1 步实时"
        assert m["total_force_x"]["iteration"] == 1
        # Real per-step wind_N event is the only way lift/drag become live.
        live_wind_metrics = {
            "forces": {
                "net": {"net_total": {"x": 100.0, "y": 410.5, "z": -320.25},
                        "CL": 0.42, "CD": 0.081},
                "samples": [{"i": 1, "at": "2026-12-20T00:00:01Z",
                             "values": {"net_total": {"x": 100.0, "y": 410.5, "z": -320.25},
                                        "CL": 0.42, "CD": 0.081,
                                        "wind_N": {"lift": 12.5, "drag": 2.0, "side": None}}}],
            },
            "moments": {}, "residuals": {},
        }
        f = _resolve_job(r, "j6", status="running", config=cfg, metrics=live_wind_metrics)
        m = _metrics_by_id(f)
        assert m["lift"]["available"] is True and m["lift"]["value"] == 12.5
        assert m["lift"]["source_stage"] == "live_step" and m["lift"]["iteration"] == 1
        assert m["lift"]["stage_label"] == "第 1 步实时"
        assert "wind_N.lift" in m["lift"]["source_field"]
        assert m["drag"]["available"] is True and m["drag"]["value"] == 2.0
        assert m["side_force"]["available"] is False and m["side_force"]["value"] is None
        assert m["side_force"]["value"] != -320.25
        # CL/CD live from event samples remain allowed.
        m = _metrics_by_id(_resolve_job(r, "j6", status="running", config=_job_cfg(["CL", "CD"]),
                                        metrics=live_wind_metrics))
        assert m["CL"]["available"] is True and m["CL"]["value"] == 0.42
        assert m["CD"]["available"] is True and m["CD"]["value"] == 0.081
        assert m["CL"]["source_stage"] == "live_step" and m["CL"]["iteration"] == 1
        json.dumps(f, allow_nan=False)


def test_extraction_moments_coefficients_zero_and_non_numeric_values():
    with _scratch_tmp("moments_") as td:
        r, arts = _fake_resolver(td)
        # Moments come from body_Nm / net_total_moment vectors, never the coefficient vector.
        arts["j1"] = {"meta": None, "run_dir": None, "snapshot": {
            "moments": {"body_Nm": {"Mx": 7.6, "My": 1.5, "Mz": 1.4},
                        "net_total_moment_coeff": [0.535, 0.083, 0.078],
                        "coefficient_vector_solver_reported": [0.535, 0.083, 0.078],
                        "moments_complete": True},
            "coefficients": {"CL": 0.42, "CD": 0.081, "CM": 9.9}, "forces": {}},
            "result": {"raw_forces": {"net": {"net-total-force-coeff": [0.036, 0.42, -0.0175]}},
                       "forces": {"CL": 0.42, "CD": 0.081}}}
        cfg = _job_cfg(["roll_moment", "pitch_moment", "yaw_moment", "CL"])
        m = _metrics_by_id(_resolve_job(r, "j1", config=cfg))
        assert [m[k]["value"] for k in ("roll_moment", "pitch_moment", "yaw_moment")] == [7.6, 1.5, 1.4]
        for mid, field in (("roll_moment", "Mx"), ("pitch_moment", "My"), ("yaw_moment", "Mz")):
            assert m[mid]["unit"] == "N·m" and m[mid]["category"] == "moment"
            assert m[mid]["source_stage"] == "final_result"
            assert m[mid]["stage_label"] == "最终结果·仅终态"
            assert m[mid]["source_field"] == "snapshot.moments.body_Nm." + field
            assert m[mid]["value"] not in (0.535, 0.083, 0.078)
        assert m["CL"]["available"] is True and m["CL"]["value"] == 0.42
        assert m["CL"]["unit"] == "1"
        # Coefficient-only moment payloads are not silently shown as N·m moments.
        arts["j2"] = {"meta": None, "run_dir": None, "result": None, "snapshot": {
            "moments": {"coefficients": {"Cl": 0.5, "Cm": 0.2, "Cn": 0.1},
                        "net_total_moment_coeff": [0.5, 0.2, 0.1]},
            "coefficients": {"CL": 0.4, "CD": 0.1}}}
        m = _metrics_by_id(_resolve_job(r, "j2", config=_job_cfg(
            ["roll_moment", "pitch_moment", "yaw_moment", "CD"])))
        for mid in ("roll_moment", "pitch_moment", "yaw_moment"):
            assert m[mid]["available"] is False and m[mid]["value"] is None, mid
            assert m[mid]["value"] not in (0.5, 0.2, 0.1)
        assert m["CD"]["available"] is True and m["CD"]["value"] == 0.1
        # Legitimate numeric zero is available zero, not missing.
        arts["j3"] = {"meta": None, "run_dir": None, "result": {
            "raw_forces": {"net": {"net-total-force-coeff": [0.0, 0.0, 0.0]}},
            "forces": {"CL": 0.0, "CD": 0.0}}, "snapshot": {
            "forces": {"body_N": {"Fx": 0.0, "Fy": 0.0, "Fz": 0.0},
                       "wind_N": {"drag": 0.0, "lift": 0.0, "side": 0.0}, "forces_complete": True},
            "moments": {"body_Nm": {"Mx": 0.0, "My": 0.0, "Mz": 0.0}, "moments_complete": True},
            "coefficients": {"CL": 0.0, "CD": 0.0}}}
        m = _metrics_by_id(_resolve_job(r, "j3", config=_job_cfg(
            ["lift", "drag", "total_force_x", "roll_moment"])))
        for mid in ("lift", "drag", "total_force_x", "roll_moment"):
            assert m[mid]["available"] is True and m[mid]["value"] == 0.0, mid
        m = _metrics_by_id(_resolve_job(r, "j3", config=_job_cfg(["CL", "CD", "Cx", "nut"])))
        for mid in ("CL", "CD", "Cx"):
            assert m[mid]["available"] is True and m[mid]["value"] == 0.0, mid
        assert m["nut"]["available"] is False and m["nut"]["value"] is None
        # Non-finite / non-numeric / None / bool values never collapse to zero.
        bad_vec = {"Fx": float("nan"), "Fy": "not-a-number", "Fz": None}
        arts["j4"] = {"meta": None, "run_dir": None, "result": {
            "raw_forces": {"net": {"net-total-force-coeff": ["bad", float("nan"), None]}},
            "forces": {"CL": "NaN", "CD": "oops"}}, "snapshot": {
            "forces": {"body_N": bad_vec, "wind_N": {"lift": float("nan"), "drag": "oops",
                                                    "side": None}},
            "moments": {"body_Nm": {"Mx": float("inf"), "My": "oops", "Mz": None}},
            "coefficients": {"CL": "NaN", "CD": "oops"}}}
        for metrics in (["lift", "drag", "side_force", "total_force_x"],
                        ["roll_moment", "pitch_moment", "yaw_moment", "CL"],
                        ["CD", "Cx", "nut", "continuity"]):
            f = _resolve_job(r, "j4", config=_job_cfg(metrics))
            for metric in f["metrics"]:
                assert metric["available"] is False, metric
                assert metric["value"] is None, metric
                assert metric["value"] != 0 and metric["value"] != 0.0
            json.dumps(f, allow_nan=False)
        # Direct primitive boundaries.
        assert [JF._finite(v) for v in (None, True, False, "abc", "", float("nan"),
                                        float("inf"), float("-inf"), {}, [])] == [None] * 10
        assert JF._finite(0) == 0.0 and JF._finite(1.25) == 1.25 and JF._finite("0") == 0.0
        for bad in (None, "abc", [1, None, 3], [1, "abc", 3], [1, float("nan"), 3],
                    {"Fx": 1, "Fy": None, "Fz": 3}, {"x": "NaN", "y": 1, "z": 2}):
            assert JF._vec3(bad) is None, bad
        assert JF._vec3([0, 0, 0]) == [0.0, 0.0, 0.0]
        assert JF._vec3({"Fx": 0, "Fy": 0, "Fz": 0}) == [0.0, 0.0, 0.0]
        assert JF._wind_from_normalized({"forces_complete": True, "net_total": [1, 2, 3],
                                         "flow_direction": [0, 0]}) is None
        assert JF._wind_from_normalized({"forces_complete": True, "net_total": [1, 2, 3],
                                         "flow_direction": ["x", 0]}) is None
        assert JF._wind_from_normalized({"forces_complete": False, "net_total": [1, 2, 3],
                                         "flow_direction": [1, 0]}) is None
        # Raw target construction is exact for Cx downstream checks.
        assert JF._cx_from_result({"raw_forces": {"net": {
            "net-total-force-coeff": [0.036, 0.021, -0.017]}}}) == (
                0.036, "result.raw_forces.net['net-total-force-coeff'][0]")


def test_cx_is_final_raw_only_and_never_live_from_events():
    with _scratch_tmp("cx_") as td:
        r, arts = _fake_resolver(td)
        # Terminal job with a genuine raw report: Cx is its first raw force coefficient,
        # never CD/CL and never a decoy forces.Cx when raw_forces is present.
        arts["done"] = {"meta": None, "run_dir": None, "snapshot": {
            "coefficients": {"CL": 0.42, "CD": 0.081}},
            "result": {
                "raw_forces": {"net": {"net-total-force-coeff": [0.036, 0.42, -0.0175]}},
                "forces": {"CL": 0.42, "CD": 0.081, "Cx": 0.999},
                "coefficients": {"Cx": 0.888}}}
        m = _metrics_by_id(_resolve_job(r, "done", config=_job_cfg(["Cx", "CD", "CL", "drag"])))
        cx = m["Cx"]
        assert cx["available"] is True and cx["value"] == 0.036, cx
        assert cx["unit"] == "1" and cx["unit"] != "N"
        assert cx["source_stage"] == "final_result"
        assert cx["stage_label"] == "最终结果·仅终态"
        assert "raw_forces" in cx["source_field"] and "net-total-force-coeff" in cx["source_field"]
        assert cx["value"] != 0.999 and cx["value"] != 0.888 and cx["value"] != 0.081
        assert m["CD"]["value"] == 0.081 and m["CL"]["value"] == 0.42
        json.dumps(m, allow_nan=False)

        # Running job carrying Cx in real progress events: contract says Cx is final-only,
        # so it must wait for the final result instead of being shown live.
        event_metrics = {
            "forces": {
                "net": {"net_total": {"x": 48000.0, "y": 410.5, "z": -320.25},
                        "CL": 0.42, "CD": 0.081, "Cx": 0.036, "forces_complete": True},
                "samples": [{"i": 2, "at": "2026-12-20T00:00:02Z",
                             "values": {"net_total": {"x": 48000.0, "y": 410.5, "z": -320.25},
                                        "CL": 0.42, "CD": 0.081, "Cx": 0.036}}],
            },
            "moments": {}, "residuals": {},
        }
        f = _resolve_job(r, "running_cx", status="running", config=_job_cfg(["Cx"]),
                         metrics=event_metrics)
        cx = _metrics_by_id(f)["Cx"]
        assert cx["available"] is False, cx
        assert cx["value"] is None, cx
        assert cx["stage_label"] == "等待最终结果", cx
        assert cx["reason"] == "awaiting_final_result", cx
        assert cx["source_stage"] == "none", cx
        # The same running job still exposes CL/CD live from its samples.
        cd = _metrics_by_id(_resolve_job(r, "running_cx", status="running",
                                         config=_job_cfg(["CL", "CD"]), metrics=event_metrics))
        assert cd["CL"]["available"] is True and cd["CL"]["value"] == 0.42
        assert cd["CD"]["available"] is True and cd["CD"]["value"] == 0.081

        # Terminal job without any final raw report: event Cx must not leak as a final value.
        f = _resolve_job(r, "done_no_raw", status="completed", config=_job_cfg(["Cx"]),
                         metrics=event_metrics)
        cx = _metrics_by_id(f)["Cx"]
        assert cx["available"] is False, cx
        assert cx["value"] is None, cx
        assert cx["source_stage"] == "none", cx
        assert cx["stage_label"] in ("未上报", "不适用（缺失）"), cx
        assert cx["reason"] in ("not_reported", "not_applicable"), cx

        # Terminal result with only result.forces.Cx (no raw_forces) is also not the
        # contracted raw-report source; it must not be substituted for the raw coefficient.
        arts["forces_cx_only"] = {"meta": None, "run_dir": None, "snapshot": None,
                                  "result": {"forces": {"Cx": 0.777, "CD": 0.081}}}
        cx = _metrics_by_id(_resolve_job(r, "forces_cx_only", config=_job_cfg(["Cx"])))["Cx"]
        assert cx["available"] is False and cx["value"] is None, cx


def test_reattachment_length_ratio_uses_last_real_bull_probe():
    with _scratch_tmp("rlh_") as td, _env_clean():
        r, arts = _fake_resolver(td)
        cfg = _job_cfg(["reattachment_length_ratio", "lift_to_drag"])
        # Bull medium_r3 real result.json shape/value (probe list + real CL/CD).
        bull_result = {
            "success": True, "status": "completed",
            "qoi_stable": True,
            "rl_from_tauw_probes": [
                3.247057609175002, 5.477585366123004, 6.18712520667877,
                6.2919847374046896, 6.300058154623024, 6.299032330870066,
                6.298893004880832, 6.2988823407736065],
            "CL": 0.7040060676263277, "CD": 0.01327029244618552,
        }
        arts["bull"] = {"meta": None, "run_dir": None, "snapshot": None,
                        "result": bull_result}
        m = _metrics_by_id(_resolve_job(r, "bull", config=cfg))
        rlh = m["reattachment_length_ratio"]
        assert rlh["available"] is True
        assert rlh["value"] == 6.2988823407736065
        assert rlh["value"] == bull_result["rl_from_tauw_probes"][-1]
        assert rlh["value"] not in bull_result["rl_from_tauw_probes"][:-1]
        assert rlh["unit"] == "1" and rlh["category"] == "coefficient"
        assert rlh["source_stage"] == "final_result"
        assert rlh["stage_label"] == "最终结果·仅终态"
        assert rlh["iteration"] is None and rlh["reason"] is None
        assert "rl_from_tauw_probes" in rlh["source_field"]
        assert "[-1]" in rlh["source_field"]
        ld = m["lift_to_drag"]
        assert ld["available"] is True
        assert ld["value"] == 0.7040060676263277 / 0.01327029244618552
        assert ld["source_stage"] == "final_result" and ld["reason"] is None
        assert "CL/CD" in ld["source_field"]
        assert "result.CL" in ld["source_field"] and "result.CD" in ld["source_field"]
        json.dumps(m, allow_nan=False)

        # qoi_stable is result metadata, not the value source: a real probe list
        # remains available with the same last value even when qoi_stable is false.
        arts["bull_unstable"] = {"meta": None, "run_dir": None, "snapshot": None,
                                 "result": {"qoi_stable": False,
                                            "rl_from_tauw_probes": [1.0, 2.5]}}
        m = _metrics_by_id(_resolve_job(r, "bull_unstable", config=_job_cfg(
            ["reattachment_length_ratio"])))
        assert m["reattachment_length_ratio"]["available"] is True
        assert m["reattachment_length_ratio"]["value"] == 2.5
        # A terminal failed run that still recorded real probes exposes them.
        arts["bull_failed"] = {"meta": None, "run_dir": None, "snapshot": None,
                               "result": {"success": False, "status": "failed",
                                          "rl_from_tauw_probes": [0.2, 0.21303036323346175]}}
        m = _metrics_by_id(_resolve_job(r, "bull_failed", status="failed",
                                        config=_job_cfg(["reattachment_length_ratio"])))
        assert m["reattachment_length_ratio"]["available"] is True
        assert m["reattachment_length_ratio"]["value"] == 0.21303036323346175

        # Historical/missing cases are explicitly unavailable, never 0 or a
        # value borrowed from an earlier probe or another field.
        for jid, result, reconstructed in (
            ("no_result", None, False),
            ("no_field", {"success": True, "CL": 1.0, "CD": 0.2}, False),
            ("empty_list", {"rl_from_tauw_probes": []}, False),
            ("null_last", {"rl_from_tauw_probes": [3.0, None]}, False),
            ("text_last", {"rl_from_tauw_probes": [3.0, "oops"]}, False),
            ("nan_last", {"rl_from_tauw_probes": [3.0, float("nan")]}, False),
            ("recon_missing", {}, True),
        ):
            arts[jid] = {"meta": None, "run_dir": None, "snapshot": None,
                         "result": result}
            metric = _metrics_by_id(_resolve_job(
                r, jid, config=_job_cfg(["reattachment_length_ratio"]),
                reconstructed=reconstructed))["reattachment_length_ratio"]
            assert metric["available"] is False, (jid, metric)
            assert metric["value"] is None, (jid, metric)
            assert metric["source_stage"] == "none", (jid, metric)
            assert metric["reason"] == "not_reported", (jid, metric)
            assert metric["stage_label"] == "未上报", (jid, metric)
            json.dumps(metric, allow_nan=False)

        # Active job: final-only RL/h waits for the terminal result even if a
        # partially written/final-looking file is already discoverable.
        arts["running_bull"] = {"meta": None, "run_dir": None, "snapshot": None,
                                "result": {"rl_from_tauw_probes": [1.0, 7.0]}}
        rlh = _metrics_by_id(_resolve_job(
            r, "running_bull", status="running",
            config=_job_cfg(["reattachment_length_ratio"])))["reattachment_length_ratio"]
        assert rlh["available"] is False and rlh["value"] is None
        assert rlh["reason"] == "awaiting_final_result"
        assert rlh["stage_label"] == "等待最终结果"


def test_lift_to_drag_derived_from_real_cl_cd_with_priority_and_zero_cd_unavailable():
    with _scratch_tmp("ld_") as td, _env_clean():
        r, arts = _fake_resolver(td)
        cfg = _job_cfg(["lift_to_drag"])
        events = {
            "forces": {
                "net": {"CL": 9.0, "CD": 0.1, "step": 3},
                "samples": [{"i": 3, "at": "2026-12-26T00:00:03Z",
                             "values": {"CL": 9.0, "CD": 0.1}}],
            },
            "moments": {}, "residuals": {},
        }
        # Terminal final artifact wins over newer-looking event decoys.
        for jid, result, expected, src in (
            ("final_top", {"CL": 2.0, "CD": 0.5}, 4.0, "result."),
            ("final_forces", {"forces": {"CL": 1.2, "CD": 0.04}}, 30.0, "result.forces"),
            ("final_lower", {"forces": {"cl": 1.2, "cd": 0.04}}, 30.0, "result.forces"),
            ("final_final_forces", {"final_forces": {"cl": 1.2, "cd": 0.04}},
             30.0, "result.final_forces"),
        ):
            arts[jid] = {"meta": None, "run_dir": None, "snapshot": None,
                         "result": result}
            metric = _metrics_by_id(_resolve_job(
                r, jid, config=cfg, metrics=events))["lift_to_drag"]
            assert metric["available"] is True, (jid, metric)
            assert metric["value"] == expected, (jid, metric)
            assert metric["source_stage"] == "final_result", (jid, metric)
            assert metric["stage_label"] == "最终结果·仅终态", (jid, metric)
            assert metric["iteration"] is None and metric["reason"] is None, (jid, metric)
            assert "CL/CD" in metric["source_field"] and src in metric["source_field"], (jid, metric)

        # Snapshot coefficients are also a final artifact source.
        arts["final_snapshot"] = {
            "meta": None, "run_dir": None, "result": None,
            "snapshot": {"coefficients": {"CL": 0.8, "CD": 0.02}}}
        metric = _metrics_by_id(_resolve_job(
            r, "final_snapshot", config=cfg, metrics=events))["lift_to_drag"]
        assert metric["available"] is True and metric["value"] == 40.0
        assert "snapshot.coefficients.CL" in metric["source_field"]
        assert "snapshot.coefficients.CD" in metric["source_field"]

        # Active job uses real CL/CD events, including the real per-step label.
        arts["running"] = {"meta": None, "run_dir": None, "snapshot": None, "result": None}
        metric = _metrics_by_id(_resolve_job(
            r, "running", status="running", config=cfg, metrics=events))["lift_to_drag"]
        assert metric["available"] is True and metric["value"] == 90.0
        assert metric["source_stage"] == "live_step"
        assert metric["stage_label"] == "第 3 步实时"
        assert metric["iteration"] == 3 and metric["reason"] is None
        assert "metrics.forces" in metric["source_field"]

        # Terminal without any final artifact can still use real event CL/CD
        # (same priority fallback as CL/CD), never an invented value.
        metric = _metrics_by_id(_resolve_job(
            r, "running", status="completed", config=cfg, metrics=events))["lift_to_drag"]
        assert metric["available"] is True and metric["value"] == 90.0

        # Active without events/final artifact waits for the final result.
        arts["active_empty"] = {"meta": None, "run_dir": None, "snapshot": None, "result": None}
        metric = _metrics_by_id(_resolve_job(
            r, "active_empty", status="running", config=cfg))["lift_to_drag"]
        assert metric["available"] is False and metric["value"] is None
        assert metric["reason"] == "awaiting_final_result"
        assert metric["stage_label"] == "等待最终结果"

        # CD==0 or CD null/missing -> unavailable, never 0 or infinity; a
        # nonzero event decoy must not override a terminal final CD==0.
        for jid, result in (
            ("cd_zero", {"CL": 2.0, "CD": 0.0}),
            ("cd_zero_forces", {"forces": {"CL": 2.0, "CD": 0.0}}),
            ("cl_missing", {"CD": 0.5}),
            ("cd_missing", {"CL": 2.0}),
            ("cd_null", {"CL": 2.0, "CD": None}),
            ("cd_text", {"CL": 2.0, "CD": "oops"}),
            ("cd_nan", {"CL": 2.0, "CD": float("nan")}),
            ("cl_text", {"CL": "oops", "CD": 0.5}),
        ):
            arts[jid] = {"meta": None, "run_dir": None, "snapshot": None,
                         "result": result}
            metric = _metrics_by_id(_resolve_job(
                r, jid, config=cfg, metrics=(events if jid == "cd_zero" else None))
            )["lift_to_drag"]
            assert metric["available"] is False, (jid, metric)
            assert metric["value"] is None, (jid, metric)
            assert metric["source_stage"] == "none", (jid, metric)
            assert metric["reason"] in ("not_applicable", "not_reported"), (jid, metric)
            assert metric["reason"] != "awaiting_final_result", (jid, metric)
            json.dumps(metric, allow_nan=False)
        # CD==0 terminal with events decoy stays unavailable with explicit reason.
        metric = _metrics_by_id(_resolve_job(
            r, "cd_zero", config=cfg, metrics=events))["lift_to_drag"]
        assert metric["available"] is False and metric["value"] is None
        assert metric["reason"] == "not_applicable"
        # Active events CD==0 is also explicitly not applicable.
        zero_events = {
            "forces": {"net": {"CL": 1.0, "CD": 0.0, "step": 4},
                       "samples": [{"i": 4, "values": {"CL": 1.0, "CD": 0.0}}]},
            "moments": {}, "residuals": {},
        }
        metric = _metrics_by_id(_resolve_job(
            r, "active_zero", status="running", config=cfg,
            metrics=zero_events))["lift_to_drag"]
        assert metric["available"] is False and metric["value"] is None
        assert metric["reason"] == "not_applicable"
        # Legitimate zero lift with nonzero drag is an available 0.0 ratio.
        arts["zero_cl"] = {"meta": None, "run_dir": None, "snapshot": None,
                           "result": {"CL": 0.0, "CD": 0.5}}
        metric = _metrics_by_id(_resolve_job(r, "zero_cl", config=cfg))["lift_to_drag"]
        assert metric["available"] is True and metric["value"] == 0.0
        assert metric["reason"] is None
        json.dumps(metric, allow_nan=False)


def test_new_focus_ids_cli_help_schema_and_readonly_defaults():
    with _scratch_tmp("new_ids_") as td, _env_clean():
        # CLI help is generated from METRIC_IDS and lists both new ids.
        help_proc = _run_cli(["set", "--help"])
        assert help_proc.returncode == 0, help_proc.stderr
        assert "lift_to_drag" in help_proc.stdout
        assert "reattachment_length_ratio" in help_proc.stdout
        assert "max_mach" in help_proc.stdout
        assert "shock_position_xc" in help_proc.stdout
        # Registry rows/schema fields expose the new ids.
        rows = {row["id"]: row for row in JF.registry_rows()}
        for mid in ("lift_to_drag", "reattachment_length_ratio", "max_mach",
                    "shock_position_xc"):
            assert mid in rows and rows[mid]["unit"] == "1"
            assert rows[mid]["category"] == "coefficient"
            assert rows[mid]["label"] and rows[mid]["label_en"]
        # Defaults stay unchanged and no project-level ledger is created by
        # importing/validating/resolving/resolving with an explicit config.
        assert tuple(JF.DEFAULT_METRIC_IDS) == ("continuity", "total_force_x", "roll_moment")
        assert JF.MAX_METRICS == 4
        data_root = td / "data"
        cfg_path = td / "config" / "job_focus.json"
        assert not (data_root / "job_focus.json").exists()
        res = JF.set_focus(["reattachment_length_ratio", "lift_to_drag"],
                           job_id="qa_focus_new_ids", config_path=cfg_path,
                           now="2026-12-26T00:00:00Z")
        assert res["ok"] is True
        before_bytes = cfg_path.read_bytes()
        r, arts = _fake_resolver(td)
        arts["qa_focus_new_ids"] = {
            "meta": None, "run_dir": None, "snapshot": None,
            "result": {"rl_from_tauw_probes": [1.0, 2.0], "CL": 1.5, "CD": 0.5}}
        job = {"job_id": "qa_focus_new_ids", "status": "completed"}
        loaded = JF.load_config(data_root=data_root, config_path=cfg_path)
        focus = r.resolve(job, detail=job, config=loaded)
        assert focus["configured"] is True and focus["source"] == "job"
        assert focus["effective_metrics"] == [
            "reattachment_length_ratio", "lift_to_drag"]
        assert [m["value"] for m in focus["metrics"]] == [2.0, 3.0]
        assert cfg_path.read_bytes() == before_bytes
        assert not (data_root / "job_focus.json").exists()
        assert not REAL_FOCUS.exists()


def test_max_mach_and_shock_position_sidecar_priority_missing_and_fallback():
    with _scratch_tmp("mach_shock_") as td, _env_clean():
        r, arts = _fake_resolver(td)
        cfg = _job_cfg(["max_mach", "shock_position_xc"])
        stamp = "2026-12-26T18:30:26+08:00"
        sidecar_doc = {
            "schema": JF.FOCUS_METRICS_SCHEMA,
            "generated_at": stamp,
            "job_id": "rae_like",
            "metrics": {
                "max_mach": {
                    "value": 1.222962035,
                    "source": "内部记录：最终场导出 field_mach_number.csv 的 mach-number column maximum",
                    "derivation": "max over 24920 rows",
                    "source_sha256": "b5efd0e55ab61d04462cfbc3c23a3676aa2ad6a80abd64cf22b68b196453da50",
                    "generated_at": stamp,
                },
                "shock_position_xc": {
                    "value": 0.5299398797595191,
                    "source": "内部记录：postprocess_summary.json 的 cp.evaluation_vs_reference.shock_upper_from_Cp.x_over_c",
                    "derivation": "upper-surface Cp positive-gradient shock x/c",
                    "source_sha256": "64382e6b1463e8c422fc0e1bc16bb16b1dde1d7579ef5225f435e95cff88c05e",
                    "generated_at": stamp,
                },
            },
        }
        # Sidecar values are preferred over any decoy result fields.
        arts["rae_like"] = {
            "meta": None, "run_dir": None, "snapshot": None,
            "result": {"max_mach": 9.9, "shock_position_xc": 0.99},
            "focus_metrics": sidecar_doc,
        }
        m = _metrics_by_id(_resolve_job(r, "rae_like", config=cfg))
        mm, sp = m["max_mach"], m["shock_position_xc"]
        assert mm["available"] is True and mm["value"] == 1.222962035
        assert mm["source_stage"] == "final_result"
        assert mm["stage_label"] == "最终结果·仅终态"
        assert mm["reason"] is None and mm["iteration"] is None and mm["at"] == stamp
        assert mm["unit"] == "1" and mm["category"] == "coefficient"
        assert "focus_metrics.json:max_mach" in mm["source_field"]
        assert "field_mach_number.csv" in mm["source_field"]
        assert sp["available"] is True and sp["value"] == 0.5299398797595191
        assert sp["source_stage"] == "final_result" and sp["reason"] is None
        assert sp["at"] == stamp
        assert "focus_metrics.json:shock_position_xc" in sp["source_field"]
        assert "postprocess_summary.json" in sp["source_field"]
        assert "shock_upper_from_Cp.x_over_c" in sp["source_field"]
        json.dumps(m, allow_nan=False)

        # A null sidecar entry (Bull-like) leaves both unavailable, never 0.
        arts["bull_like"] = {
            "meta": None, "run_dir": None, "snapshot": None, "result": None,
            "focus_metrics": {
                "schema": JF.FOCUS_METRICS_SCHEMA, "generated_at": stamp,
                "metrics": {
                    "reattachment_length_ratio": {
                        "value": 6.2988823407736065, "source": "projects/bull2013_bfs_2d/runs/20261226-170911_48768_medium_r3/result.json:rl_from_tauw_probes[-1]",
                        "derivation": "last probe", "source_sha256": "86baf5", "generated_at": stamp},
                    "lift_to_drag": None, "max_mach": None, "shock_position_xc": None,
                },
            },
        }
        f = _resolve_job(r, "bull_like", config=_job_cfg(
            ["reattachment_length_ratio", "max_mach", "shock_position_xc", "lift_to_drag"]))
        m = _metrics_by_id(f)
        assert m["reattachment_length_ratio"]["available"] is True
        assert m["reattachment_length_ratio"]["value"] == 6.2988823407736065
        assert m["reattachment_length_ratio"]["source_field"].startswith(
            "focus_metrics.json:reattachment_length_ratio")
        for mid in ("max_mach", "shock_position_xc", "lift_to_drag"):
            assert m[mid]["available"] is False and m[mid]["value"] is None, (mid, m[mid])
            assert m[mid]["source_stage"] == "none" and m[mid]["reason"] == "not_reported"
            assert m[mid]["stage_label"] == "未上报"

        # Missing entirely (no sidecar, no fields) or invalid values -> unavailable.
        for jid, result, side in (
            ("none", None, None),
            ("no_fields", {}, None),
            ("nan_result", {"max_mach": float("nan"), "shock_position_xc": "oops"}, None),
            ("bad_sidecar", None,
             {"metrics": {"max_mach": {"value": "NaN"},
                          "shock_position_xc": {"value": None}}}),
            ("bad_sidecar_type", {}, {"metrics": {"max_mach": [], "shock_position_xc": 3}}),
        ):
            arts[jid] = {"meta": None, "run_dir": None, "snapshot": None,
                         "result": result, "focus_metrics": side}
            metric = _metrics_by_id(_resolve_job(
                r, jid, config=_job_cfg(["max_mach", "shock_position_xc"])))
            for mid in ("max_mach", "shock_position_xc"):
                assert metric[mid]["available"] is False, (jid, mid, metric[mid])
                assert metric[mid]["value"] is None, (jid, mid, metric[mid])
                assert metric[mid]["value"] != 0 and metric[mid]["value"] != 0.0
                assert metric[mid]["reason"] == "not_reported", (jid, mid, metric[mid])
                json.dumps(metric[mid], allow_nan=False)

        # Without a sidecar, exact numeric top-level result fields are a real
        # fallback; invalid/nonfinite values still never become available.
        arts["result_fallback"] = {
            "meta": None, "run_dir": None, "snapshot": None,
            "result": {"max_mach": 1.5, "shock_position_xc": 0.42}}
        m = _metrics_by_id(_resolve_job(r, "result_fallback", config=cfg))
        assert m["max_mach"]["available"] is True and m["max_mach"]["value"] == 1.5
        assert m["max_mach"]["source_stage"] == "final_result"
        assert m["max_mach"]["source_field"] == "result.max_mach"
        assert m["shock_position_xc"]["value"] == 0.42
        assert m["shock_position_xc"]["source_field"] == "result.shock_position_xc"

        # Final-only contract: active jobs wait even when a sidecar exists.
        for mid in ("max_mach", "shock_position_xc"):
            metric = _metrics_by_id(_resolve_job(
                r, "rae_like", status="running", config=_job_cfg([mid])))[mid]
            assert metric["available"] is False and metric["value"] is None
            assert metric["reason"] == "awaiting_final_result"
            assert metric["stage_label"] == "等待最终结果"

        # Reconstructed/historical job lacking both remains unavailable.
        arts["recon_missing"] = {"meta": None, "run_dir": None, "snapshot": None,
                                 "result": {}, "focus_metrics": None}
        for mid in ("max_mach", "shock_position_xc"):
            metric = _metrics_by_id(_resolve_job(
                r, "recon_missing", config=_job_cfg([mid]), reconstructed=True))[mid]
            assert metric["available"] is False and metric["value"] is None
            assert metric["reason"] == "not_reported"

        # Unsafe absolute source paths in a sidecar are not echoed into the API payload.
        arts["unsafe_source"] = {
            "meta": None, "run_dir": None, "snapshot": None, "result": None,
            "focus_metrics": {"metrics": {
                "max_mach": {"value": 1.1, "source": str(td / "secret.csv") + ":x",
                             "derivation": "x", "source_sha256": "abc"},
                "shock_position_xc": {"value": 0.3, "source": "C:\\secret\\s.json:x",
                                      "derivation": "x", "source_sha256": "abc"},
            }},
        }
        f = _resolve_job(r, "unsafe_source", config=cfg)
        text = json.dumps(f, ensure_ascii=False)
        assert str(td) not in text and "secret.csv" not in text and "secret\\s.json" not in text
        assert _metrics_by_id(f)["max_mach"]["source_field"] == "focus_metrics.json:max_mach"
        assert _metrics_by_id(f)["shock_position_xc"]["source_field"] == "focus_metrics.json:shock_position_xc"


def test_write_focus_sidecar_roundtrip_and_readonly_result_preservation():
    with _scratch_tmp("sidecar_") as td, _env_clean():
        run_dir = td / "run"
        run_dir.mkdir()
        result_path = run_dir / "result.json"
        run_path = run_dir / "run.json"
        _write_json(result_path, {"job_id": "sidecar_job", "CL": 1.5, "CD": 0.5})
        _write_json(run_path, {"job_id": "sidecar_job", "status": "done"})
        before = (result_path.read_bytes(), run_path.read_bytes())
        sidecar = JF.write_focus_metrics_sidecar(
            run_dir,
            {
                "lift_to_drag": {
                    "value": 3.0, "source": "result.json:CL,CD (CL/CD)",
                    "derivation": "1.5 / 0.5", "source_sha256": "abc123",
                    "source_bytes": 42, "generated_at": "2026-12-26T18:30:26+08:00"},
                "max_mach": None,
                "shock_position_xc": None,
                "reattachment_length_ratio": None,
            },
            job_id="sidecar_job", generated_at="2026-12-26T18:30:26+08:00")
        assert sidecar == run_dir / JF.FOCUS_METRICS_FILENAME
        doc = _read_json(sidecar)
        assert doc["schema"] == JF.FOCUS_METRICS_SCHEMA
        assert doc["generated_at"] == "2026-12-26T18:30:26+08:00"
        assert doc["job_id"] == "sidecar_job"
        entry = doc["metrics"]["lift_to_drag"]
        for key in ("value", "source", "derivation", "source_sha256", "generated_at"):
            assert key in entry, key
        assert entry["value"] == 3.0 and entry["source_sha256"] == "abc123"
        assert entry["source_bytes"] == 42
        assert doc["metrics"]["max_mach"] is None
        assert doc["metrics"]["shock_position_xc"] is None
        assert doc["metrics"]["reattachment_length_ratio"] is None
        # The old result/run files are byte-identical and no tmp files remain.
        assert (result_path.read_bytes(), run_path.read_bytes()) == before
        assert not [p for p in run_dir.iterdir() if p.name.endswith(".tmp")]
        # Resolver reads that real run-dir sidecar through _artifacts.
        resolver = JF._FocusResolver(data_root=td, store_dir=td / "store")
        resolver._project_run_dir = lambda job_id: run_dir if job_id == "sidecar_job" else None
        job = {"job_id": "sidecar_job", "status": "completed"}
        focus = resolver.resolve(
            job, detail=job,
            config=_job_cfg(["lift_to_drag", "max_mach"], job_id="sidecar_job"))
        m = _metrics_by_id(focus)
        assert m["lift_to_drag"]["available"] is True and m["lift_to_drag"]["value"] == 3.0
        assert m["lift_to_drag"]["source_stage"] == "final_result"
        assert "focus_metrics.json:lift_to_drag" in m["lift_to_drag"]["source_field"]
        assert m["max_mach"]["available"] is False and m["max_mach"]["value"] is None
        json.dumps(focus, allow_nan=False)
        # Invalid writer inputs fail closed and do not create/alter the sidecar.
        side_before = sidecar.read_bytes()
        for bad_metrics in ({"not_a_metric": {"value": 1.0, "source": "s", "derivation": "d",
                                             "source_sha256": "x"}},
                            {"max_mach": "bad"}, {"max_mach": {"value": "NaN", "source": "s",
                                                              "derivation": "d", "source_sha256": "x"}},
                            {"max_mach": {"value": 1.0, "source": "", "derivation": "d",
                                          "source_sha256": "x"}}):
            try:
                JF.write_focus_metrics_sidecar(run_dir, bad_metrics)
                raise AssertionError("invalid sidecar accepted: %r" % (bad_metrics,))
            except JF.FocusConfigError:
                pass
            assert sidecar.read_bytes() == side_before
        try:
            JF.write_focus_metrics_sidecar(td / "missing_run", {"max_mach": None})
            raise AssertionError("missing run dir accepted")
        except JF.FocusConfigError:
            pass



def test_stage_labels_reconstructed_final_only_and_historical_iteration():
    with _scratch_tmp("stage_") as td:
        r, arts = _fake_resolver(td)
        # Completed live-store job with residual events up to step 6 while the stored
        # completed counter is 5 (final3 duplicate-rejection scene): report the real event step.
        metrics = {
            "forces": {"net": {"net_total": [67938.0, 428.8, -351.1]},
                       "samples": [{"i": 5, "at": "2026-12-20T00:00:05Z",
                                    "values": {"net_total": [67938.0, 428.8, -351.1]}},
                                   {"i": 6, "at": "2026-12-20T00:00:06Z",
                                    "values": {"net_total": [67938.0, 428.8, -351.1]}}]},
            "moments": {"net": {"net_total_moment": [10735.0, 1681.0, 1580.0]}},
            "residuals": {
                "latest": {"continuity": 0.055627, "energy": 0.052885,
                           "x-velocity": 0.10964, "y-velocity": 0.032173,
                           "z-velocity": 0.032791, "nut": 7.5608e-05},
                "samples": {"continuity": [{"i": 5, "v": 0.06}, {"i": 6, "v": 0.055627}],
                            "energy": [{"i": 6, "v": 0.052885}]},
                "updated_at": "2026-12-20T00:00:06Z"},
        }
        f = _resolve_job(r, "final3", status="completed", config=_job_cfg(
            ["continuity", "energy"]), metrics=metrics, iterations_completed=5)
        m = _metrics_by_id(f)
        assert m["continuity"]["available"] is True and m["continuity"]["value"] == 0.055627
        assert m["continuity"]["source_stage"] == "live_step"
        assert m["continuity"]["iteration"] == 6
        assert m["continuity"]["stage_label"] == "第 6 步实时"
        assert m["energy"]["iteration"] == 6 and m["energy"]["stage_label"] == "第 6 步实时"
        # Non-residual terminal without final artifacts falls back to recorded event samples.
        m = _metrics_by_id(_resolve_job(r, "final3", status="completed", config=_job_cfg(
            ["total_force_x", "roll_moment"]), metrics=metrics, iterations_completed=5))
        assert m["total_force_x"]["value"] == 67938.0
        assert m["total_force_x"]["iteration"] == 6 and m["total_force_x"]["stage_label"] == "第 6 步实时"
        assert m["roll_moment"]["available"] is True and m["roll_moment"]["value"] == 10735.0
        assert m["roll_moment"]["source_stage"] == "final_extraction"
        assert m["roll_moment"]["stage_label"] == "最终抽取"
        # Reconstructed final-only data: even when reconstructed event samples exist, the
        # residual is labelled final-state-only and never as a live step.
        arts["recon"] = {"meta": None, "run_dir": None, "snapshot": None, "result": None}
        f = _resolve_job(r, "recon", status="completed_with_warnings", reconstructed=True,
                         config=_job_cfg(["continuity", "energy", "x_velocity", "nut"]),
                         metrics=metrics, iterations_completed=5)
        for metric in f["metrics"]:
            assert metric["available"] is True, metric
            assert metric["source_stage"] == "final_result", metric
            assert metric["stage_label"] == "最终结果·仅终态", metric
            assert metric["stage_label"] != "第 6 步实时"
            assert metric["iteration"] is None, metric
        # Reconstructed from final artifacts only: result residuals_final / snapshot
        # by_equation are final-state-only, missing metrics are N/A rather than zero/live.
        arts["recon2"] = {"meta": None, "run_dir": None, "result": {
            "residuals_final": {"continuity": 0.04, "nut": 1.2e-4},
            "finished_at": "2026-12-20T00:10:00Z"}, "snapshot": {
            "residuals": {"by_equation": {"energy": [0.3, 0.2], "continuity": [0.05, 0.04]}}}}
        f = _resolve_job(r, "recon2", status="completed_with_warnings", reconstructed=True,
                         config=_job_cfg(["continuity", "energy", "nut", "x_velocity"]))
        m = _metrics_by_id(f)
        assert m["continuity"]["value"] == 0.04 and m["continuity"]["source_stage"] == "final_result"
        assert m["energy"]["value"] == 0.2 and m["energy"]["source_stage"] == "final_result"
        assert m["nut"]["value"] == 1.2e-4 and m["nut"]["stage_label"] == "最终结果·仅终态"
        assert m["x_velocity"]["available"] is False and m["x_velocity"]["reason"] == "not_applicable"
        for mid in ("continuity", "energy", "nut"):
            assert m[mid]["stage_label"] == "最终结果·仅终态" and m[mid]["iteration"] is None
        # Net-only event extraction (no per-step sample/iteration) labels "最终抽取", not live.
        f = _resolve_job(r, "net_only", status="completed", config=_job_cfg(
            ["total_force_x", "roll_moment", "lift", "continuity"]),
            metrics={"forces": {"net": {"net_total": [123.0, 456.0, 789.0]}},
                     "moments": {"net": {"net_total_moment": [9.0, 8.0, 7.0]}}, "residuals": {}})
        m = _metrics_by_id(f)
        for mid, expected in (("total_force_x", 123.0), ("roll_moment", 9.0)):
            assert m[mid]["available"] is True and m[mid]["value"] == expected, mid
            assert m[mid]["source_stage"] == "final_extraction", mid
            assert m[mid]["stage_label"] == "最终抽取", mid
        assert m["lift"]["available"] is False and m["lift"]["value"] is None
        assert m["continuity"]["available"] is False and m["continuity"]["value"] is None
        assert m["continuity"]["reason"] == "not_reported"
        assert m["continuity"]["stage_label"] == "未上报"
        # Running default job: residual live step and stage label via direct resolver.
        f = _resolve_job(r, "live_default", status="running", metrics={
            "forces": {"net": {"net_total": [10.0, 2.0, 0.0]},
                       "samples": [{"i": 2, "values": {"net_total": [10.0, 2.0, 0.0]}}]},
            "moments": {"net": {"net_total_moment": [3.0, 0.0, 0.0]},
                        "samples": [{"i": 2, "values": {"net_total_moment": [3.0, 0.0, 0.0]}}]},
            "residuals": {"latest": {"continuity": 0.07},
                          "samples": {"continuity": [{"i": 1, "v": 0.2}, {"i": 2, "v": 0.07}]}}})
        assert _focus_ids(f) == ["continuity", "total_force_x", "roll_moment"]
        for metric in f["metrics"]:
            assert metric["available"] is True and metric["source_stage"] == "live_step"
            assert metric["stage_label"] == "第 2 步实时" and metric["iteration"] == 2
        json.dumps(f, allow_nan=False)


# ---------------------------------------------------------------------------
# 6. Synthetic live job via temporary JobStore: step1 -> step2 values, order, cap
# ---------------------------------------------------------------------------
def test_synthetic_live_step_updates_default_and_configured_order_cap():
    with _scratch_tmp("live_") as td, _env_clean():
        store, data, sidecar = td / "store", td / "data", td / "job_focus.json"
        store.mkdir()
        data.mkdir()
        os.environ["CFDAUTOPIPE_JOB_STORE_DIR"] = str(store)
        os.environ["CFDAUTOPIPE_JOB_FOCUS_FILE"] = str(sidecar)
        os.environ["CFDAUTOPIPE_DATA_ROOT"] = str(data)
        with mock.patch.object(W, "_central_data_root", return_value=data):
            jid = "qa_synth_live_focus"
            w, iso, _now = _seed_running(store, jid, study_id="study_qa_live",
                                         title="QA synthetic live focus fixture",
                                         meta_extra={"trial_id": "trial_qa_live"})
            def write_frame(it, continuity, fx, mx):
                w.sample_batch(
                    residuals={"continuity": [continuity], "energy": [0.3 - 0.05 * it],
                               "x-velocity": [0.5], "y-velocity": [0.4],
                               "z-velocity": [0.3], "nut": [2.5e-4]},
                    iteration=it, ts=iso(20 - it),
                    forces={"net_total": {"x": fx, "y": 410.5, "z": -320.25},
                            "CL": 0.42, "CD": 0.081, "forces_complete": True},
                    moments={"net_total_moment": {"x": mx, "y": 1500.0, "z": 1400.0},
                             "moments_complete": True})
            write_frame(1, 0.4, 50000.0, 8000.0)
            w.heartbeat(ts=iso(1))
            d1 = W.jobs_detail(jid)
            assert d1["ok"] is True and "focus" in d1
            f1 = d1["focus"]
            assert set(_FOCUS_KEYS) <= set(f1)
            assert f1["configured"] is False and f1["source"] == "default" and f1["default"] is True
            assert f1["requested"] == [] and f1["metrics_requested"] == []
            assert f1["effective_metrics"] == f1["default_metrics"] == [
                "continuity", "total_force_x", "roll_moment"]
            assert f1["max_metrics"] == 4 and f1["note"] is None and f1["updated_at"] is None
            assert _focus_ids(f1) == ["continuity", "total_force_x", "roll_moment"]
            values1 = {m["id"]: m["value"] for m in f1["metrics"]}
            assert values1 == {"continuity": 0.4, "total_force_x": 50000.0, "roll_moment": 8000.0}
            for metric in f1["metrics"]:
                assert set(_METRIC_KEYS) <= set(metric)
                assert metric["available"] is True and metric["source_stage"] == "live_step"
                assert metric["iteration"] == 1 and metric["stage_label"] == "第 1 步实时"
                assert metric["reason"] is None
            # Step 2 updates every focused live value (no stale detail/focus cache).
            write_frame(2, 0.2, 48000.0, 7800.0)
            w.heartbeat(ts=iso(1))
            d2 = W.jobs_detail(jid)
            values2 = {m["id"]: m["value"] for m in d2["focus"]["metrics"]}
            assert values2 == {"continuity": 0.2, "total_force_x": 48000.0, "roll_moment": 7800.0}
            for metric in d2["focus"]["metrics"]:
                assert metric["iteration"] == 2 and metric["stage_label"] == "第 2 步实时"
                assert metric["available"] is True
            # Configured order is honoured strictly, max 4; lift has no real wind_N event
            # on this running job, so it waits for a final result.
            configured_ids = ["roll_moment", "lift", "total_force_z", "continuity"]
            res = JF.set_focus(configured_ids, job_id=jid, config_path=sidecar,
                               note="焦点 QA", now="2026-12-20T00:00:00Z")
            assert res["ok"] is True and sidecar.exists()
            d3 = W.jobs_detail(jid)
            f3 = d3["focus"]
            assert f3["configured"] is True and f3["source"] == "job" and f3["default"] is False
            assert f3["requested"] == f3["metrics_requested"] == f3["effective_metrics"] == configured_ids
            assert _focus_ids(f3) == configured_ids and len(f3["metrics"]) == 4
            assert f3["note"] == "焦点 QA" and f3["updated_at"] == "2026-12-20T00:00:00Z"
            m3 = _metrics_by_id(f3)
            assert m3["roll_moment"]["value"] == 7800.0 and m3["roll_moment"]["iteration"] == 2
            assert m3["total_force_z"]["value"] == -320.25 and m3["total_force_z"]["iteration"] == 2
            assert m3["continuity"]["value"] == 0.2 and m3["continuity"]["iteration"] == 2
            assert m3["lift"]["available"] is False and m3["lift"]["value"] is None
            assert m3["lift"]["reason"] == "awaiting_final_result"
            assert m3["lift"]["stage_label"] == "等待最终结果"
            # List summary focus matches detail focus for the same scratch store.
            listing = W.jobs_list(status="active", limit=20)
            assert listing["ok"] is True and listing["jobs"]
            listed = next(j for j in listing["jobs"] if j["job_id"] == jid)
            assert listed["focus"] == f3
            # Tolerant ledger read caps a hand-edited >4 list in order and dedupes duplicates.
            _write_json(sidecar, {"version": 1, "studies": {}, "trials": {},
                                  "jobs": {jid: {"metrics": ["nut", "energy", "continuity",
                                                             "CL", "drag", "lift"]}}})
            f4 = W.jobs_detail(jid)["focus"]
            assert f4["effective_metrics"] == ["nut", "energy", "continuity", "CL"]
            assert _focus_ids(f4) == ["nut", "energy", "continuity", "CL"]
            assert f4["requested"] == f4["metrics_requested"] == f4["effective_metrics"]
            m4 = _metrics_by_id(f4)
            assert m4["nut"]["value"] == 2.5e-4 and m4["nut"]["iteration"] == 2
            assert abs(m4["energy"]["value"] - 0.2) < 1e-12 and m4["energy"]["iteration"] == 2
            assert m4["CL"]["value"] == 0.42 and m4["CL"]["iteration"] == 2
            _write_json(sidecar, {"version": 1, "studies": {}, "trials": {},
                                  "jobs": {jid: {"metrics": ["continuity", "continuity", "lift"]}}})
            f5 = W.jobs_detail(jid)["focus"]
            assert f5["effective_metrics"] == ["continuity", "lift"]
            assert _focus_ids(f5) == ["continuity", "lift"]
            # Real ledger must remain untouched by all scratch operations.
            assert not REAL_FOCUS.exists()


def _assert_focus_shape(focus):
    assert isinstance(focus, dict) and set(_FOCUS_KEYS) <= set(focus), focus
    assert focus["schema_version"] == "workbench.job_focus.v1"
    assert focus["registry_version"] == 1 and focus["max_metrics"] == 4
    eff = focus["effective_metrics"]
    assert isinstance(eff, list) and len(eff) <= 4 and len(set(eff)) == len(eff)
    assert [m["id"] for m in focus["metrics"]] == eff
    if focus["configured"]:
        assert focus["default"] is False and focus["source"] in ("job", "study", "trial")
        assert focus["requested"] == focus["metrics_requested"] == eff
    else:
        assert focus["default"] is True and focus["source"] == "default"
        assert focus["requested"] == [] and focus["metrics_requested"] == []
        assert eff == focus["default_metrics"] == ["continuity", "total_force_x", "roll_moment"]
        assert focus["note"] is None and focus["updated_at"] is None
    for m in focus["metrics"]:
        assert set(_METRIC_KEYS) <= set(m), m
        assert isinstance(m["label"], str) and m["label"].strip()
        assert m["unit"] in ("N", "N·m", "1")
        assert m["category"] in ("force", "moment", "coefficient", "residual")
        assert m["availability"] == m["timing"]
        if m["available"]:
            assert isinstance(m["value"], (int, float)) and not isinstance(m["value"], bool), m
            assert math.isfinite(m["value"]), m
            assert m["reason"] is None, m
            assert m["source_stage"] in ("live_step", "final_extraction", "final_result"), m
            assert isinstance(m["stage_label"], str) and m["stage_label"].strip()
            assert isinstance(m["source_field"], str) and m["source_field"].strip()
        else:
            assert m["value"] is None, m
            assert isinstance(m["reason"], str) and m["reason"], m
            assert m["source_stage"] == "none", m
            assert m["stage_label"] in ("未上报", "等待最终结果", "不适用（缺失）"), m


def test_api_http_focus_precedence_legacy_headers_bad_ledger_and_readonly():
    real_before = _file_state(REAL_FOCUS)
    with _scratch_tmp("api_") as td, _env_clean():
        data, store = td / "data", td / "store"
        data.mkdir()
        store.mkdir()
        ansr = data / "runs" / "ansr"
        ansr.mkdir(parents=True)
        sidecar = td / "focus_sidecar.json"
        os.environ.update({
            "CFDAUTOPIPE_JOB_STORE_DIR": str(store),
            "CFDAUTOPIPE_JOB_FOCUS_FILE": str(sidecar),
            "CFDAUTOPIPE_DATA_ROOT": str(data),
            "CFDAUTOPIPE_ANS_RUNS_DIR": str(ansr),
        })
        # Decoy <data_root>/job_focus.json: API must prefer the env sidecar.
        decoy = data / "job_focus.json"
        _write_json(decoy, {"version": 1, "jobs": {
            "j_prec": {"metrics": ["nut"]}, "j_default": {"metrics": ["nut"]}},
            "studies": {}, "trials": {}})
        decoy_before = _file_state(decoy)

        # ---- seed 7 temp jobs (never real data/store) ----------------------------
        w, iso, _ = _seed_running(store, "j_prec", study_id="s_prec",
                                  title="API focus job precedence",
                                  meta_extra={"case_id": "t_prec"})
        w.sample_batch(
            residuals={"continuity": [0.3]}, iteration=1, ts=iso(20),
            forces={"net_total": {"x": 50000.0, "y": 410.5, "z": -320.25},
                    "CL": 0.42, "CD": 0.081, "forces_complete": True},
            moments={"net_total_moment": {"x": 9000.0, "y": 1500.0, "z": 1400.0},
                     "moments_complete": True})
        w.heartbeat(ts=iso(1))

        w, iso, _ = _seed_running(store, "j_study", study_id="s_prec",
                                  title="API focus study precedence",
                                  meta_extra={"case_id": "t_prec"})
        w.heartbeat(ts=iso(1))

        # Trial precedence via result.trial_id only (meta/case ids do not match t_prec).
        rel_trial = "runs/route_b/qa_api_trial"
        rd = data / rel_trial
        rd.mkdir(parents=True)
        _write_json(rd / "qa_trial_result.json", {
            "ok": True, "trial_id": "t_prec", "status": "completed",
            "finished_at": _iso_at(datetime.now(timezone.utc), 10)})
        w, iso, _ = _seed_running(store, "j_trial", study_id="s_other",
                                  title="API focus trial precedence",
                                  meta_extra={"case_id": "case_other",
                                              "trial_output_ref": {"run_relpath": rel_trial}})
        _finish_job(w, iso, "completed", ts_ago=10, outcome={
            "grade": "converged_unvalidated", "convergence_claimed": True,
            "verification_level": "strictly_converged"}, warnings=[],
            cleanup={"status": "done", "cleanup_ok": True, "residue_count": 0},
            iterations_completed=1, finished_at=iso(10))

        w, iso, _ = _seed_running(store, "j_cap", study_id="s_other",
                                  title="API focus order cap")
        w.sample_batch(
            residuals={"energy": [0.2], "nut": [2.5e-4]}, iteration=2, ts=iso(20),
            forces={"net_total": {"x": 48000.0, "y": 410.5, "z": -320.25},
                    "CL": 0.42, "CD": 0.081, "forces_complete": True},
            moments={"net_total_moment": {"x": 7800.0, "y": 1500.0, "z": 1400.0},
                     "moments_complete": True})
        w.heartbeat(ts=iso(1))

        for jid in ("j_dupes", "j_unknown"):
            w, iso, _ = _seed_running(store, jid, study_id="s_other",
                                      title="API focus " + jid)
            _finish_job(w, iso, "cancelled", ts_ago=15)

        rel_default = "runs/route_b/qa_api_default"
        rd = data / rel_default
        rd.mkdir(parents=True)
        _write_json(rd / "qa_default_snapshot.json", {
            "forces": {"body_N": {"Fx": 10.0, "Fy": 20.0, "Fz": 30.0},
                       "wind_N": {"drag": 10.0, "lift": 20.0, "side": None},
                       "forces_complete": True},
            "moments": {"body_Nm": {"Mx": 7.5, "My": 1.5, "Mz": 2.5},
                        "moments_complete": True},
            "coefficients": {"CL": 0.42, "CD": 0.081},
            "created_at": _iso_at(datetime.now(timezone.utc), 5)})
        _write_json(rd / "qa_default_result.json", {
            "ok": True, "finished_at": _iso_at(datetime.now(timezone.utc), 5),
            "raw_forces": {"net": {"net-total-force-coeff": [0.036, 0.081, 0.0]}},
            "forces": {"CL": 0.42, "CD": 0.081}})
        w, iso, _ = _seed_running(store, "j_default", study_id="s_other",
                                  title="API focus default values",
                                  meta_extra={"trial_output_ref": {"run_relpath": rel_default}})
        w.sample_batch(residuals={"continuity": [0.07]}, iteration=5, ts=iso(20))
        _finish_job(w, iso, "completed", ts_ago=5, outcome={
            "grade": "converged_unvalidated", "convergence_claimed": True,
            "verification_level": "strictly_converged"}, warnings=[],
            cleanup={"status": "done", "cleanup_ok": True, "residue_count": 0},
            iterations_completed=5, elapsed_s=12.0, finished_at=iso(5))

        good_cfg = {
            "version": 1,
            "jobs": {
                "j_prec": {"metrics": ["lift", "roll_moment"], "note": "job wins",
                           "updated_at": "2026-12-20T01:00:00Z"},
                "j_cap": {"metrics": ["nut", "energy", "continuity", "CL", "drag", "lift"]},
                "j_dupes": {"metrics": ["CL", "CL", "lift"]},
                "j_unknown": {"metrics": ["no_such_metric"]},
            },
            "studies": {"s_prec": {"metrics": ["drag"], "note": "study wins",
                                   "updated_at": "2026-12-20T01:01:00Z"}},
            "trials": {"t_prec": {"metrics": ["side_force"], "note": "trial wins",
                                  "updated_at": "2026-12-20T01:02:00Z"}},
        }
        _write_json(sidecar, good_cfg)
        good_sidecar = sidecar.read_bytes()
        data_before = _fingerprint_tree(data)
        store_before = _fingerprint_tree(store)
        allowed = "http://127.0.0.1:6242"

        with mock.patch.object(W, "_central_data_root", return_value=data):
            raw_store = JP.JobStore(data_root=data)
            raw_list = raw_store.list_jobs(status="all", limit=50)
            raw_jobs = {j["job_id"]: j for j in raw_list["jobs"]}
            raw_details = {jid: raw_store.get_job(jid) for jid in raw_jobs}
            srv = W.make_server("127.0.0.1", 0)
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever,
                                  kwargs={"poll_interval": 0.05}, daemon=True)
            th.start()
            try:
                def get(path, origin=allowed):
                    return _http_call(port, "GET", path,
                                      headers={"Origin": origin} if origin else {})

                code, hdrs, body = get("/api/jobs?status=all&limit=50")
                assert code == 200, (code, body[:200])
                assert hdrs.get("cache-control") == "no-store", hdrs
                assert hdrs.get("access-control-allow-origin") == allowed, hdrs
                assert "origin" in [v.strip().lower() for v in hdrs.get("vary", "").split(",")]
                listing = json.loads(body)
                json.dumps(listing, allow_nan=False)
                assert listing["ok"] is True and "focus" not in listing
                assert listing["schema_version"] == "workbench.jobs.v1"
                assert len(listing["jobs"]) == 7
                summaries = {j["job_id"]: j for j in listing["jobs"]}
                assert set(summaries) == set(raw_jobs) == {
                    "j_prec", "j_study", "j_trial", "j_cap", "j_dupes", "j_unknown", "j_default"}
                # Old list fields are preserved exactly (only additive focus).
                for jid, job in summaries.items():
                    assert set(job) == set(raw_jobs[jid]) | {"focus"}, jid
                    for key in ("job_id", "status", "study_title", "route", "case_id",
                                "display_state", "reconstructed"):
                        if key in raw_jobs[jid]:
                            assert job.get(key) == raw_jobs[jid].get(key), (jid, key)
                    assert job["outcome"].get("grade") == raw_jobs[jid]["outcome"].get("grade")
                # CORS allowlist and preflight remain enforced for the jobs routes.
                code, hdrs, _ = get("/api/jobs?status=all&limit=50", origin="http://evil.example")
                assert code == 200 and "access-control-allow-origin" not in hdrs
                assert hdrs.get("cache-control") == "no-store"
                code, hdrs, body = _http_call(port, "OPTIONS", "/api/jobs",
                                              headers={"Origin": allowed})
                assert code == 204 and body == b""
                assert hdrs.get("access-control-allow-origin") == allowed
                assert "GET" in hdrs.get("access-control-allow-methods", "")
                code, hdrs, body = _http_call(port, "OPTIONS", "/api/jobs",
                                              headers={"Origin": "http://evil.example"})
                assert code == 403 and body == b"" and "access-control-allow-origin" not in hdrs

                # Every summary + detail carries a well-formed focus; details match list.
                details = {}
                for jid in summaries:
                    code, hdrs, body = get("/api/jobs/" + jid)
                    assert code == 200, (jid, code, body[:200])
                    assert hdrs.get("cache-control") == "no-store"
                    assert hdrs.get("access-control-allow-origin") == allowed
                    detail = json.loads(body)
                    json.dumps(detail, allow_nan=False)
                    details[jid] = detail
                    assert set(detail) == set(raw_details[jid]) | {"focus"}, (jid, sorted(detail))
                    assert set(detail["job"]) == set(raw_details[jid]["job"])
                    assert "focus" not in detail["job"]
                    assert detail["job"].get("status") == raw_details[jid]["job"].get("status")
                    assert detail["ok"] is True
                    _assert_focus_shape(summary_focus := summaries[jid]["focus"])
                    _assert_focus_shape(detail["focus"])
                    assert detail["focus"] == summary_focus, jid
                    text = json.dumps(detail, ensure_ascii=False)
                    assert str(td) not in text and str(ROOT) not in text, jid
                    assert "trial_output_ref" not in text and "run_relpath" not in text, jid
                list_text = json.dumps(listing, ensure_ascii=False)
                assert str(td) not in list_text and str(ROOT) not in list_text
                assert "trial_output_ref" not in list_text and "run_relpath" not in list_text
                assert str(decoy) not in list_text and "job_focus.json" not in list_text

                f = summaries["j_prec"]["focus"]
                assert f["configured"] is True and f["source"] == "job"
                assert f["effective_metrics"] == ["lift", "roll_moment"]
                assert f["note"] == "job wins" and f["updated_at"] == "2026-12-20T01:00:00Z"
                m = _metrics_by_id(f)
                assert m["lift"]["available"] is False and m["lift"]["value"] is None
                assert m["lift"]["reason"] == "awaiting_final_result"
                assert m["lift"]["stage_label"] == "等待最终结果"
                assert m["roll_moment"]["available"] is True and m["roll_moment"]["value"] == 9000.0
                assert m["roll_moment"]["source_stage"] == "live_step"
                assert m["roll_moment"]["iteration"] == 1 and m["roll_moment"]["stage_label"] == "第 1 步实时"
                assert m["roll_moment"]["value"] != 410.5 and m["roll_moment"]["value"] != 50000.0

                f = summaries["j_study"]["focus"]
                assert f["configured"] is True and f["source"] == "study"
                assert f["effective_metrics"] == ["drag"] and f["note"] == "study wins"
                assert f["updated_at"] == "2026-12-20T01:01:00Z"
                m = _metrics_by_id(f)
                assert m["drag"]["available"] is False and m["drag"]["value"] is None
                assert m["drag"]["reason"] == "awaiting_final_result"
                assert "side_force" not in m  # trial entry must not win over study

                f = summaries["j_trial"]["focus"]
                assert f["configured"] is True and f["source"] == "trial"
                assert f["effective_metrics"] == ["side_force"] and f["note"] == "trial wins"
                assert f["updated_at"] == "2026-12-20T01:02:00Z"
                m = _metrics_by_id(f)
                assert m["side_force"]["available"] is False and m["side_force"]["value"] is None
                assert m["side_force"]["reason"] == "not_applicable"
                assert m["side_force"]["stage_label"] == "不适用（缺失）"
                assert detail_focus_ids(details["j_trial"]) == ["side_force"]

                f = summaries["j_cap"]["focus"]
                assert f["configured"] is True and f["source"] == "job"
                assert f["effective_metrics"] == ["nut", "energy", "continuity", "CL"]
                assert f["requested"] == f["metrics_requested"] == f["effective_metrics"]
                assert len(f["metrics"]) == 4
                m = _metrics_by_id(f)
                assert m["nut"]["available"] is True and m["nut"]["iteration"] == 2
                assert m["energy"]["available"] is True and m["CL"]["value"] == 0.42
                assert m["CL"]["source_stage"] == "live_step"

                f = summaries["j_dupes"]["focus"]
                assert f["configured"] is True and f["source"] == "job"
                assert f["effective_metrics"] == ["CL", "lift"] and len(f["metrics"]) == 2
                for metric in f["metrics"]:
                    assert metric["available"] is False and metric["value"] is None
                    assert metric["stage_label"] == "未上报" and metric["reason"] == "not_reported"

                f = summaries["j_unknown"]["focus"]
                assert f["configured"] is False and f["source"] == "default" and f["default"] is True
                assert f["effective_metrics"] == ["continuity", "total_force_x", "roll_moment"]
                assert all(not metric["available"] and metric["value"] is None for metric in f["metrics"])

                f = summaries["j_default"]["focus"]
                assert f["configured"] is False and f["source"] == "default" and f["default"] is True
                assert f["effective_metrics"] == ["continuity", "total_force_x", "roll_moment"]
                m = _metrics_by_id(f)
                assert m["continuity"]["available"] is True and m["continuity"]["value"] == 0.07
                assert m["continuity"]["source_stage"] == "live_step"
                assert m["continuity"]["iteration"] == 5 and m["continuity"]["stage_label"] == "第 5 步实时"
                assert m["total_force_x"]["available"] is True and m["total_force_x"]["value"] == 10.0
                assert m["total_force_x"]["source_stage"] == "final_result"
                assert m["total_force_x"]["stage_label"] == "最终结果·仅终态"
                assert "snapshot.forces.body_N.Fx" in m["total_force_x"]["source_field"]
                assert m["roll_moment"]["available"] is True and m["roll_moment"]["value"] == 7.5
                assert m["roll_moment"]["source_stage"] == "final_result"
                assert m["roll_moment"]["stage_label"] == "最终结果·仅终态"
                assert m["total_force_x"]["value"] != 20.0  # wind lift is not net body Fx

                # ---- missing / corrupt / wrong-shape ledgers degrade to default ----
                sidecar.unlink()
                for label, mutate in (
                    ("missing", lambda: None),
                    ("bad_json", lambda: sidecar.write_text("{bad json", encoding="utf-8")),
                    ("root_array", lambda: sidecar.write_text("[]", encoding="utf-8")),
                    ("bad_version", lambda: sidecar.write_text(
                        '{"version": 99, "jobs": {"j_prec": {"metrics": ["lift"]}}}', encoding="utf-8")),
                    ("unknown_only", lambda: _write_json(sidecar, {
                        "version": 1, "jobs": {"j_prec": {"metrics": ["bogus"]}},
                        "studies": {}, "trials": {}})),
                ):
                    if sidecar.exists():
                        sidecar.unlink()
                    mutate()
                    code, _, body = get("/api/jobs?status=all&limit=50")
                    assert code == 200, (label, code, body[:200])
                    payload = json.loads(body)
                    json.dumps(payload, allow_nan=False)
                    assert payload["ok"] is True and len(payload["jobs"]) == 7, label
                    for job in payload["jobs"]:
                        _assert_focus_shape(job["focus"])
                        assert job["focus"]["configured"] is False, (label, job["job_id"])
                        assert job["focus"]["source"] == "default", (label, job["job_id"])
                        assert job["focus"]["effective_metrics"] == [
                            "continuity", "total_force_x", "roll_moment"], (label, job["job_id"])
                    code, _, body = get("/api/jobs/j_prec")
                    assert code == 200, label
                    assert json.loads(body)["focus"]["configured"] is False, label
                    if label == "missing":
                        assert not sidecar.exists(), "GET must not create the ledger"
                # Restore valid ledger; reads must neither rewrite it nor touch the data-root decoy.
                sidecar.write_bytes(good_sidecar)
                restored_state = _file_state(sidecar)
                code, _, body = get("/api/jobs?status=all&limit=50")
                assert code == 200
                restored = {j["job_id"]: j for j in json.loads(body)["jobs"]}
                assert restored["j_prec"]["focus"]["effective_metrics"] == ["lift", "roll_moment"]
                assert restored["j_study"]["focus"]["source"] == "study"
                assert restored["j_trial"]["focus"]["source"] == "trial"
                assert restored["j_default"]["focus"]["configured"] is False

                # ---- only POST /api/job_focus is the narrow write; all other writes stay 404 ----
                for path in ("/api/jobs", "/api/jobs/j_prec", "/api/jobs/j_prec/focus",
                             "/api/focus", "/api/jobs/j_prec/approve",
                             "/api/jobs/j_prec/retry", "/api/jobs/j_prec/cancel"):
                    code, _, body = _http_call(port, "POST", path,
                                               headers={"Origin": allowed}, body={})
                    assert code == 404, (path, code, body[:200])
                    assert json.loads(body) == {"ok": False, "message": "not found"}, (path, body)
                for path in ("/api/jobs/j_prec/focus", "/api/focus", "/api/job_focus"):
                    code, _, body = get(path)
                    assert code == 404, (path, code, body[:200])
                    assert json.loads(body) == {"ok": False, "message": "not found"}, (path, body)
                # Options are read-only; an invalid confirm is rejected and leaves the ledger untouched.
                code, _, body = get("/api/job_focus/options")
                assert code == 200, code
                opts = json.loads(body)
                assert opts["ok"] is True and opts["max_metrics"] == 4
                opt_ids = {m["id"] for m in opts["metrics"]}
                assert {"reattachment_length_ratio", "lift_to_drag", "max_mach",
                        "shock_position_xc", "continuity", "CD", "CL"} <= opt_ids
                code, _, body = _http_call(port, "POST", "/api/job_focus",
                                           headers={"Origin": allowed}, body={})
                assert code == 400 and json.loads(body)["ok"] is False, (code, body[:300])
                assert not sidecar.exists() or _file_state(sidecar) == restored_state
                code, _, body = get("/api/jobs?status=all&limit=50")
                assert code == 200 and json.loads(body)["ok"] is True
            finally:
                srv.shutdown()
                srv.server_close()
                th.join(timeout=3)
            assert _fingerprint_tree(data) == data_before
            assert _fingerprint_tree(store) == store_before
            assert _file_state(sidecar) == restored_state
            assert _file_state(decoy) == decoy_before
            assert _file_state(REAL_FOCUS) == real_before
            assert real_before is None and not REAL_FOCUS.exists()


def detail_focus_ids(detail):
    return [m["id"] for m in detail["focus"]["metrics"]]


# ---------------------------------------------------------------------------
# 6b. Real managed data: strictly read-only focus verification + before/after fingerprints
# ---------------------------------------------------------------------------

def test_ui_static_focus_contract_css_and_legacy_fallback():
    src = CLIENT.read_text(encoding="utf-8")
    css = TU.css_text()
    for needle in (
        "function FocusMetrics({ focus, T })",
        "function focusSummaryJobs(jobs)",
        "function FocusSummaryBar({ jobs, T })",
        "className: 'cfdwb-focus-summary', 'aria-label': T.focusSummaryTitle, 'data-focus-summary': 'true'",
        "const shown = all.slice(0, 6);",
        "const more = Math.max(0, all.length - shown.length);",
        "String(T.focusSummaryMore || '').replace('{n}', String(more))",
        "className: 'cfdwb-focus-box'",
        "className: 'cfdwb-focus-item cat-'",
        "const metrics = focus.metrics.filter(x => x && typeof x === 'object').slice(0, 4);",
    ):
        assert needle in src, needle
    fm_src = TU.extract_js_function(src, "FocusMetrics")
    bar_src = TU.extract_js_function(src, "FocusSummaryBar")
    assert not re.search(r"h\('(?:button|input|select|textarea|a)'", fm_src)
    assert not re.search(r"h\('(?:button|input|select|textarea|a)'", bar_src)
    for forbidden in ("onClick", "tabIndex", "contentEditable", "fetch(", "getJson(", "method:"):
        assert forbidden not in bar_src, forbidden
        assert forbidden not in fm_src, forbidden
    # Summary filtering/sorting: configured jobs first, running jobs first within groups.
    summary_jobs_src = TU.extract_js_function(src, "focusSummaryJobs")
    assert "const rank = j => (j.status === 'running' ? 0 : (isJobActive(j) ? 1 : 2));" in summary_jobs_src
    assert "const configured = list.filter(j => usable(j) && j.focus.configured === true).sort((a, b) => rank(a) - rank(b));" in summary_jobs_src
    assert "const activeDefault = list.filter(j => usable(j) && j.focus.configured !== true && isJobActive(j) && j.status !== 'pending_approval').sort((a, b) => rank(a) - rank(b));" in summary_jobs_src
    assert "return configured.concat(activeDefault);" in summary_jobs_src
    # Public variant uses JSON-style dictionary keys (double quotes) and keeps
    # the same unconfirmed-placeholder wording; assert it below.
    public_src = (ROOT / "integrations" / "dsh" / "cfd-workbench-public" / "client.js").read_text(encoding="utf-8")
    for needle in (
        '"focusTitleDefault": "系统占位指标（尚未由用户确认）"',
        '"focusDefaultNote": "尚未配置用户关注指标：以下仅是系统默认占位（连续性残差、净总力 X、横滚力矩 Mx），不代表项目目标或用户选择；可在下方点击“选择关注指标”亲自确认，或让助手协助，不会自动提交默认项。"',
        '"focusTitleDefault": "System placeholder metrics (not confirmed by user)"',
        'No user-selected focus metrics configured. The following are system placeholders only (continuity residual, net force X, rolling moment Mx), not the project goal or your choice; click “Choose focus metrics” below to confirm them yourself, or ask the assistant. Defaults are never submitted automatically.',
        '"focusTitleConfigured": "关注指标（按设定顺序）"',
        '"focusTitleConfigured": "Focus metrics (configured order)"',
        '"focusSummaryDefaultNote":',
        "hasDefault ? (T.focusSummaryDefaultNote || T.focusSummaryNote) : T.focusSummaryNote",
        '"focusReadOnlyHint": "本页除“选择关注指标”由你亲自确认保存外只读；不会启动计算或改写其他数据。"',
        '"focusChoose": "选择关注指标"',
        "function FocusConfirmPanel(",
        "function FocusArea(",
        "getJson('/api/job_focus/options')",
        "postJson('/api/job_focus', payload)",
    ):
        assert needle in public_src, needle
    # Placement: inside the default tasks panel after the page header, before the overview/listbar.
    jobs_src = TU.extract_js_function(src, "JobsPanel")
    p_summary = jobs_src.index("h(FocusSummaryBar, { jobs: allJobs, T })")
    p_overview = jobs_src.index("className: 'cfdwb-listbar'")
    p_content = jobs_src.index("        content,")
    assert p_summary < p_overview < p_content
    assert "payload && allJobs.length ? h(FocusSummaryBar, { jobs: allJobs, T }) : null," in jobs_src
    # RunCard: focus replaces the legacy metrics grid only when API focus exists;
    # old mock payloads without focus keep the original .cfdwb-run-metrics fallback.
    runcard = TU.extract_js_function(src, "RunCard")
    assert "const focusNode = d.focus && Array.isArray(d.focus.metrics) && d.focus.metrics.length" in runcard
    assert "h(FocusArea, { focus: d.focus, jobId: d.job_id || job.job_id || '', T, onFocusChanged }) : null;" in runcard
    assert "className: 'cfdwb-run-metrics'" in runcard
    assert "sparkBlock || metricsBlock || focusNode ?" in runcard
    assert "focusNode || metricsBlock" in runcard
    assert "sparkBlock || (focusNode ? null : h('div', null)), focusNode || metricsBlock)" in runcard
    jobcard = TU.extract_js_function(src, "JobCardV2")
    assert "const focusNode = job.focus && Array.isArray(job.focus.metrics) && job.focus.metrics.length" in jobcard
    assert "h(FocusArea, { focus: job.focus, jobId: job.job_id || '', T, onFocusChanged }) : null;" in jobcard
    assert "focusNode," in jobcard
    # Only the user-confirmed focus POST and read-only preflight share the single POST helper.
    assert src.count("fetch(") == 1 and src.count("method: 'POST'") == 1
    assert "postJson('/api/preflight'" in src and "postJson('/api/job_focus'" in src
    for forbidden in ("/api/focus", "/api/jobs/focus", "/api/job_focus/confirm",
                      "/api/job_focus/approve", "/api/job_focus/run",
                      "setFocus", "focusConfig", "children: '配置关注'",
                      "children: '设置关注'", "label: '配置关注'"):
        assert forbidden not in src, forbidden
    # The editor starts with no selection, uses the options API, and POSTs only after an explicit click.
    conf_src = TU.extract_js_function(src, "FocusConfirmPanel")
    assert "React.useState([])" in conf_src
    assert "getJson('/api/job_focus/options')" in conf_src
    assert "postJson('/api/job_focus', payload)" in conf_src
    assert "disabled: saving || !selected.length" in conf_src
    assert "type: 'checkbox'" in conf_src
    assert "role: 'region'" in conf_src and "'aria-labelledby': panelId + '-title'" in conf_src
    assert "e.key === 'Escape'" in conf_src
    assert "innerHTML" not in conf_src
    # Focus CSS uses neutral semantic tokens and never the ok/pass/green status palette.
    rules = [(sel.strip(), body) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]
    focus_rules = [(sel, body) for sel, body in rules if ".cfdwb-focus" in sel]
    assert focus_rules, "focus CSS rules missing"
    for sel, body in focus_rules:
        assert not re.search(r"tone-ok|\.ok\b|\.pass\b", sel), (sel, body)
        assert "--cfd-green" not in body and "--cfd-pass" not in body, (sel, body)
        assert "--cfd-hero-ok-bg" not in body and "--cfd-grade-ok-bg" not in body, (sel, body)
    item_rules = [(sel, body) for sel, body in focus_rules
                  if any(k in sel for k in (".cfdwb-focus-item", ".cfdwb-focus-box",
                                            ".cfdwb-focus-grid", ".cfdwb-focus-label",
                                            ".cfdwb-focus-value", ".cfdwb-focus-unit",
                                            ".cfdwb-focus-stage", ".cfdwb-focus-title"))]
    assert item_rules
    for sel, body in item_rules:
        assert not re.search(r"--cfd-(?:red|amber|green|pass|brand)\b", body), (sel, body)
        assert not re.search(r"\.(?:ok|pass|warn|diag|danger|run)\b", sel), sel
    # The pre-existing strict green rules are intact.
    compact = re.sub(r"\s+", "", css)
    assert ".cfdwb-jobs-pill.ok{color:var(--cfd-green-ink);border-color:var(--cfd-green-line);background:var(--cfd-green-soft)}" in compact
    assert ".cfdwb-verdict.tone-ok{" in compact
    assert ".cfdwb-jobs-pill.diag{color:var(--cfd-amber-ink);border-color:var(--cfd-amber-line);background:var(--cfd-amber-soft)}" in compact
    status_meta_src = TU.extract_js_function(src, "statusMeta")
    assert status_meta_src.count("tone: 'ok'") == 1
    strict_branch = status_meta_src[status_meta_src.index("if (strictConvergedJob(job)) {"):]
    assert strict_branch.index("if (strictConvergedJob(job)) {") < strict_branch.index("tone: 'ok'")
    # Legacy mock fallback static: old run-metrics markup and old "未上报" copy remain.
    assert "T.jobProgressUnreported" in runcard and "T.liveNoStepData" in runcard


# ---------------------------------------------------------------------------
# 8. UI pure Node rendering: <=4 focus items, <=6 summary rows + overflow hint, no controls
# ---------------------------------------------------------------------------
def test_ui_node_focus_render_caps_missing_states_and_no_focusable_controls():
    if not TU.NODE:
        print("  (node unavailable: skipping pure focus render checks)")
        return
    src = CLIENT.read_text(encoding="utf-8")
    names = (
        "toNum", "isJobActive", "isReconstructedJob", "isZhDict",
        "jobHasWarningEvidence", "strictConvergedJob", "effectiveOutcomeGrade",
        "statusMeta", "fmtFocusNumber", "focusMetricLabel", "focusStageText",
        "focusMissingText", "focusAvailabilityText", "focusUnitText",
        "titleClean", "titleDedupe", "titleProblemFor", "titleIterText",
        "titleDetailFor", "jobTitleParts", "jobDisplayTitle",
        "FocusMetrics", "focusSummaryJobs", "FocusSummaryBar",
    )
    scrub_src = src[src.index("function publicScrubText("):src.index("function publicText(")]
    fn_src = ("const PUBLIC_HIDDEN = '[hidden]';\n" + scrub_src + "\n"
              + "\n".join(TU.extract_js_function(src, n) for n in names))
    program = "\n".join([
        "const h = (type, props, ...children) => ({ type, props: props || {}, children });",
        "const T = new Proxy({",
        "  tabTasks: '任务与进度', focusSummaryTitle: '当前关注',",
        "  focusSummaryNote: '说明文字', focusSummaryEmpty: '尚未配置提示',",
        "  focusSummaryDefaultNote: '占位提示：不代表项目目标或用户选择',",
        "  focusSummaryMore: '另有 {n} 个任务未在此摘要展开，可直接看下方卡片。',",
        "  focusReadOnlyHint: '本页只读', focusTitleConfigured: '关注指标（按设定顺序）',",
        "  focusTitleDefault: '系统占位指标（尚未由用户确认）', focusDefaultNote: '尚未配置用户关注指标：以下仅是系统默认占位，不代表项目目标或用户选择。',",
        "  focusNotePrefix: '备注：', focusUnreported: '未上报',",
        "  focusAwaitFinal: '等待最终结果', focusNotApplicable: '不适用（缺失）',",
        "}, { get: (t, k) => (k in t) ? t[k] : String(k) });",
        "const src = " + json.dumps(fn_src) + ";",
        "const api = new Function('h', 'T', src + '; return {fmtFocusNumber, focusMetricLabel, focusStageText, focusMissingText, FocusMetrics, focusSummaryJobs, FocusSummaryBar, statusMeta};')(h, T);",
        "const walk = (n, out = []) => { if (n == null) return out; if (Array.isArray(n)) { n.forEach(x => walk(x, out)); return out; } if (typeof n === 'object') { out.push(n); walk(n.children, out); } return out; };",
        "const txt = (n) => { if (n == null || n === true || n === false) return ''; if (typeof n === 'string' || typeof n === 'number') return String(n); if (Array.isArray(n)) return n.map(txt).join(' '); if (typeof n === 'object') return txt(n.children); return ''; };",
        "const cls = (n) => (n && n.props && String(n.props.className || '')) || '';",
        "const metric = (id, label, unit, category, available, value, stage, extra) => Object.assign({ id, label, label_zh: label, unit, category, available, value, source_stage: available ? 'live_step' : 'none', stage_label: stage, availability_zh: '可用性说明', reason: available ? null : (stage === '等待最终结果' ? 'awaiting_final_result' : (stage === '不适用（缺失）' ? 'not_applicable' : 'not_reported')) }, extra || {});",
        "const focus = (id, metrics, configured = true) => ({ schema_version: 'workbench.job_focus.v1', configured, source: configured ? 'job' : 'default', note: '测试备注', metrics });",
        "const job = (id, status, f, outcome) => ({ job_id: id, study_title: '隔离任务 ' + id, status, display_state: status, outcome: outcome || { grade: 'not_assessed' }, focus: f });",
        "const running = [1, 2, 3, 4].map(i => job('run' + i, 'running', focus('run' + i, [",
        "  metric('lift', '升力', 'N', 'force', false, null, '等待最终结果'),",
        "  metric('roll_moment', '横滚力矩 Mx', 'N·m', 'moment', true, 100 + i, '第 2 步实时', { source_stage: 'live_step', iteration: 2 }),",
        "])))" + ";",
        "const ended = [1, 2, 3, 4].map(i => job('end' + i, 'completed_with_warnings', focus('end' + i, [",
        "  metric('Cx', '轴向力系数 Cx', '1', 'coefficient', true, 0.036, '最终结果·仅终态', { source_stage: 'final_result' }),",
        "  metric('side_force', '侧向力', 'N', 'force', false, null, '不适用（缺失）'),",
        "] ), { grade: 'diagnostic_only' }));",
        "const out = {};",
        "const bar = api.FocusSummaryBar({ jobs: ended.concat(running), T });",
        "const barNodes = walk(bar);",
        "const rows = barNodes.filter(n => cls(n) === 'cfdwb-focus-sum-item');",
        "out.bar = { cls: cls(bar), rows: rows.length, ids: rows.map(n => n.props['data-job-id']), tones: rows.map(n => n.props['data-tone']), text: txt(bar), buttons: barNodes.filter(n => n.type === 'button' || n.type === 'input' || n.type === 'select' || n.type === 'textarea' || n.type === 'a').length, interactiveProps: barNodes.filter(n => n.props && (n.props.onClick || n.props.tabIndex != null || n.props.contentEditable != null)).length };",
        "const many = [",
        "  metric('lift', '升力', 'N', 'force', false, null, '等待最终结果'),",
        "  metric('roll_moment', '横滚力矩 Mx', 'N·m', 'moment', true, 7800, '第 2 步实时', { source_stage: 'live_step' }),",
        "  metric('Cx', '轴向力系数 Cx', '1', 'coefficient', true, 0.036, '最终结果·仅终态', { source_stage: 'final_result' }),",
        "  metric('side_force', '侧向力', 'N', 'force', false, null, '不适用（缺失）'),",
        "  metric('continuity', '连续性残差', '1', 'residual', false, null, '未上报'),",
        "  metric('nut', '湍流黏性残差', '1', 'residual', true, 0.00025, '第 2 步实时', { source_stage: 'live_step' }),",
        "];",
        "const fm = api.FocusMetrics({ focus: focus('m', many), T });",
        "const fmNodes = walk(fm);",
        "const items = fmNodes.filter(n => cls(n).startsWith('cfdwb-focus-item'));",
        "out.fm = { cls: cls(fm), count: items.length, ids: items.map(n => n.props['data-metric-id']), states: items.map(n => n.props['data-metric-state']), text: txt(fm), buttons: fmNodes.filter(n => n.type === 'button' || n.type === 'input' || n.type === 'select' || n.type === 'textarea' || n.type === 'a').length, interactiveProps: fmNodes.filter(n => n.props && (n.props.onClick || n.props.tabIndex != null || n.props.contentEditable != null)).length };",
        "out.fmNull = api.FocusMetrics({ focus: null, T });",
        "out.fmEmpty = api.FocusMetrics({ focus: focus('e', []), T });",
        "const defaultMetric = metric('continuity', '连续性残差', '1', 'residual', false, null, '未上报');",
        "const defaultFocus = focus('default', [defaultMetric], false);",
        "const fmDefault = api.FocusMetrics({ focus: defaultFocus, T });",
        "out.fmDefault = { cls: cls(fmDefault), text: txt(fmDefault) };",
        "out.barDefault = { text: txt(api.FocusSummaryBar({ jobs: [job('def1', 'running', defaultFocus)], T })) };",
        "out.barEmpty = { text: txt(api.FocusSummaryBar({ jobs: [job('defDone', 'completed', defaultFocus)], T })) };",
        "out.unit = [api.fmtFocusNumber(7800), api.fmtFocusNumber(0.036), api.fmtFocusNumber(0), api.fmtFocusNumber(null), api.fmtFocusNumber('oops')];",
        "process.stdout.write(JSON.stringify(out));",
    ])
    out = json.loads(_run_node_program(program))
    bar = out["bar"]
    bar_text = re.sub(r"\s+", " ", bar["text"])
    assert bar["cls"] == "cfdwb-focus-summary"
    assert bar["rows"] == 6 and bar["ids"] == ["run1", "run2", "run3", "run4", "end1", "end2"], bar
    assert bar["tones"] == ["run", "run", "run", "run", "diag", "diag"], bar
    assert "另有 2 个任务未在此摘要展开" in bar_text, bar_text
    assert "升力 等待最终结果" in bar_text and "横滚力矩 Mx 101 N·m · 第 2 步实时" in bar_text, bar_text
    assert "轴向力系数 Cx 0.036 · 最终结果·仅终态" in bar_text, bar_text
    assert "侧向力 不适用（缺失）" in bar_text, bar_text
    assert bar["buttons"] == 0 and bar["interactiveProps"] == 0, bar
    fm = out["fm"]
    fm_text = re.sub(r"\s+", " ", fm["text"])
    assert fm["cls"] == "cfdwb-focus-box" and fm["count"] == 4, fm
    assert fm["ids"] == ["lift", "roll_moment", "Cx", "side_force"], fm
    assert fm["states"] == ["missing", "available", "available", "missing"], fm
    assert "等待最终结果" in fm_text and "7800 N·m" in fm_text and "第 2 步实时" in fm_text, fm_text
    assert "0.036" in fm_text and "最终结果·仅终态" in fm_text and "不适用（缺失）" in fm_text, fm_text
    assert "未上报" not in fm_text and "湍流" not in fm_text, fm_text
    assert fm["buttons"] == 0 and fm["interactiveProps"] == 0, fm
    assert out["fmNull"] is None and out["fmEmpty"] is None
    fm_default = re.sub(r"\s+", " ", out["fmDefault"]["text"])
    assert out["fmDefault"]["cls"] == "cfdwb-focus-box", out["fmDefault"]
    assert "系统占位指标（尚未由用户确认）" in fm_default and "不代表项目目标或用户选择" in fm_default, fm_default
    assert "关注指标（按设定顺序）" not in fm_default, fm_default
    assert "占位提示：不代表项目目标或用户选择" in re.sub(r"\s+", " ", out["barDefault"]["text"]), out["barDefault"]
    assert "尚未配置提示" in re.sub(r"\s+", " ", out["barEmpty"]["text"]), out["barEmpty"]
    assert out["unit"] == ["7800", "0.036", "0", None, None], out["unit"]


# ---------------------------------------------------------------------------
# 9. Isolated headless-Edge overview scenario (own temp data/API/profile, never 8765)
# ---------------------------------------------------------------------------
def _make_focus_ui_fixtures(td: Path):
    store, data = td / "store", td / "data"
    ansr = data / "runs" / "ansr"
    ansr.mkdir(parents=True)
    store.mkdir()
    now = datetime.now(timezone.utc)
    ids = {
        "run": "qa_focus_run", "done": "qa_focus_done", "diag": "qa_focus_diag",
        "extra1": "qa_focus_extra1", "extra2": "qa_focus_extra2",
        "extra3": "qa_focus_extra3", "extra4": "qa_focus_extra4",
    }

    # 1) running job: real residual/force/moment samples at steps 1 and 2, no wind_N.
    w, iso, _ = _seed_running(store, ids["run"], study_id="study_qa_focus_run",
                              title="QA 隔离运行任务（焦点夹具）")
    for it, cont, fx, mx in ((1, 0.4, 50000.0, 8000.0), (2, 0.2, 48000.0, 7800.0)):
        w.sample_batch(
            residuals={"continuity": [cont], "energy": [0.3 - 0.05 * it],
                       "x-velocity": [0.5], "y-velocity": [0.4],
                       "z-velocity": [0.3], "nut": [2.5e-4]},
            iteration=it, ts=iso(20 - it),
            forces={"net_total": {"x": fx, "y": 410.5, "z": -320.25},
                    "CL": 0.42, "CD": 0.081, "forces_complete": True},
            moments={"net_total_moment": {"x": mx, "y": 1500.0, "z": 1400.0},
                     "moments_complete": True})
    w.heartbeat(ts=iso(1))

    # 2) strict, warning-free completed job with final artifacts (the only green card).
    rel_done = "runs/route_b/qa_focus_done_run"
    rd = data / rel_done
    rd.mkdir(parents=True)
    _write_json(rd / "qa_focus_done_snapshot.json", {
        "created_at": _iso_at(now, 5),
        "forces": {"body_N": {"Fx": 9100.0, "Fy": 300.0, "Fz": -250.0},
                   "wind_N": {"drag": 9100.0, "lift": 300.0, "side": None},
                   "forces_complete": True},
        "moments": {"body_Nm": {"Mx": 7100.0, "My": 1500.0, "Mz": 1400.0},
                    "moments_complete": True},
        "coefficients": {"CL": 0.42, "CD": 0.081}})
    _write_json(rd / "qa_focus_done_result.json", {
        "ok": True, "status": "completed", "finished_at": _iso_at(now, 5),
        "raw_forces": {"net": {"net-total-force-coeff": [0.036, 0.42, -0.0175]}},
        "forces": {"CL": 0.42, "CD": 0.081, "Cx": 0.999},
        "residuals_final": {"continuity": 0.055}})
    w, iso, _ = _seed_running(
        store, ids["done"], study_id="study_qa_focus_done",
        title="QA 严格收敛终态任务（焦点夹具）",
        meta_extra={"trial_output_ref": {"run_relpath": rel_done}})
    _finish_job(w, iso, "completed", ts_ago=5, outcome={
        "grade": "converged_unvalidated", "convergence_claimed": True,
        "verification_level": "strictly_converged"}, warnings=[],
        cleanup={"status": "done", "cleanup_ok": True, "residue_count": 0},
        iterations_completed=5, elapsed_s=18.5, finished_at=iso(5))

    # 3) completed-with-warnings diagnostic job with live-recorded samples only.
    w, iso, _ = _seed_running(store, ids["diag"], study_id="study_qa_focus_diag",
                              title="QA 诊断任务（焦点夹具，非严格收敛）")
    for it, cont, fx, mx in ((1, 0.35, 50000.0, 8000.0), (2, 0.25, 48000.0, 7900.0)):
        w.sample_batch(
            residuals={"continuity": [cont], "energy": [0.25], "x-velocity": [0.5],
                       "y-velocity": [0.4], "z-velocity": [0.3], "nut": [2.5e-4]},
            iteration=it, ts=iso(25 - it),
            forces={"net_total": {"x": fx, "y": 410.5, "z": -320.25},
                    "CL": 0.42, "CD": 0.081, "forces_complete": True},
            moments={"net_total_moment": {"x": mx, "y": 1510.0, "z": 1410.0},
                     "moments_complete": True})
    _finish_job(w, iso, "completed_with_warnings", ts_ago=6, outcome={
        "grade": "diagnostic_only", "convergence_claimed": False,
        "verification_level": "B1_SMOKE_PATH_DIAGNOSTIC_ONLY"},
        iterations_completed=2, finished_at=iso(6))

    # 4) reconstructed final-only diagnostic job (never live, never green).
    rel_recon = "runs/route_b/qa_focus_recon_run"
    rd = data / rel_recon
    rd.mkdir(parents=True)
    _write_json(rd / "qa_focus_recon_result.json", {
        "ok": True, "trial_id": "qa_focus_recon_trial",
        "status": "completed_with_warnings",
        "verification_level": "B1_SMOKE_PATH_DIAGNOSTIC_ONLY",
        "convergence_claimed": False, "iterations_completed": 0,
        "iterations_effective": 5, "started_at": _iso_at(now, 300),
        "finished_at": _iso_at(now, 7), "wall_time_s": 4.2,
        "limitations": ["合成诊断夹具，仅供隔离 UI 测试"],
        "residuals_final": {"continuity": 0.05}})
    _write_json(rd / "qa_focus_recon_snapshot.json", {
        "schema_version": "b1.snapshot.v1", "created_at": _iso_at(now, 7),
        "run": {"finished_at": _iso_at(now, 7)},
        "forces": {"body_N": {"Fx": 123.0, "Fy": 456.0, "Fz": -78.0},
                   "wind_N": {"lift": 55.5, "drag": 12.5, "side": None}},
        "moments": {"body_Nm": {"Mx": 7.5, "My": 1.5, "Mz": 2.5}},
        "coefficients": {"CL": 0.42, "CD": 0.081},
        "residuals": {"by_equation": {"continuity": [0.1, 0.05]}}})
    recon_id = "b1_final_" + hashlib.sha256(rel_recon.encode("utf-8")).hexdigest()[:12]
    ids["recon"] = recon_id

    # 5-8) extra queued configured jobs (visible RunCards, not a collapsed history tail)
    # so the 6-row summary must show an overflow hint while all 8 cards stay on screen.
    for idx, key in enumerate(("extra1", "extra2", "extra3", "extra4")):
        now_q = datetime.now(timezone.utc)
        meta_q = {
            "job_id": ids[key], "study_id": "study_" + ids[key], "route": "B",
            "study_title": "QA 补充任务 " + str(idx + 1) + "（焦点夹具）",
            "case_id": "case_" + ids[key],
            "goal_summary": "Isolated synthetic queued QA focus fixture",
            "owner_label": "qa",
        }
        wq = JP.ProgressWriter(store, meta=meta_q, clock=lambda: now_q - timedelta(seconds=1))
        assert not wq.errors, wq.errors
        wq.job_created(status="queued", ts=_iso_at(now_q, 60))

    cfg = {
        "version": 1,
        "jobs": {
            ids["run"]: {"metrics": ["lift", "roll_moment", "continuity", "CL"],
                         "note": "运行观察", "updated_at": "2026-12-20T01:00:00Z"},
            ids["done"]: {"metrics": ["Cx", "pitch_moment", "side_force", "energy"],
                          "note": "终态证据", "updated_at": "2026-12-20T01:01:00Z"},
            ids["diag"]: {"metrics": ["total_force_x", "yaw_moment", "drag", "nut"],
                          "note": "诊断样本", "updated_at": "2026-12-20T01:02:00Z"},
            ids["recon"]: {"metrics": ["continuity", "roll_moment", "lift", "side_force"],
                           "note": "仅最终态", "updated_at": "2026-12-20T01:03:00Z"},
            ids["extra1"]: {"metrics": ["drag", "CL"]},
            ids["extra2"]: {"metrics": ["nut"]},
            ids["extra3"]: {"metrics": ["total_force_y", "roll_moment"]},
            ids["extra4"]: {"metrics": ["side_force"]},
        },
        "studies": {}, "trials": {},
    }
    sidecar = td / "focus_sidecar.json"
    _write_json(sidecar, cfg)
    return {"store": store, "data": data, "ansr": ansr, "sidecar": sidecar,
            "ids": ids, "expected_ids": sorted(list(ids.values()))}


def _focus_ui_harness_html(api_port: int) -> str:
    return r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>CFD workbench focus UI QA isolated harness</title>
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
  var legacyMode = params.get('legacy') === '1';
  document.documentElement.lang = lang;
  var realFetch = window.fetch.bind(window);
  window.__QA_REQUESTS__ = [];
  window.fetch = function (url, options) {
    var u = String(url);
    var method = (options && options.method) || 'GET';
    if (u.indexOf('http://127.0.0.1:8765/api/') === 0) {
      u = 'http://127.0.0.1:' + API_PORT + u.slice('http://127.0.0.1:8765'.length);
    }
    window.__QA_REQUESTS__.push({ method: method, url: u });
    var p = realFetch(u, options);
    if (!legacyMode || u.indexOf('/api/jobs') < 0) return p;
    return p.then(function (resp) {
      return resp.clone().json().then(function (data) {
        if (data && Array.isArray(data.jobs)) data.jobs.forEach(function (j) { delete j.focus; });
        if (data && data.job) delete data.job.focus;
        if (data) delete data.focus;
        return new Response(JSON.stringify(data), { status: resp.status, headers: { 'Content-Type': 'application/json' } });
      }).catch(function () { return resp; });
    });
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


_FOCUS_BROWSER_DRIVER = r"""
import fs from 'node:fs';
import { spawn } from 'node:child_process';

const env = process.env;
const EDGE = env.QA_EDGE;
const HTTP_PORT = Number(env.QA_HTTP_PORT);
const CDP_PORT = Number(env.QA_CDP_PORT);
const OUT_JSON = env.QA_OUT_JSON;
const RUN_ID = env.QA_RUN_ID;
const DONE_ID = env.QA_DONE_ID;
const DIAG_ID = env.QA_DIAG_ID;
const RECON_ID = env.QA_RECON_ID;
const EXTRA_IDS = env.QA_EXTRA_IDS.split(',');
const BASE = 'http://127.0.0.1:' + HTTP_PORT;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const report = { checks: {}, failures: [], pageErrors: [], apiRequests: [], notes: [] };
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
let pageErrors = report.pageErrors;
let apiRequests = report.apiRequests;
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
    }
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  await send('Page.enable'); await send('Runtime.enable');
  await send('Log.enable'); await send('Network.enable');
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
const FORBIDDEN_BUTTON = /开始计算|批准|重试运行|取消任务|暂停任务|恢复运行|开始求解|删除任务|配置关注|设置关注|Approve|Retry compute|Cancel task|Start compute|Pause task|Resume task/;
const READY = "document.readyState==='complete' && !!document.querySelector('.cfdwb-root') && document.querySelectorAll('.cfdwb-jobs-jobcard, .cfdwb-run-card').length===8 && document.querySelectorAll('.cfdwb-focus-box').length===8 && !!document.querySelector('.cfdwb-focus-summary') && !document.querySelector('.cfdwb-jobs-skel')";
const READY_LEGACY = "document.readyState==='complete' && !!document.querySelector('.cfdwb-root') && document.querySelectorAll('.cfdwb-jobs-jobcard, .cfdwb-run-card').length===8 && !!document.querySelector('.cfdwb-run-card') && !!document.querySelector('.cfdwb-run-card .cfdwb-run-metrics') && !document.querySelector('.cfdwb-jobs-skel')";

try {
  send = await connect();
  await viewport(1440, 1000);
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await send('Page.navigate', { url: BASE + '/index.html?lang=zh-CN&t=' + Date.now() + '#tab=tasks' });
  await waitFor(READY);
  await sleep(500);

  const summary = await ev(`(() => {
    const summary = document.querySelector('.cfdwb-focus-summary');
    const items = [...document.querySelectorAll('.cfdwb-focus-sum-item')];
    const brief = document.querySelector('.cfdwb-brief');
    const h1 = document.querySelector('.cfdwb-h1') || document.querySelector('.cfdwb-topbar');
    const clean = (x) => x ? String(x.innerText || '').replace(/\\s+/g, ' ').trim() : '';
    const byId = (id) => items.find(x => x.getAttribute('data-job-id') === id);
    const runRow = byId(${JSON.stringify(RUN_ID)});
    const doneRow = byId(${JSON.stringify(DONE_ID)});
    const buttons = [...document.querySelectorAll('button')].map(b => clean(b));
    return {
      exists: !!summary, title: clean(summary && summary.querySelector('.cfdwb-focus-summary-title')),
      aria: summary ? summary.getAttribute('aria-label') : null,
      rows: items.length, ids: items.map(x => x.getAttribute('data-job-id')),
      focusables: summary ? summary.querySelectorAll('a,button,input,select,textarea,[tabindex],[role=button],[contenteditable]').length : -1,
      tabIndex: summary ? summary.tabIndex : null,
      summaryButtons: summary ? summary.querySelectorAll('button').length : -1,
      beforeBrief: !!(summary && brief && (summary.compareDocumentPosition(brief) & Node.DOCUMENT_POSITION_FOLLOWING)),
      afterHeader: !!(summary && h1 && (h1.compareDocumentPosition(summary) & Node.DOCUMENT_POSITION_FOLLOWING)),
      text: clean(summary), runText: clean(runRow), doneText: clean(doneRow),
      buttonsForbidden: buttons.filter(b => /开始计算|批准|重试运行|取消任务|暂停任务|恢复运行|开始求解|删除任务|配置关注|设置关注|Approve|Retry compute|Cancel task|Start compute|Pause task|Resume task/.test(b)),
      overflow: document.documentElement.scrollWidth - window.innerWidth,
    };
  })()`);
  check('summary_position_title_control_free_and_six_row_cap',
    summary.exists && summary.title === '当前关注' && summary.aria === '当前关注' &&
    summary.rows === 6 && summary.ids[0] === RUN_ID && summary.focusables === 0 &&
    summary.tabIndex === -1 && summary.summaryButtons === 0 && summary.beforeBrief === true &&
    summary.afterHeader === true && summary.buttonsForbidden.length === 0 && summary.overflow <= 1, summary);
  const srun = summary.runText, sdone = summary.doneText, stext = summary.text;
  check('summary_running_values_wait_na_and_lift_not_fx',
    srun.includes('升力 等待最终结果') && !srun.includes('48000') && !srun.includes('50000') &&
    srun.includes('横滚力矩 Mx 7800 N·m · 第 2 步实时') &&
    srun.includes('连续性残差 0.2 · 第 2 步实时') &&
    srun.includes('升力系数 CL 0.42 · 第 2 步实时'), { run: srun });
  check('summary_final_only_values_and_missing_states',
    sdone.includes('轴向力系数 Cx 0.036 · 最终结果·仅终态') &&
    sdone.includes('俯仰力矩 My 1500 N·m · 最终结果·仅终态') &&
    sdone.includes('侧向力 不适用（缺失）') && sdone.includes('能量残差 未上报'), { done: sdone });
  check('summary_overflow_hint_and_readonly_hint',
    stext.includes('另有 2 个任务未在此摘要展开') && stext.includes('除“选择关注指标”由你亲自确认保存外只读'), { text: stext });

  const cards = await ev(`(() => {
    const clean = (x) => x ? String(x.innerText || '').replace(/\\s+/g, ' ').trim() : '';
    const cards = [...document.querySelectorAll('.cfdwb-jobs-jobcard, .cfdwb-run-card')];
    const out = cards.map(c => {
      const jid = clean(c.querySelector('.cfdwb-job-id')) || clean(c.querySelector('.cfdwb-run-sub .mono'));
      const box = c.querySelector('.cfdwb-focus-box');
      const items = [...c.querySelectorAll('.cfdwb-focus-item')];
      return {
        jid, cls: String(c.className || ''), tone: c.getAttribute('data-tone'),
        box: !!box, boxClass: box ? String(box.className) : '',
        configured: box ? box.getAttribute('data-focus-configured') : null,
        count: items.length, ids: items.map(i => i.getAttribute('data-metric-id')),
        states: items.map(i => i.getAttribute('data-metric-state')),
        values: items.map(i => clean(i.querySelector('.cfdwb-focus-value'))),
        stages: items.map(i => clean(i.querySelector('.cfdwb-focus-stage'))),
        labels: items.map(i => clean(i.querySelector('.cfdwb-focus-label'))),
        badBoxClass: !!(box && /(?:tone-ok|\\bok\\b|\\bpass\\b)/.test(String(box.className || ''))),
        badItemClass: items.some(i => /(?:tone-ok|\\bok\\b|\\bpass\\b)/.test(String(i.className || ''))),
        pillOk: c.querySelectorAll('.cfdwb-jobs-pill.ok').length,
        pillClasses: [...c.querySelectorAll('.cfdwb-jobs-pill')].map(p => String(p.className || '')),
      };
    });
    return { count: cards.length, out, okCards: document.querySelectorAll('.cfdwb-jobs-jobcard.tone-ok, .cfdwb-run-card.tone-ok').length, pillOkTotal: document.querySelectorAll('.cfdwb-jobs-pill.ok').length };
  })()`);
  const byId = {};
  for (const row of cards.out) byId[row.jid] = row;
  const expectedIds = [RUN_ID, DONE_ID, DIAG_ID, RECON_ID, ...EXTRA_IDS].sort();
  const boxOk = (row, ids) => !!row && row.box === true && row.boxClass === 'cfdwb-focus-box' &&
    row.configured === 'true' && row.count === ids.length && JSON.stringify(row.ids) === JSON.stringify(ids) &&
    row.badBoxClass === false && row.badItemClass === false;
  const runRow = byId[RUN_ID], doneRow = byId[DONE_ID], diagRow = byId[DIAG_ID], reconRow = byId[RECON_ID];
  check('all_cards_have_neutral_focus_boxes_with_configured_order',
    cards.count === 8 && Object.keys(byId).sort().join(',') === expectedIds.join(',') &&
    boxOk(runRow, ['lift', 'roll_moment', 'continuity', 'CL']) &&
    boxOk(doneRow, ['Cx', 'pitch_moment', 'side_force', 'energy']) &&
    boxOk(diagRow, ['total_force_x', 'yaw_moment', 'drag', 'nut']) &&
    boxOk(reconRow, ['continuity', 'roll_moment', 'lift', 'side_force']) &&
    boxOk(byId[EXTRA_IDS[0]], ['drag', 'CL']) && boxOk(byId[EXTRA_IDS[1]], ['nut']) &&
    boxOk(byId[EXTRA_IDS[2]], ['total_force_y', 'roll_moment']) && boxOk(byId[EXTRA_IDS[3]], ['side_force']) &&
    cards.out.every(r => r.tone !== 'ok' || r.jid === DONE_ID), cards);
  check('running_focus_values_real_live_and_lift_missing_not_fx',
    runRow && runRow.values.join('|') === '等待最终结果|7800 N·m|0.2|0.42' &&
    runRow.states.join(',') === 'missing,available,available,available' &&
    runRow.stages[1] === '第 2 步实时' && runRow.stages[2] === '第 2 步实时' && runRow.stages[3] === '第 2 步实时' &&
    !runRow.values.join(' ').includes('48000') && runRow.labels.join('|').includes('升力'), runRow);
  check('strict_final_focus_values_cx_raw_source_and_missing_states',
    doneRow && doneRow.values.join('|') === '0.036|1500 N·m|不适用（缺失）|未上报' &&
    doneRow.states.join(',') === 'available,available,missing,missing' &&
    doneRow.stages[0] === '最终结果·仅终态' && doneRow.stages[1] === '最终结果·仅终态', doneRow);
  check('diagnostic_values_not_green_and_unreported_drag',
    diagRow && diagRow.values[0] === '48000 N' && diagRow.values[1] === '1410 N·m' &&
    diagRow.values[2] === '未上报' && diagRow.states.join(',') === 'available,available,missing,available' &&
    diagRow.stages[0] === '第 2 步实时' && diagRow.stages[1] === '第 2 步实时' &&
    !/tone-ok/.test(diagRow.cls) && !/\bok\b/.test(diagRow.pillClasses.join(' ')), diagRow);
  check('reconstructed_focus_labels_final_state_only_no_live',
    reconRow && reconRow.values.join('|') === '0.05|7.5 N·m|55.5 N|不适用（缺失）' &&
    reconRow.stages[0] === '最终结果·仅终态' && reconRow.stages[1] === '最终结果·仅终态' &&
    reconRow.stages[2] === '最终结果·仅终态' && !reconRow.stages[0].includes('实时') &&
    reconRow.stages[0].indexOf('第 ') < 0 && !/tone-ok/.test(reconRow.cls), reconRow);
  check('only_strict_warning_free_job_card_is_green',
    cards.okCards === 1 && /\btone-ok\b/.test(doneRow.cls) && doneRow.pillOk === 1 &&
    cards.pillOkTotal === 1 && !/tone-ok/.test(runRow.cls) && !/tone-ok/.test(diagRow.cls) &&
    !/tone-ok/.test(reconRow.cls) &&
    cards.out.filter(r => r.jid !== DONE_ID).every(r => r.pillOk === 0), {
      okCards: cards.okCards, pillOkTotal: cards.pillOkTotal,
      cards: cards.out.map(r => ({ jid: r.jid, cls: r.cls, pillOk: r.pillOk })) });

  const overflowExpr = `(() => { const vw = window.innerWidth; const bad = [...document.querySelectorAll('#root *')].filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && (r.right > vw + 1 || r.left < -1); }).slice(0, 8).map(el => (el.className && String(el.className).slice(0, 80)) || el.tagName); return { docOverflow: document.documentElement.scrollWidth - vw, badCount: bad.length, bad, summary: !!document.querySelector('.cfdwb-focus-summary'), boxes: document.querySelectorAll('.cfdwb-focus-box').length, cards: document.querySelectorAll('.cfdwb-jobs-jobcard, .cfdwb-run-card').length }; })()`;
  const d1440 = await ev(overflowExpr);
  check('desktop_1440_focus_no_overflow', d1440.docOverflow <= 1 && d1440.badCount === 0 && d1440.summary && d1440.boxes === 8, d1440);
  await viewport(390, 844); await sleep(350);
  const m390 = await ev(overflowExpr);
  check('mobile_390_focus_no_overflow', m390.docOverflow <= 1 && m390.badCount === 0 && m390.summary && m390.boxes === 8 && m390.cards === 8, m390);
  await viewport(320, 720); await sleep(350);
  const m320 = await ev(overflowExpr);
  check('mobile_320_focus_no_overflow', m320.docOverflow <= 1 && m320.badCount === 0 && m320.summary && m320.boxes === 8 && m320.cards === 8, m320);
  await viewport(1440, 1000); await sleep(200);

  // Legacy mock mode: API payloads have no focus, so old run-metrics fallback stays.
  await send('Page.navigate', { url: BASE + '/index.html?legacy=1&lang=zh-CN&t=' + Date.now() + '#tab=tasks' });
  await waitFor(READY_LEGACY);
  await sleep(500);
  const legacy = await ev(`(() => {
    const run = [...document.querySelectorAll('.cfdwb-run-card')].find(c => { const m = c.querySelector('.cfdwb-run-sub .mono'); return !!(m && m.innerText.trim() === ${JSON.stringify(RUN_ID)}); });
    const summary = document.querySelector('.cfdwb-focus-summary');
    const clean = (x) => x ? String(x.innerText || '').replace(/\\s+/g, ' ').trim() : '';
    return { cards: document.querySelectorAll('.cfdwb-jobs-jobcard, .cfdwb-run-card').length,
      focusBoxes: document.querySelectorAll('.cfdwb-focus-box').length,
      runMetrics: !!(run && run.querySelector('.cfdwb-run-metrics')),
      miniMetrics: run ? run.querySelectorAll('.cfdwb-mini-metric').length : 0,
      runFocus: !!(run && run.querySelector('.cfdwb-focus-box')),
      summary: !!summary, rows: document.querySelectorAll('.cfdwb-focus-sum-item').length,
      summaryText: clean(summary), overflow: document.documentElement.scrollWidth - window.innerWidth };
  })()`);
  check('legacy_payload_without_focus_keeps_run_metrics_fallback',
    legacy.cards === 8 && legacy.focusBoxes === 0 && legacy.runMetrics === true &&
    legacy.miniMetrics >= 2 && legacy.runFocus === false && legacy.rows === 0 &&
    legacy.overflow <= 1, legacy);

  const badMethods = apiRequests.filter(r => r.method !== 'GET');
  check('all_observed_api_requests_get_only', apiRequests.length > 0 && badMethods.length === 0, { total: apiRequests.length, bad: badMethods });
  check('no_page_errors', pageErrors.length === 0, pageErrors);
  await sleep(150);
  finish(report.failures.length === 0 && pageErrors.length === 0 ? 0 : 1);
} catch (e) {
  report.failures.push({ name: 'driver_exception', detail: String(e && e.stack || e) });
  try {
    if (send) report.notes.push(await ev("({body: String(document.body && document.body.innerText || '').slice(0, 1600), root: !!document.querySelector('.cfdwb-root'), cards: document.querySelectorAll('.cfdwb-jobs-jobcard, .cfdwb-run-card').length, boxes: document.querySelectorAll('.cfdwb-focus-box').length, summary: !!document.querySelector('.cfdwb-focus-summary'), skel: !!document.querySelector('.cfdwb-jobs-skel'), reqs: (window.__QA_REQUESTS__ || []).slice(-12)})"));
  } catch (diagErr) { report.notes.push('diag failed: ' + String(diagErr)); }
  report.pageErrors = pageErrors;
  report.apiRequests = apiRequests;
  finish(1);
} finally {
  try { if (ws) ws.close(); } catch (e) {}
  try { edge.kill(); } catch (e) {}
}
"""


def test_ui_browser_headless_edge_focus_overview_responsive():
    edge = TU.find_edge()
    react, react_dom = TU.find_react_assets()
    if not (TU.NODE and edge and react and react_dom):
        print("  SKIP focus browser scenario (needs node + Edge + bundled React runtime):",
              {"node": bool(TU.NODE), "edge": edge, "react": bool(react and react_dom)})
        return
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    with _scratch_tmp("ui_") as td, _env_clean():
        fx = _make_focus_ui_fixtures(td)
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
        api_srv = static_srv = None
        api_thread = static_thread = None
        try:
            with mock.patch.object(W, "_central_data_root", lambda *a, **k: fx["data"]), \
                 mock.patch.object(W, "_artifacts_overview", lambda limit=12: artifacts_fixture), \
                 mock.patch.object(W, "_env_overview", lambda: []), \
                 mock.patch.object(W, "_recent_runs", lambda limit=5: {"ok": True, "total": 0, "runs": []}), \
                 mock.patch.object(W, "examples", lambda: examples_fixture):
                sanity = W.jobs_list(status="all", limit=50)
                assert sanity["ok"] is True, sanity
                got_ids = sorted(j["job_id"] for j in sanity["jobs"])
                assert got_ids == fx["expected_ids"], (got_ids, fx["expected_ids"])
                assert len(sanity["jobs"]) == 8
                standard = next(j for j in sanity["jobs"] if j["job_id"] == fx["ids"]["run"])
                assert standard["focus"]["source"] == "job"
                api_srv = W.make_server("127.0.0.1", 0)
                api_port = api_srv.server_address[1]
                api_thread = threading.Thread(target=api_srv.serve_forever,
                                              kwargs={"poll_interval": 0.05}, daemon=True)
                api_thread.start()
                client_bytes = CLIENT.read_bytes()
                react_bytes = react.read_bytes()
                react_dom_bytes = react_dom.read_bytes()

                class Handler(BaseHTTPRequestHandler):
                    def log_message(self, fmt, *args):
                        pass

                    def do_GET(self):  # noqa: N802
                        path = self.path.split("?")[0]
                        if path in ("/", "/index.html"):
                            body, ctype = _focus_ui_harness_html(api_port).encode("utf-8"), "text/html; charset=utf-8"
                        elif path == "/client.js":
                            body, ctype = client_bytes, "text/javascript; charset=utf-8"
                        elif path == "/react.production.min.js":
                            body, ctype = react_bytes, "text/javascript; charset=utf-8"
                        elif path == "/react-dom.production.min.js":
                            body, ctype = react_dom_bytes, "text/javascript; charset=utf-8"
                        else:
                            self.send_response(404); self.end_headers(); return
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
                cdp_port = TU.free_port()
                driver = td / "focus_browser_driver.mjs"
                driver.write_text(_FOCUS_BROWSER_DRIVER, encoding="utf-8")
                out_json = td / "browser_report.json"
                browser_env = _scratch_env({
                    "QA_EDGE": edge, "QA_HTTP_PORT": str(http_port), "QA_CDP_PORT": str(cdp_port),
                    "QA_OUT_JSON": str(out_json), "QA_PROFILE_DIR": str(td / "edge-profile-focus"),
                    "QA_RUN_ID": fx["ids"]["run"], "QA_DONE_ID": fx["ids"]["done"],
                    "QA_DIAG_ID": fx["ids"]["diag"], "QA_RECON_ID": fx["ids"]["recon"],
                    "QA_EXTRA_IDS": ",".join(fx["ids"][k] for k in ("extra1", "extra2", "extra3", "extra4")),
                })
                try:
                    proc = subprocess.run([TU.NODE, str(driver)], cwd=str(td), env=browser_env,
                                          capture_output=True, text=True, encoding="utf-8",
                                          errors="replace", timeout=50)
                except subprocess.TimeoutExpired as exc:
                    raise AssertionError("focus browser scenario timed out: %s" % (exc,))
                report = None
                if out_json.is_file():
                    report = json.loads(out_json.read_text(encoding="utf-8"))
                assert report is not None, (
                    "focus browser driver produced no report\nSTDOUT:%s\nSTDERR:%s" % (
                        (proc.stdout or "")[-1500:], (proc.stderr or "")[-2500:]))
                failures = report.get("failures", [])
                checks = report.get("checks", {})
                assert proc.returncode == 0 and not failures, (
                    "focus browser scenario failed (exit %s): %s\nPAGE ERRORS: %s\nNOTES: %s\nSTDERR: %s" % (
                        proc.returncode, json.dumps(failures, ensure_ascii=False)[:4500],
                        json.dumps(report.get("pageErrors"), ensure_ascii=False)[:1500],
                        json.dumps(report.get("notes"), ensure_ascii=False)[:2500],
                        (proc.stderr or "")[-1000:]))
                assert not report.get("pageErrors"), report.get("pageErrors")
                required = (
                    "summary_position_title_control_free_and_six_row_cap",
                    "summary_running_values_wait_na_and_lift_not_fx",
                    "summary_final_only_values_and_missing_states",
                    "summary_overflow_hint_and_readonly_hint",
                    "all_cards_have_neutral_focus_boxes_with_configured_order",
                    "running_focus_values_real_live_and_lift_missing_not_fx",
                    "strict_final_focus_values_cx_raw_source_and_missing_states",
                    "diagnostic_values_not_green_and_unreported_drag",
                    "reconstructed_focus_labels_final_state_only_no_live",
                    "only_strict_warning_free_job_card_is_green",
                    "desktop_1440_focus_no_overflow", "mobile_390_focus_no_overflow",
                    "mobile_320_focus_no_overflow",
                    "legacy_payload_without_focus_keeps_run_metrics_fallback",
                    "all_observed_api_requests_get_only", "no_page_errors",
                )
                missing = [name for name in required
                           if not (isinstance(checks.get(name), dict) and checks[name].get("ok") is True)]
                assert not missing, ("focus browser checks missing/not ok", missing,
                                     json.dumps(checks, ensure_ascii=False)[:2500])
                print("  ok  focus browser scenario: %d checks passed (isolated API port %d, Edge headless, temp data)" % (
                    len(checks), api_port))
        finally:
            for srv in (static_srv, api_srv):
                if srv is not None:
                    try:
                        srv.shutdown()
                        srv.server_close()
                    except Exception:  # noqa: BLE001
                        pass
            for th in (static_thread, api_thread):
                if th is not None:
                    th.join(timeout=3)
        time.sleep(0.3)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        t0 = time.time()
        fn()
        print("  ok  %s (%.2fs)" % (fn.__name__, time.time() - t0))
    print("all job focus tests passed (%d)" % len(fns))
