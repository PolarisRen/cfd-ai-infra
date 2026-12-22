"""Pure tests for the draft undo/redo stack."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webui.edit_history import EditHistory


def test_push_undo_redo_roundtrip():
    h = EditHistory()
    h.push("a")
    h.push("b")
    assert h.undo("c") == "b"
    assert h.undo("b") == "a"
    assert h.redo("a") == "b"
    assert h.redo("b") == "c"
    assert h.undo("c") == "b"


def test_new_edit_clears_redo_and_duplicates_collapse():
    h = EditHistory()
    h.push("a")
    h.push("a")
    assert len(h.undo_stack) == 1
    assert h.undo("b") == "a"
    h.push("c")
    assert h.redo("d") is None


def test_limit_is_bounded():
    h = EditHistory(limit=2)
    for text in ("a", "b", "c"):
        h.push(text)
    assert h.undo_stack == ["b", "c"]


if __name__ == "__main__":
    test_push_undo_redo_roundtrip()
    test_new_edit_clears_redo_and_duplicates_collapse()
    test_limit_is_bounded()
    print("all edit-history checks passed (3)")
