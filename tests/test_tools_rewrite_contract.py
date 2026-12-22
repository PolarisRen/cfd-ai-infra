"""Contract tests for the rewritten tools helpers (offline, fake sessions only).

Covers plan execution details (stop/heal/pause/hooks/argument binding/residual
persistence), boundary skip policy and live transcript rebound detection.

Run: python tests/test_tools_rewrite_contract.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import types
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cfdautopipe.tools as tools  # noqa: E402
from cfdautopipe.errors import ToolError  # noqa: E402


def test_apply_plan_validate_and_stop_policy():
    calls = []

    def ok_tool(sess, value):
        calls.append(value)
        return tools._ok(value)

    def bad_tool(sess):
        return tools._err(ValueError("boom"))

    tools.TOOLS["_rw_ok"] = ok_tool
    tools.TOOLS["_rw_bad"] = bad_tool
    plan = [
        {"tool": "_rw_ok", "args": {"value": "a"}},
        {"tool": "_rw_bad", "args": {}},
        {"tool": "_rw_ok", "args": {"value": "b"}},
    ]
    try:
        stopped = tools.apply_plan(None, plan, heal=False)
        assert len(stopped) == 2 and stopped[0]["ok"] and not stopped[1]["ok"]
        assert calls == ["a"]
        continued = tools.apply_plan(None, plan, heal=False,
                                     stop_on_error=False)
        assert len(continued) == 3 and continued[2]["ok"] is True
        assert calls == ["a", "a", "b"]
        try:
            tools.apply_plan(None, [{"tool": "_rw_missing", "args": {}}])
        except ToolError:
            pass
        else:
            raise AssertionError("unknown tool must fail validation")
    finally:
        tools.TOOLS.pop("_rw_ok", None)
        tools.TOOLS.pop("_rw_bad", None)


def test_apply_plan_binds_string_outputs_and_handles_hooks():
    received = []

    def producer(sess):
        return tools._ok("made-value")

    def consumer(sess, text=None):
        received.append(text)
        return tools._ok("done")

    tools.TOOLS["_rw_producer"] = producer
    tools.TOOLS["_rw_consumer"] = consumer
    hook_calls = []

    def noisy_hook(step, res):
        hook_calls.append((step["tool"], res["ok"]))
        if len(hook_calls) == 1:
            raise RuntimeError("hook failure must not abort the plan")

    plan = [
        {"tool": "_rw_producer", "args": {}},
        {"tool": "_rw_consumer", "args": {"text": "$_rw_producer"}},
        {"tool": "_rw_consumer", "args": {"text": "$unknown_output"}},
        {"tool": "_rw_consumer", "args": None},
    ]
    try:
        results = tools.apply_plan(None, plan, heal=False, on_step=noisy_hook)
    finally:
        tools.TOOLS.pop("_rw_producer", None)
        tools.TOOLS.pop("_rw_consumer", None)
    assert len(results) == 4 and all(r["ok"] for r in results)
    assert received == ["made-value", "$unknown_output", None]
    assert len(hook_calls) == 4


def test_apply_plan_heals_once_and_reports_flag():
    original = tools.set_material_ideal_gas
    heal_calls = []
    attempts = []

    def fake_ideal_gas(sess, material="air"):
        heal_calls.append(sess)
        return tools._ok(material)

    def flaky(sess):
        attempts.append(len(attempts) + 1)
        if len(attempts) == 1:
            return tools._err(RuntimeError("material must be ideal gas"))
        return tools._ok("recovered")

    tools.set_material_ideal_gas = fake_ideal_gas
    tools.TOOLS["_rw_flaky"] = flaky
    try:
        healed = tools.apply_plan("fake-session",
                                  [{"tool": "_rw_flaky", "args": {}}])
        assert healed[0]["ok"] is True and healed[0]["healed"] is True
        assert healed[0]["data"] == "recovered"
        assert heal_calls == ["fake-session"] and attempts == [1, 2]
        attempts.clear()
        plain = tools.apply_plan("fake-session",
                                 [{"tool": "_rw_flaky", "args": {}}],
                                 heal=False)
        assert plain[0]["ok"] is False and "healed" not in plain[0]
        assert attempts == [1] and heal_calls == ["fake-session"]
    finally:
        tools.set_material_ideal_gas = original
        tools.TOOLS.pop("_rw_flaky", None)


def test_heal_rules_directly():
    original = tools.set_material_ideal_gas
    replies = [True, False]

    def fake_ideal_gas(sess, material="air"):
        return {"ok": replies.pop(0)}

    tools.set_material_ideal_gas = fake_ideal_gas
    try:
        assert tools._heal(None, {}, "pressure-far-field needs ideal gas") is True
        assert tools._heal(None, {}, "Ideal Gas required") is False
    finally:
        tools.set_material_ideal_gas = original
    with tempfile.TemporaryDirectory() as td:
        target = Path(td) / "nested" / "deeper" / "out.cas.h5"
        step = {"tool": "write_case", "args": {"path": str(target)}}
        assert tools._heal(None, step, "cannot open file") is True
        assert target.parent.is_dir()
    assert tools._heal(None, {"args": {}}, "No such file") is False
    assert tools._heal(None, {}, "already exists") is True
    assert tools._heal(None, {}, "unrelated failure") is False


def test_apply_plan_pause_hook_and_residual_file():
    with tempfile.TemporaryDirectory() as td:
        cfg = types.SimpleNamespace(output_dir=td, name="case")
        seen = []
        sleeps = []
        original_iterate = tools.TOOLS["iterate"]
        original_sleep = tools.time.sleep

        class _Event:
            def __init__(self):
                self.checks = 0

            def is_set(self):
                self.checks += 1
                return self.checks <= 2

        def fake_iterate(sess, n):
            return tools._ok({"n": int(n),
                              "residuals": {"continuity": [1.0, 0.25]}})

        def on_step(step, res):
            seen.append((step["tool"], list(res.get("files") or [])))

        tools.TOOLS["iterate"] = fake_iterate
        tools.time.sleep = lambda seconds: sleeps.append(seconds)
        try:
            results = tools.apply_plan(
                None, [{"tool": "iterate", "args": {"n": 2}}],
                heal=False, pause_event=_Event(), on_step=on_step, cfg=cfg)
        finally:
            tools.TOOLS["iterate"] = original_iterate
            tools.time.sleep = original_sleep
        residual_file = Path(td) / "case_residuals.json"
        assert results[0]["ok"] is True
        assert sleeps == [tools._PAUSE_POLL_SECONDS] * 2
        assert seen and seen[0][0] == "iterate"
        assert seen[0][1] == [str(residual_file)]
        assert json.loads(residual_file.read_text(encoding="utf-8")) == {
            "continuity": [1.0, 0.25]}


def test_capture_iterate_live_continuity_rebound():
    from cfdautopipe import convergence

    class _Transcript:
        def __init__(self):
            self.cb = None
            self.stopped = False
            self.unregistered = None

        def register_callback(self, cb):
            self.cb = cb
            return "token-1"

        def start(self):
            self.cb(" iter  continuity  x-velocity")
            self.cb("    1  1.0e+00  2.0e+00")

        def stop(self):
            self.stopped = True

        def unregister_callback(self, token):
            self.unregistered = token

    transcript = _Transcript()

    class _Solve:
        def iterate(self, n):
            pass

    sess = types.SimpleNamespace(
        transcript=transcript,
        tui=types.SimpleNamespace(solve=_Solve()))
    reclaimed = threading.Event()
    with mock.patch.object(convergence, "check_divergence",
                           return_value=True), \
            mock.patch.object(tools, "_reclaim_session",
                              side_effect=lambda s: reclaimed.set()):
        cap = tools._capture_iterate(sess, 3)
    assert reclaimed.wait(1.0), "live rebound must schedule session reclaim"
    assert cap["diverged"] is True
    assert "live_continuity_rebound" in cap["divergence"]
    assert cap["source"] == "transcript"
    assert cap["residuals"]["continuity"] == [1.0]
    assert transcript.stopped is True and transcript.unregistered == "token-1"


def test_set_boundary_missing_policy_and_forced_retype():
    from cfdautopipe import boundary

    fake_sess = types.SimpleNamespace(
        setup=types.SimpleNamespace(boundary_conditions=object()))
    with mock.patch.object(boundary, "resolve_zone_name", return_value=None):
        failed = tools.set_boundary(
            fake_sess, "ghost", {"type": "velocity-inlet"})
        assert failed["ok"] is False
        assert "refusing to skip" in failed["error"]
        fake_sess._cfa_missing_policy = "skip"
        fake_sess._cfa_missing_names = ["ghost*"]
        skipped = tools.set_boundary(
            fake_sess, "ghost-wall", {"type": "velocity-inlet"})
        assert skipped["ok"] is True
        assert skipped["data"] == {
            "zone": "ghost-wall", "type": "velocity-inlet",
            "skipped": "missing boundary (policy=skip)"}
        assert fake_sess._cfa_skipped_boundaries == ["ghost-wall"]
        fake_sess._cfa_missing_names = ["inlet"]
        denied = tools.set_boundary(
            fake_sess, "ghost-wall", {"type": "velocity-inlet"})
        assert denied["ok"] is False
    live_sess = types.SimpleNamespace(
        setup=types.SimpleNamespace(boundary_conditions=object()))
    captured = []

    def fake_apply(sess, live, spec):
        captured.append((live, dict(spec)))
        return spec["type"]

    with mock.patch.object(boundary, "resolve_zone_name",
                           return_value="live-sym"), \
            mock.patch.object(boundary, "apply_boundary", side_effect=fake_apply):
        spec = {"type": "symmetry"}
        result = tools.set_boundary(live_sess, "sym", spec)
        assert result["ok"] is True and result["data"]["zone"] == "live-sym"
        assert captured[-1][1]["retype"] is True
        assert spec == {"type": "symmetry"}
        tools.set_boundary(live_sess, "inlet", {"type": "velocity-inlet"})
        assert "retype" not in captured[-1][1]


def test_list_zones_merges_families_and_members():
    class _Families:
        child_names = ["wall", "velocity_inlet"]

        def __call__(self):
            return list(self.child_names) + ["broken"]

        def wall(self):
            return ["wall-b", "wall-a"]

        def velocity_inlet(self):
            return ["inlet"]

        @property
        def broken(self):
            raise RuntimeError("unreadable family")

    sess = types.SimpleNamespace(
        setup=types.SimpleNamespace(boundary_conditions=_Families()))
    result = tools.list_zones(sess)
    assert result["ok"] is True
    assert result["data"] == sorted(
        {"wall", "velocity_inlet", "broken", "wall-a", "wall-b", "inlet"})


if __name__ == "__main__":
    fns = [value for name, value in sorted(globals().items())
           if name.startswith("test_") and callable(value)]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all tools rewrite-contract tests passed ({len(fns)})")
