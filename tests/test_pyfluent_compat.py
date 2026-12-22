"""Tests for the PyFluent launch wrapper (cwd redirection).

Run: python tests/test_pyfluent_compat.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import pyfluent_compat as pc


def test_launch_sets_cwd_to_tmp():
    captured = {}

    def fake(**kwargs):
        captured.update(kwargs)
        return "session"

    with tempfile.TemporaryDirectory() as td:
        out = pc.launch_fluent(fake, root=td)
        assert out == "session"
        # Fluent's working dir must be the scratch dir, not the project root
        assert captured["cwd"] == str(Path(td) / ".tmp")
        assert (Path(td) / ".tmp").is_dir()


def test_explicit_cwd_is_respected():
    captured = {}

    def fake(**kwargs):
        captured.update(kwargs)
        return "session"

    with tempfile.TemporaryDirectory() as td:
        pc.launch_fluent(fake, root=td, cwd="D:/elsewhere")
        assert captured["cwd"] == "D:/elsewhere"


if __name__ == "__main__":
    test_launch_sets_cwd_to_tmp()
    test_explicit_cwd_is_respected()
    print("all pyfluent_compat tests passed")
