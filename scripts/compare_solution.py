"""Perturbation comparator: default value vs perturbed value (④ judgment lock).

The verdict enum is FIXED before any live run (no post-hoc定性):
    响亮      发散 / 报错 / 收敛失败        -> 错选自曝 -> 可默认
    静默错误  双方收敛且指标差 >= 阈值      -> 错选静默换错解 -> 必填候选
    静默等价  双方收敛且指标差 <  阈值      -> 仅记"该 case 下等价"场景边界

Threshold is RELATIVE to the default (so it does not drift across dimensions).
Metric is caller-chosen: an integral (force coefficient) when available, else a
residual L2 (separate threshold - different magnitude).

Usage: python scripts/compare_solution.py <default.json> <perturbed.json> \
           --metric integral --rel-tol 0.01
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

VERDICTS = ("响亮", "静默错误", "静默等价", "无法判定")


def _loud(r: dict) -> bool:
    return (r.get("ok") is False) or bool(r.get("diverged")) or bool(r.get("errored"))


def classify(default: dict, perturbed: dict, *, metric: str = "integral",
             rel_tol: float = 0.01) -> dict:
    """Return ``{verdict, rel, metric, a, b}`` (see module docstring)."""
    if _loud(default) or _loud(perturbed):
        return {"verdict": "响亮", "metric": metric, "rel": None,
                "a": default.get(metric), "b": perturbed.get(metric)}
    a, b = default.get(metric), perturbed.get(metric)
    if a is None or b is None:
        return {"verdict": "无法判定", "metric": metric, "rel": None, "a": a, "b": b}
    rel = abs(b - a) / max(abs(a), 1e-30)
    verdict = "静默错误" if rel >= rel_tol else "静默等价"
    return {"verdict": verdict, "metric": metric, "rel": rel, "a": a, "b": b}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("default")
    ap.add_argument("perturbed")
    ap.add_argument("--metric", default="integral")
    ap.add_argument("--rel-tol", type=float, default=0.01)
    args = ap.parse_args(argv)
    d = json.loads(Path(args.default).read_text(encoding="utf-8"))
    p = json.loads(Path(args.perturbed).read_text(encoding="utf-8"))
    res = classify(d, p, metric=args.metric, rel_tol=args.rel_tol)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
