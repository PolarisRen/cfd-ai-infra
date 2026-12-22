"""§17 writeback-scope guard: mesh-product writebacks must not change physics.

Run: python tests/test_writeback_guard.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe.config import SimulationConfig
from cfdautopipe.errors import ConfigError
from cfdautopipe.service.artifacts import generate_artifacts
from cfdautopipe.writeback import (guard_product_fields,
                                   guard_product_writeback, semantic_changes)


def test_guard_product_fields():
    assert guard_product_fields(["mesh.target_size", "mesh.final_zones"]) is None
    assert guard_product_fields(["fluid.temperature"]) is not None
    assert guard_product_fields(["solve.monitors"]) is not None


def test_semantic_changes_classification():
    old = {"fluid": {"temperature": 300.0}, "mesh": {"target_size": 1.0}}
    new = {"fluid": {"temperature": 350.0}, "mesh": {"target_size": 0.5}}
    ch = semantic_changes(old, new)
    assert any("fluid.temperature" in c for c in ch)
    assert not any("mesh" in c for c in ch)
    assert guard_product_writeback(old, new) is not None
    # mesh-only change -> allowed
    new_mesh = {"fluid": {"temperature": 300.0}, "mesh": {"target_size": 0.5}}
    assert guard_product_writeback(old, new_mesh) is None


def test_generate_artifacts_product_only():
    def cfg(temp):
        return SimulationConfig.from_dict({
            "name": "wb", "output_dir": td,
            "fluid": {"temperature": temp}, "mesh": {"target_size": 1.0}})

    with tempfile.TemporaryDirectory() as td:
        generate_artifacts(cfg(300.0), out_dir=td)     # full initial write
        # product-only write changing physics -> refused
        try:
            generate_artifacts(cfg(350.0), out_dir=td, product_only=True)
            assert False, "physics change under product_only must fail closed"
        except ConfigError as exc:
            assert "语义" in exc.message
        # product-only write changing only mesh -> allowed
        cfg_mesh = SimulationConfig.from_dict({
            "name": "wb", "output_dir": td,
            "fluid": {"temperature": 300.0}, "mesh": {"target_size": 0.5}})
        generate_artifacts(cfg_mesh, out_dir=td, product_only=True)


if __name__ == "__main__":
    test_guard_product_fields()
    test_semantic_changes_classification()
    test_generate_artifacts_product_only()
    print("all writeback-guard tests passed")
