"""One-shot post-processing worker: Fluent case -> EnSight(with pressure) -> PyVista PNG.

Runs as its own process so neither Fluent nor VTK can take the WebUI down:

    python -m cfdautopipe.post.export_worker --case x.cas.h5 --out-dir reports --var pressure

Prints one JSON line: {"ok": bool, "png": ..., "ensight": ..., "message": ...}.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Export a Fluent case to EnSight and render one slice")
    ap.add_argument("--case", required=True, help=".cas.h5 / .cas with data")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--name", default="flow")
    ap.add_argument("--var", default="pressure")
    ap.add_argument("--dimension", default="3d")
    args = ap.parse_args(argv)

    case = Path(args.case).resolve()
    out = Path(args.out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    payload = {"ok": False, "png": "", "ensight": "", "message": ""}

    if not case.is_file():
        payload["message"] = f"未找到 case 文件：{case}"
        print(json.dumps(payload, ensure_ascii=False))
        return 2

    from cfdautopipe import solver_backend as _sb

    if _sb.is_fake_selected():
        payload["message"] = ("模拟后端不执行真实 Fluent 图像导出（simulated backend: "
                              "post-processing export skipped）")
        payload["simulated"] = True
        print(json.dumps(payload, ensure_ascii=False))
        return 2

    try:
        from cfdautopipe.fluent_mesh import _ensure_awp_root
        from cfdautopipe.post import export_ensight, render_contour
        from cfdautopipe.pyfluent_compat import launch_fluent

        _ensure_awp_root()
        sess = _sb.launch_session(None, launch_fn=launch_fluent, mode="solver",
                                  dimension=2 if str(args.dimension).startswith("2") else 3,
                                  precision="double", processor_count=2,
                                  start_timeout=600, cleanup_on_exit=True)
        try:
            sess.tui.file.read_case(f'"{case}"')
            encas = export_ensight(sess, out / f"{args.name}.encas")
        finally:
            try:
                sess.exit()
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        payload["message"] = f"导出失败：{type(exc).__name__}: {exc}"
        print(json.dumps(payload, ensure_ascii=False))
        return 2

    try:
        png, reason = render_contour(str(encas), str(out / f"{args.name}_{args.var}.png"), args.var)
    except Exception as exc:  # noqa: BLE001
        png, reason = None, f"渲染异常：{type(exc).__name__}: {exc}"
    if png is None:
        payload["message"] = reason
        payload["ensight"] = str(encas)
        print(json.dumps(payload, ensure_ascii=False))
        return 3
    payload.update({"ok": True, "png": str(png), "ensight": str(encas)})
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
