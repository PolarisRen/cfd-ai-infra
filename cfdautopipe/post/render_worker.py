"""Render one result image in its own process (see cfdautopipe/post/__init__.py).

Usage:
    python -m cfdautopipe.post.render_worker --case <file.encas> --out <png> --var pressure

Exit codes: 0 ok, 2 input/format problem (message on stdout), 3 render produced no file.
"""
from __future__ import annotations

import argparse
import json
import sys


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Render a Fluent result slice with PyVista")
    ap.add_argument("--case", required=True, help="EnSight .encas/.case (or .vtu) exported from Fluent")
    ap.add_argument("--out", required=True, help="output PNG")
    ap.add_argument("--var", default="pressure", help="scalar to colour by")
    ap.add_argument("--cmap", default="coolwarm")
    args = ap.parse_args(argv)

    from cfdautopipe.post import render_contour

    info = {}
    path, reason = render_contour(args.case, args.out, args.var, cmap=args.cmap, info=info)
    print(json.dumps({"ok": path is not None, "path": str(path) if path else "",
                      "reason": reason, **info}, ensure_ascii=False))
    return 0 if path else 2


if __name__ == "__main__":
    sys.exit(main())
