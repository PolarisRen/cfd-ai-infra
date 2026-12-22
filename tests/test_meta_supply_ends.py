"""Meta-test: no built-in LLM supply end may reappear in the active package.

CFDAutoPipe no longer embeds an advisor/agent/LLM planner: external LLMs/agents
connect through the thin MCP adapter, the CLI and the evidence knowledge base.
This lock keeps the removed supply ends from silently growing back: no module
under ``cfdautopipe/`` may make a JSON-mode ``.create(response_format=...)``
LLM call. (The check is AST symbol-based - comments do not matter.)

Run: python tests/test_meta_supply_ends.py
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "cfdautopipe"


def _rel(p: Path) -> str:
    return str(p.relative_to(ROOT)).replace("\\", "/")


def test_no_json_mode_llm_call_site_remains():
    offenders = []
    for path in PKG.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "create"
                    and any(k.arg == "response_format" for k in node.keywords)):
                offenders.append(f"{_rel(path)}:{node.lineno}")
    assert not offenders, (
        "built-in JSON-mode LLM call site reappeared (CFDAutoPipe has no internal "
        f"LLM supply end): {offenders}")


if __name__ == "__main__":
    test_no_json_mode_llm_call_site_remains()
    print("all meta supply-end tests passed")
