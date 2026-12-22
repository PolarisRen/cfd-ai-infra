"""Mesh decision tool: effective args + recommendation echo (offline).

The agent-side plan merge and line renderer were removed with the AI/agent
stack; this keeps the retained ``tools.mesh_chain`` echo contract.

Run: python tests/test_mesh_visibility.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import service, tools


def test_tool_echoes_effective_args_and_recommendation():
    rec = {"success": True, "target_size": 0.4, "domain_size": 12.0,
           "boundary_layers": 9, "first_height": 1e-5, "units": "m",
           "rationale": ["fine body size = L/80"], "message": "ok"}
    orig = service.run_mesh_chain
    service.run_mesh_chain = lambda cfg, **k: {
        "success": True, "files": ["m.cas"], "recommendation": rec,
        "zone_diff": {"changed": False}, "final_zones": ["a"]}
    try:
        res = tools.mesh_chain(None, "g.scdoc", level="fine", target_y_plus=1)
    finally:
        service.run_mesh_chain = orig
    assert res["ok"] is True
    assert res["effective_args"] == {"level": "fine", "target_y_plus": 1,
                                     "body_name_expr": "*", "max_rounds": 2}
    assert res["recommendation"]["boundary_layers"] == 9
    assert res["recommendation"]["target_size"] == 0.4


if __name__ == "__main__":
    test_tool_echoes_effective_args_and_recommendation()
    print("all mesh-visibility tests passed")
