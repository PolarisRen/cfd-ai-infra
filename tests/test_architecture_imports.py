"""Architecture guard for the slim CFDAutoPipe (docs/架构_V4.0.md).

Prevents the removed AI/agent/chat stack, duplicate report/schema protocols,
legacy previews and probe harnesses from silently creeping back into the
active runtime. Historical copies live in the external archive, not here.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Import paths that must never appear in active runtime code again.
BANNED_IMPORTS = {
    "cfdautopipe.agent", "cfdautopipe.autonomy", "cfdautopipe.advisor",
    "cfdautopipe.form_map", "cfdautopipe.knowledge", "cfdautopipe.skills",
    "cfdautopipe.self_knowledge", "cfdautopipe.llm", "cfdautopipe.llm_config",
    "cfdautopipe.llm_usage", "cfdautopipe.monitors", "cfdautopipe.monitors_fixture",
    "cfdautopipe.visualizer", "cfdautopipe.domain_generator", "cfdautopipe.state",
    "cfdautopipe.drivers.workbench", "cfdautopipe.report_plugin",
    "webui.chat", "webui.preview3d", "report_plugin",
}
BANNED_TOP_IMPORTS = {"openai", "docxtpl", "report_plugin"}

# Files/dirs removed by the V4.0 slimming; reading a missing one is a regression.
REMOVED_PATHS = [
    "cfdautopipe/agent.py", "cfdautopipe/autonomy.py", "cfdautopipe/advisor.py",
    "cfdautopipe/form_map.py", "cfdautopipe/knowledge.py", "cfdautopipe/skills.py",
    "cfdautopipe/self_knowledge.py", "cfdautopipe/llm_config.py", "cfdautopipe/llm_usage.py",
    "cfdautopipe/llm", "cfdautopipe/monitors.py", "cfdautopipe/monitors_fixture.py",
    "cfdautopipe/visualizer.py", "cfdautopipe/domain_generator.py", "cfdautopipe/state.py",
    "cfdautopipe/drivers/workbench.py", "webui/chat.py", "webui/preview3d.py",
    "report_plugin", "schema", "tools",
]

# Thin MCP boundary: only these workflow tools may be exposed.
MCP_ALLOWED_TOOLS = {
    "detect_env", "check_yaml_ready", "run_case", "render_flow_image",
    "generate_report", "list_runs", "read_geometry", "search_knowledge",
    "get_platform_capabilities", "estimate_boundary_layer_yplus",
    "describe_yplus_inputs", "get_arl4929_reference",
    "plan_arl4929_validation", "get_cfd_workflow_guide",
    "get_batch_progress",
}


def _active_py_files():
    for sub in ("cfdautopipe", "webui"):
        for p in (ROOT / sub).rglob("*.py"):
            yield p


def _imports(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out.append(a.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                out.append(node.module)
                if node.module == "cfdautopipe":
                    out.extend("cfdautopipe." + a.name for a in node.names)
    return out


def test_no_removed_runtime_modules_reintroduced():
    bad = []
    for rel in REMOVED_PATHS:
        if (ROOT / rel).exists():
            bad.append(rel)
    assert not bad, "removed architecture layers reappeared (archive, do not re-add):\n  " + "\n  ".join(bad)


def test_no_banned_imports_in_runtime_code():
    bad = []
    for p in _active_py_files():
        rel = p.relative_to(ROOT).as_posix()
        for mod in _imports(p):
            top = mod.split(".")[0]
            if mod in BANNED_IMPORTS or top in BANNED_TOP_IMPORTS:
                bad.append(f"{rel}: {mod}")
            elif any(mod == b or mod.startswith(b + ".") for b in BANNED_IMPORTS):
                bad.append(f"{rel}: {mod}")
    assert not bad, "banned AI/legacy/protocol imports in runtime:\n  " + "\n  ".join(sorted(set(bad)))


def test_mcp_surface_is_thin():
    p = ROOT / "cfdautopipe" / "mcp_server.py"
    tree = ast.parse(p.read_text(encoding="utf-8"))
    found = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            decs = [ast.unparse(d) for d in n.decorator_list]
            if any(d.endswith("mcp.tool()") or "mcp.tool(" in d for d in decs):
                found.add(n.name)
    assert found == MCP_ALLOWED_TOOLS, f"MCP tool surface changed: {sorted(found)} vs {sorted(MCP_ALLOWED_TOOLS)}"


def test_pyproject_has_no_llm_extra_or_openai_dependency():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "openai" not in text.lower(), "openai must not be a platform dependency"
    assert "[project.optional-dependencies]" in text
    # an `llm = [...]` extra key must not come back
    import re
    assert not re.search(r"^\s*llm\s*=\s*\[", text, re.M), "removed llm extra reappeared"


if __name__ == "__main__":
    test_no_removed_runtime_modules_reintroduced()
    print("ok  removed layers stay removed")
    test_no_banned_imports_in_runtime_code()
    print("ok  runtime imports clean")
    test_mcp_surface_is_thin()
    print("ok  MCP surface is the 15-tool thin set")
    test_pyproject_has_no_llm_extra_or_openai_dependency()
    print("ok  no openai/llm extra")
    print("all architecture import guards passed")
