"""Tests for the environment snapshot (offline, no ANSYS).

Run: python tests/test_snapshot.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import snapshot


def test_collect_shape():
    d = snapshot.collect()
    assert "python" in d and "platform" in d and "packages" in d
    assert isinstance(d["env"], dict)
    assert snapshot.summary_line()


def test_env_is_allowlisted():
    os.environ["OPENAI_API_KEY"] = "sk-should-never-be-captured"
    os.environ["USERNAME"] = "someone"
    os.environ["COMPUTERNAME"] = "DESKTOP-X"
    os.environ["AWP_ROOT999"] = r"C:\ansys\v999"
    try:
        env = snapshot.collect()["env"]
    finally:
        for k in ("OPENAI_API_KEY", "USERNAME", "COMPUTERNAME", "AWP_ROOT999"):
            os.environ.pop(k, None)
    assert "OPENAI_API_KEY" not in env
    assert "USERNAME" not in env
    assert "COMPUTERNAME" not in env
    assert "AWP_ROOT999" in env
    for name in env:
        assert name.startswith(snapshot._ENV_ALLOW), name


def test_ensure_dedup_and_write():
    with tempfile.TemporaryDirectory() as td:
        p1 = snapshot.ensure(td)
        assert p1 and Path(p1).is_file()
        mtime1 = Path(p1).stat().st_mtime_ns
        p2 = snapshot.ensure(td)  # second call is a no-op (same process)
        assert p2 == p1
        assert Path(p2).stat().st_mtime_ns == mtime1
        data = json.loads(Path(p1).read_text(encoding="utf-8"))
        assert data["env"].__class__ is dict
    assert snapshot.ensure(None) is None


if __name__ == "__main__":
    test_collect_shape()
    test_env_is_allowlisted()
    test_ensure_dedup_and_write()
    print("all snapshot tests passed")
