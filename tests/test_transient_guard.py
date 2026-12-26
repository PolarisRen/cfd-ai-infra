# -*- coding: utf-8 -*-
"""Offline tests for transient_guard: no Fluent, fake sessions only.

Run: python tests/test_transient_guard.py
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cfdautopipe.tools as tools  # noqa: E402
from cfdautopipe import transient_guard as TG  # noqa: E402
from cfdautopipe.config import SimulationConfig  # noqa: E402


def _cfg(*, time_model="transient", name="guard_probe", output_dir="."):
    return SimulationConfig.from_dict({
        "name": name,
        "output_dir": str(output_dir),
        "case_file": "case.cas.h5",
        "fluid": {"time": time_model},
        "solve": {"max_iterations": 10, "transient_time_step": 0.05},
    })


# ---------------------------------------------------------------------------
# Pure preflight / clock checks
# ---------------------------------------------------------------------------
def test_preflight_blocks_transient_without_time_steps():
    out = TG.preflight_iterate(_cfg(time_model="transient"), n=20, time_steps=None)
    assert out["ok"] is False and out["code"] == "transient_time_steps_required", out
    assert out["time_model"] == "transient"
    assert "dual_time_iterate" in out["error"]
    assert "intent='inner_only'" in out["error"]


def test_preflight_routes_transient_advance_and_rejects_bad_counts():
    ok = TG.preflight_iterate(_cfg(time_model="transient"), n=20, time_steps=3)
    assert ok["ok"] is True and ok["mode"] == "transient_time_steps", ok
    assert ok["requires_clock_check"] is True
    for bad in (0, -1, True, "2.5", 1.5):
        out = TG.preflight_iterate(_cfg(time_model="transient"), n=20, time_steps=bad)
        assert out["ok"] is False and out["code"] == "invalid_time_steps", (bad, out)


def test_preflight_inner_only_is_explicit_and_warned():
    out = TG.preflight_iterate(_cfg(time_model="transient"), n=5, time_steps=None,
                               intent="inner_only")
    assert out["ok"] is True and out["mode"] == "inner_only", out
    assert out["requires_clock_check"] is False
    assert "inner_only_no_time_advance" in out["warnings"]
    conflict = TG.preflight_iterate(_cfg(time_model="transient"), n=5, time_steps=2,
                                    intent="inner_only")
    assert conflict["ok"] is False and conflict["code"] == "inner_only_with_time_steps"


def test_preflight_steady_and_unknown_paths():
    steady = TG.preflight_iterate(_cfg(time_model="steady"), n=5)
    assert steady["ok"] is True and steady["mode"] == "steady_iterate"
    with_steps = TG.preflight_iterate(_cfg(time_model="steady"), n=5, time_steps=2)
    assert with_steps["ok"] is True and with_steps["mode"] == "steady_iterate"
    assert "steady_time_steps_ignored" in with_steps["warnings"]
    unknown_legacy = TG.preflight_iterate(None, n=5)
    assert unknown_legacy["ok"] is True and unknown_legacy["mode"] == "steady_iterate"
    unknown_advance = TG.preflight_iterate(None, n=5, intent="advance_time")
    assert unknown_advance["ok"] is False
    assert unknown_advance["code"] == "time_steps_required_for_advance"


def test_resolve_time_model_from_cfg_and_live_session():
    assert TG.resolve_time_model(_cfg(time_model="transient")) == "transient"
    assert TG.resolve_time_model(_cfg(time_model="steady")) == "steady"
    live = SimpleNamespace(setup=SimpleNamespace(general=SimpleNamespace(
        solver=SimpleNamespace(time="unsteady-2nd-order"))))
    assert TG.resolve_time_model(live) == "transient"
    state_only = SimpleNamespace(setup=SimpleNamespace(general=SimpleNamespace(
        solver=SimpleNamespace(get_state=lambda: {"time": "steady"}))))
    assert TG.resolve_time_model(state_only) == "steady"
    assert TG.resolve_time_model(object()) is None


def test_check_clock_advance_allows_zero_start_but_not_stall():
    ok = TG.check_clock_advance(None, {"flow_time_s": 0.05, "time_step": 1})
    assert ok["ok"] is True and ok["baseline_used"] == "assumed_zero", ok
    frozen_from_zero = TG.check_clock_advance(
        None, {"flow_time_s": 0.0, "time_step": 0})
    assert frozen_from_zero["ok"] is False
    assert frozen_from_zero["code"] == "transient_clock_not_advanced"
    stepped = TG.check_clock_advance(
        {"flow_time_s": 0.0, "time_step": 0},
        {"flow_time_s": 0.10, "time_step": 2}, expected_steps=2)
    assert stepped["ok"] is True and stepped["delta_time_step"] == 2, stepped
    stalled = TG.check_clock_advance(
        {"flow_time_s": 0.10, "time_step": 2},
        {"flow_time_s": 0.10, "time_step": 2})
    assert stalled["ok"] is False and stalled["code"] == "transient_clock_not_advanced"
    backward = TG.check_clock_advance(
        {"flow_time_s": 0.10, "time_step": 2},
        {"flow_time_s": 0.05, "time_step": 3})
    assert backward["ok"] is False and backward["code"] == "transient_clock_not_advanced"
    short = TG.check_clock_advance(
        {"flow_time_s": 0.10, "time_step": 2},
        {"flow_time_s": 0.15, "time_step": 3}, expected_steps=2)
    assert short["ok"] is False and short["code"] == "transient_time_steps_incomplete"
    missing = TG.check_clock_advance(
        {"flow_time_s": 0.10, "time_step": 2}, {"flow_time_s": None, "time_step": None})
    assert missing["ok"] is False and missing["code"] == "transient_clock_unavailable"


# ---------------------------------------------------------------------------
# tools.iterate integration through a fake transient Fluent session
# ---------------------------------------------------------------------------
class _FakeTranscript:
    def __init__(self, owner):
        self.owner = owner
        self.cb = None

    def register_callback(self, cb):
        self.cb = cb
        return "cb"

    def unregister_callback(self, cb):
        self.cb = None

    def start(self):
        pass

    def stop(self):
        pass


class _FakeSolveTUI:
    def __init__(self, owner):
        self.owner = owner

    def iterate(self, n):
        self.owner.calls.append(("iterate", int(n)))
        self.owner._emit_residuals(int(n))

    def dual_time_iterate(self, n_steps, n_iter):
        self.owner.calls.append(("dual_time_iterate", int(n_steps), int(n_iter)))
        for _ in range(int(n_steps)):
            if self.owner.advance_clock:
                self.owner.clock_time += 0.05
                self.owner.clock_step += 1
            self.owner._emit_residuals(int(n_iter))
            if self.owner.emit_clock:
                self.owner._emit_clock()


class _FakeTransientSession:
    def __init__(self, *, time_enum="unsteady-1st-order", advance_clock=True,
                 emit_clock=True):
        self.calls = []
        self.clock_time = 0.0
        self.clock_step = 0
        self.advance_clock = advance_clock
        self.emit_clock = emit_clock
        self.transcript = _FakeTranscript(self)
        self.tui = SimpleNamespace(solve=_FakeSolveTUI(self))
        self.setup = SimpleNamespace(general=SimpleNamespace(
            solver=SimpleNamespace(time=time_enum)))

    def _emit_residuals(self, n):
        lines = ["  iter  continuity  x-velocity  y-velocity     time/iter"]
        for i in range(1, n + 1):
            lines.append(
                f"  {i:4d}  {0.5 / i:.4e}  {0.2 / i:.4e}  {0.1 / i:.4e}  0:00:01     {n - i}")
        for line in lines:
            if self.transcript.cb is not None:
                self.transcript.cb(line)

    def _emit_clock(self):
        if self.transcript.cb is not None:
            self.transcript.cb(
                f"Flow time = {self.clock_time:.6g}s, time step = {self.clock_step}")


def test_tools_blocks_transient_inner_only_without_time_steps():
    sess = _FakeTransientSession()
    res = tools.iterate(sess, 5)
    assert res["ok"] is False, res
    assert res["code"] == "transient_time_steps_required", res
    assert sess.calls == []
    assert res["data"]["guard"]["time_model"] == "transient"


def test_tools_transient_advance_uses_dual_time_and_tracks_clock():
    sess = _FakeTransientSession()
    res = tools.iterate(sess, 3, time_steps=2)
    assert res["ok"] is True, res
    assert sess.calls == [("dual_time_iterate", 2, 3)]
    assert res["data"]["mode"] == "transient_time_steps"
    assert res["data"]["flow_time_s"] == 0.1
    assert res["data"]["time_step"] == 2
    assert res["data"]["clock_check"]["ok"] is True
    assert res["data"]["clock_check"]["delta_time_step"] == 2

    res2 = tools.iterate(sess, 3, time_steps=1)
    assert res2["ok"] is True, res2
    assert sess.calls[-1] == ("dual_time_iterate", 1, 3)
    assert res2["data"]["time_step"] == 3
    check = res2["data"]["clock_check"]
    assert check["ok"] is True and check["baseline_used"] == "previous"
    assert check["delta_time_step"] == 1 and check["delta_flow_time_s"] > 0


def test_tools_transient_frozen_clock_fails_explicitly():
    frozen_from_zero = _FakeTransientSession(advance_clock=False)
    res = tools.iterate(frozen_from_zero, 3, time_steps=1)
    assert res["ok"] is False, res
    assert res["code"] == "transient_clock_not_advanced", res
    assert frozen_from_zero.calls == [("dual_time_iterate", 1, 3)]
    assert res["data"]["flow_time_s"] == 0.0 and res["data"]["time_step"] == 0
    assert res["data"]["clock_check"]["ok"] is False

    # Advance one good step, then freeze: the second batch must fail and the
    # ledger must stay at the last verified clock.
    sess = _FakeTransientSession()
    first = tools.iterate(sess, 2, time_steps=1)
    assert first["ok"] is True, first
    sess.advance_clock = False
    stalled = tools.iterate(sess, 2, time_steps=2)
    assert stalled["ok"] is False, stalled
    assert stalled["code"] == "transient_clock_not_advanced", stalled
    assert stalled["data"]["clock_check"]["before"]["time_step"] == 1
    assert stalled["data"]["clock_check"]["after"]["time_step"] == 1
    sess.advance_clock = True
    resumed = tools.iterate(sess, 2, time_steps=1)
    assert resumed["ok"] is True, resumed
    assert resumed["data"]["clock_check"]["before"]["time_step"] == 1
    assert resumed["data"]["clock_check"]["after"]["time_step"] == 2


def test_tools_transient_missing_clock_fails_closed():
    sess = _FakeTransientSession(emit_clock=False)
    res = tools.iterate(sess, 2, time_steps=1)
    assert res["ok"] is False, res
    assert res["code"] == "transient_clock_unavailable", res
    assert sess.calls == [("dual_time_iterate", 1, 2)]


def test_tools_explicit_inner_only_is_audited_not_time_advance():
    sess = _FakeTransientSession()
    res = tools.iterate(sess, 4, intent="inner_only")
    assert res["ok"] is True, res
    assert sess.calls == [("iterate", 4)]
    assert res["data"]["mode"] == "inner_only"
    assert "inner_only_no_time_advance" in res["data"]["warnings"]


def test_tools_steady_path_unchanged():
    sess = _FakeTransientSession(time_enum="steady")
    res = tools.iterate(sess, 4)
    assert res["ok"] is True, res
    assert sess.calls == [("iterate", 4)]
    assert res["data"]["mode"] == "steady_iterate"
    res2 = tools.iterate(sess, 4, time_steps=2)
    assert res2["ok"] is True, res2
    assert sess.calls == [("iterate", 4), ("iterate", 4)]
    assert "steady_time_steps_ignored" in res2["data"]["warnings"]


# ---------------------------------------------------------------------------
# Stateful guard with an injected stepping stub
# ---------------------------------------------------------------------------
class _StepStub:
    def __init__(self, *, dt=0.05, advance_per_batch=None):
        self.dt = dt
        self.advance_per_batch = advance_per_batch
        self.calls = []
        self.time = 0.0
        self.step = 0
        self.frozen = False

    def __call__(self, sess, n, *, time_steps=None, stall_timeout=None):
        self.calls.append({"n": int(n), "time_steps": time_steps,
                           "stall_timeout": stall_timeout})
        if time_steps is not None and not self.frozen:
            count = int(time_steps) if self.advance_per_batch is None else int(self.advance_per_batch)
            for _ in range(count):
                self.time += self.dt
                self.step += 1
        return {"ok": True, "status": "ok",
                "data": {"n": int(n), "time_steps": time_steps,
                         "flow_time_s": self.time, "time_step": self.step,
                         "residuals": {"continuity": [0.1]}}}


def test_guard_records_batches_and_fails_on_stall():
    stub = _StepStub()
    guard = TG.TransientStepGuard(fluid_time="transient", baseline=(0.0, 0),
                                  step_fn=stub)
    first = guard.advance(20, time_steps=2)
    assert first["ok"] is True, first
    assert stub.calls[-1]["time_steps"] == 2 and stub.calls[-1]["n"] == 20
    rec = guard.records[-1]
    assert rec["ok"] is True and rec["action"] == "advance"
    assert rec["requested_time_steps"] == 2 and rec["delta_time_step"] == 2
    assert rec["delta_flow_time_s"] > 0
    assert rec["clock_before"] == {"flow_time_s": 0.0, "time_step": 0}
    assert rec["clock_after"] == {"flow_time_s": 0.1, "time_step": 2}
    assert guard.last_clock == {"flow_time_s": 0.1, "time_step": 2}

    stub.frozen = True
    stalled = guard.advance(20, time_steps=1)
    assert stalled["ok"] is False, stalled
    assert stalled["code"] == "transient_clock_not_advanced", stalled
    assert stub.calls[-1]["time_steps"] == 1
    assert guard.records[-1]["ok"] is False
    # A frozen batch must not silently reset the baseline to the frozen clock.
    assert guard.last_clock == {"flow_time_s": 0.1, "time_step": 2}
    assert stub.time == 0.1
    snapshot = guard.snapshot()
    assert snapshot["schema"] == TG.GUARD_SNAPSHOT_SCHEMA
    assert len(snapshot["records"]) == 2
    json.dumps(snapshot, allow_nan=False)


def test_guard_blocks_none_time_steps_without_calling_solver():
    stub = _StepStub()
    guard = TG.TransientStepGuard(fluid_time="transient", step_fn=stub)
    out = guard.advance(20)
    assert out["ok"] is False and out["code"] == "transient_time_steps_required", out
    assert stub.calls == []
    assert guard.records[-1]["ok"] is False


def test_guard_detects_incomplete_batch():
    stub = _StepStub(advance_per_batch=1)
    guard = TG.TransientStepGuard(fluid_time="transient", baseline=(0.0, 0),
                                  step_fn=stub)
    out = guard.advance(10, time_steps=3)
    assert out["ok"] is False and out["code"] == "transient_time_steps_incomplete", out
    assert guard.last_clock == {"flow_time_s": 0.0, "time_step": 0}


def test_guard_inner_only_warns_and_never_advances():
    stub = _StepStub()
    guard = TG.TransientStepGuard(fluid_time="transient", baseline=(0.0, 0),
                                  step_fn=stub)
    out = guard.inner_only(7)
    assert out["ok"] is True, out
    assert out["data"]["warnings"] == ["inner_only_no_time_advance"]
    assert out["data"]["time_advanced"] is False
    assert guard.records[-1]["action"] == "inner_only"
    assert "inner_only_no_time_advance" in guard.records[-1]["warnings"]
    assert guard.last_clock == {"flow_time_s": 0.0, "time_step": 0}


# ---------------------------------------------------------------------------
# Resolved configuration snapshot
# ---------------------------------------------------------------------------
def test_resolved_config_snapshot_is_stable_and_hashes_files():
    with tempfile.TemporaryDirectory(prefix="cfd_cfg_snap_") as td:
        root = Path(td)
        mesh = root / "mesh.bin"
        mesh.write_bytes(b"mesh-content")
        cfgfile = root / "case.jou"
        cfgfile.write_text("solve/dual-time-iterate 10 20\n", encoding="utf-8")
        missing = root / "not-yet-written.h5"
        cfg = _cfg(time_model="transient", output_dir=root)
        readback = {
            "solver": {"type": "pressure-based", "time": "transient"},
            "materials": {"air": {"density": "ideal-gas", "viscosity": "sutherland"}},
            "boundaries": {"farfield": {"type": "pressure-far-field", "mach": 0.15}},
            "reference": {"area": 1.0, "velocity": 52.08},
            "discretization": {"pressure": "second-order"},
            "turbulence": {"model": "k-omega-sst", "ti": 0.00052, "viscosity_ratio": 0.009},
            "odd_float": float("nan"),
        }
        files = {"mesh": mesh, "journal": cfgfile, "case": missing}
        kwargs = dict(readback=readback, files=files,
                      software={"fluent": "2025 R1", "cfdautopipe": "test-version"},
                      timestamp="2026-12-26T00:00:00+00:00",
                      metadata={"purpose": "unit-test"})
        snap1 = TG.build_resolved_config_snapshot(cfg, **kwargs)
        snap2 = TG.build_resolved_config_snapshot(cfg, **kwargs)
        assert snap1 == snap2
        assert snap1["schema"] == TG.RESOLVED_CONFIG_SCHEMA
        assert snap1["created_at"] == "2026-12-26T00:00:00+00:00"
        assert snap1["time_model"] == "transient"
        assert snap1["software"]["fluent"] == "2025 R1"
        assert snap1["software"]["cfdautopipe"] == "test-version"
        assert "python" in snap1["software"] and "platform" in snap1["software"]
        assert snap1["config"]["name"] == "guard_probe"
        assert snap1["config"]["fluid"]["time"] == "transient"
        assert snap1["config"]["solve"]["transient_time_step"] == 0.05
        assert snap1["config"]["output_dir"] == str(root)
        assert snap1["runtime_readback"]["turbulence"]["ti"] == 0.00052
        assert snap1["runtime_readback"]["odd_float"] is None
        entries = {entry["label"]: entry for entry in snap1["files"]}
        assert list(entries) == ["case", "journal", "mesh"]  # sorted by label
        assert entries["mesh"]["exists"] is True
        assert entries["mesh"]["bytes"] == len(b"mesh-content")
        assert entries["mesh"]["sha256"] == hashlib.sha256(b"mesh-content").hexdigest()
        assert entries["case"]["exists"] is False
        assert entries["case"]["sha256"] is None and entries["case"]["bytes"] is None
        assert snap1["metadata"] == {"purpose": "unit-test"}
        # Strict JSON round trip (NaN was normalised to null, not emitted).
        text = json.dumps(snap1, ensure_ascii=False, sort_keys=True, allow_nan=False)
        assert json.loads(text) == snap1

        target = root / "artifacts" / "resolved_config.json"
        written = TG.write_resolved_config_snapshot(target, cfg, **kwargs)
        assert written == str(target)
        assert target.is_file()
        on_disk = json.loads(target.read_text(encoding="utf-8"))
        assert on_disk == snap1
        # Rewriting is atomic and keeps the same content with the same inputs.
        first_text = target.read_text(encoding="utf-8")
        TG.write_resolved_config_snapshot(target, cfg, **kwargs)
        assert target.read_text(encoding="utf-8") == first_text
        # No temp file left behind.
        assert not list(target.parent.glob(".resolved_config_*.tmp"))


def test_snapshot_default_timestamp_and_mapping_config():
    cfg_dict = {"name": "m", "fluid": {"time": "steady"}, "solve": {"max_iterations": 4}}
    snap = TG.build_resolved_config_snapshot(cfg_dict, timestamp="2026-01-02T03:04:05+00:00")
    assert snap["time_model"] == "steady"
    assert snap["runtime_readback"] == {}
    assert snap["files"] == [] and snap["metadata"] == {}
    live = TG.build_resolved_config_snapshot(cfg_dict)
    assert live["created_at"].endswith("+00:00")
    assert "T" in live["created_at"]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all transient-guard tests passed ({len(fns)})")
