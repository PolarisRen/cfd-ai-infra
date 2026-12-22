"""Small draft undo/redo stack (serialized YAML text, no NiceGUI)."""
from __future__ import annotations

from typing import List, Optional


class EditHistory:
    def __init__(self, limit: int = 50):
        self.limit = max(1, int(limit))
        self.undo_stack: List[str] = []
        self.redo_stack: List[str] = []

    def push(self, text: str) -> None:
        """Record the state *before* the next edit, coalescing duplicates."""
        text = str(text or "")
        if not text:
            return
        if self.undo_stack and self.undo_stack[-1] == text:
            return
        self.undo_stack.append(text)
        if len(self.undo_stack) > self.limit:
            self.undo_stack.pop(0)
        self.redo_stack.clear()

    def undo(self, current: str) -> Optional[str]:
        if not self.undo_stack:
            return None
        self.redo_stack.append(str(current or ""))
        return self.undo_stack.pop()

    def redo(self, current: str) -> Optional[str]:
        if not self.redo_stack:
            return None
        self.undo_stack.append(str(current or ""))
        return self.redo_stack.pop()

    def clear(self) -> None:
        self.undo_stack.clear()
        self.redo_stack.clear()
