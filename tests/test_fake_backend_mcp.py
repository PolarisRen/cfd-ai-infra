"""MCP behavior under the fake/no-ANSYS environment.

# layer: fake-integration

Run: python tests/test_fake_backend_mcp.py
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from _harness import base_config_dict, isolated_env, skip  # noqa: E402

try:
    from mcp.server.fastmcp import FastMCP  # noqa: F401
except Exception:  # noqa: BLE001
    try:
        import mcp  # noqa: F401
    except Exception as exc:  # optional extra
        skip(f"optional dependency mcp is not installed: {exc}")


def _call_tool(mcp_obj, name, **kwargs):
    result = asyncio.run(mcp_obj.call_tool(name, kwargs))
    # newer MCP returns a list of content blocks or a tuple (content, structured)
    if isinstance(result, tuple):
        result = result[0]
    if isinstance(result, list):
        texts = [getattr(item, "text", None) or (item.get("text") if isinstance(item, dict) else None)
                 for item in result]
        payload = next((t for t in texts if t), None)
        if payload is not None:
            return json.loads(payload)
    if hasattr(result, "content"):
        for item in result.content:
            text = getattr(item, "text", None)
            if text:
                return json.loads(text)
    return result


def _approval_for(cfg):
    from cfdautopipe import run_approval as RA

    return RA.create_approval(cfg, approved_by="fake-backend-test", source="user_conversation")


def test_mcp_fake_run_case_and_gates():
    from cfdautopipe import mcp_server

    with tempfile.TemporaryDirectory() as td:
        with isolated_env(td, CFDAUTOPIPE_SOLVER_BACKEND="fake",
                          CFDAUTOPIPE_FAKE_SCENARIO="steady_converge",
                          CFDAUTOPIPE_MCP_ALLOW_ANY="1"):
            os.environ["CFDAUTOPIPE_MCP_ALLOW_ANY"] = "1"
            from cfdautopipe import solver_backend as SB  # noqa: F401

            data = base_config_dict(td, name="mcp_fake", geometry={"reference_length": 1.0})
            data["report"] = {"auto": False}
            yaml_path = Path(td) / "mcp.yaml"
            yaml_path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                                 encoding="utf-8")
            ready = _call_tool(mcp_server.mcp, "check_yaml_ready", yaml_path=str(yaml_path))
            assert ready.get("ok") is True, ready
            out = _call_tool(mcp_server.mcp, "run_case", yaml_path=str(yaml_path),
                             reference_length=1.0, max_iterations=10,
                             timeout_s=60.0, approve=True, approved_by="fake-test")
            assert out.get("ok") is True, out
            assert out.get("simulated") is True and out.get("backend") == "fake", out
            assert out.get("scenario") == "steady_converge"
            # heavy gate still refuses when disabled
            os.environ["CFDAUTOPIPE_MCP_DISABLE_HEAVY"] = "1"
            try:
                blocked = _call_tool(mcp_server.mcp, "run_case",
                                     yaml_path=str(yaml_path),
                                     reference_length=1.0, max_iterations=5)
                assert blocked.get("ok") is False, blocked
                assert "needs_user_approval" in json.dumps(blocked), blocked
            finally:
                os.environ.pop("CFDAUTOPIPE_MCP_DISABLE_HEAVY", None)
            rows = _call_tool(mcp_server.mcp, "list_runs", limit=5)
            assert rows.get("ok") is True, rows
            assert rows["runs"], rows
            assert rows["runs"][-1].get("simulated") is True, rows


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all fake-backend MCP tests passed ({len(fns)})")
