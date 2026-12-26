"""Small shared helpers for offline UI QA scripts (no third-party packages)."""
from __future__ import annotations

import os
import re
import shutil
import socket
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")


def extract_js_function(src: str, name: str) -> str:
    start = src.index("function %s(" % name)
    m = re.search(r"\)\s*\{", src[start:])
    assert m, name
    brace = start + m.end() - 1
    depth = 0
    quote = None
    esc = False
    for i in range(brace, len(src)):
        ch = src[i]
        if quote:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote:
                quote = None
            continue
        if ch in "'\"`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
    raise AssertionError("unbalanced JS function: " + name)


def css_map() -> dict:
    src = (ROOT / "integrations" / "dsh" / "cfd-workbench-public" / "client.js").read_text(
        encoding="utf-8")
    return {
        m.group(1): m.group(2)
        for m in re.finditer(r"const (CSS|V2_CSS_A|V2_CSS_B|V2_CSS_C)\s*=\s*`(.*?)`;", src, re.S)
    }


def css_text() -> str:
    blocks = css_map()
    assert set(blocks) == {"CSS", "V2_CSS_A", "V2_CSS_B", "V2_CSS_C"}
    return "\n".join(blocks[k] for k in ("CSS", "V2_CSS_A", "V2_CSS_B", "V2_CSS_C"))


def find_edge():
    for c in (os.environ.get("CFDAUTOPIPE_TEST_EDGE"),
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if c and Path(c).is_file():
            return c
    return None


def find_react_assets():
    env_dir = os.environ.get("CFDAUTOPIPE_TEST_REACT_DIR")
    if env_dir:
        r = Path(env_dir) / "react.production.min.js"
        rd = Path(env_dir) / "react-dom.production.min.js"
        if r.is_file() and rd.is_file():
            return r, rd
    for react in sorted((ROOT / "docs").glob("**/react.production.min.js")):
        react_dom = react.with_name("react-dom.production.min.js")
        if react_dom.is_file():
            return react, react_dom
    return None, None


def free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port
