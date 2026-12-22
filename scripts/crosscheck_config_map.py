"""Cross-check the two independent sources of the config-field table.

  machine: docs/config_field_map.md          (③ facts layer, regenerable)
  manual:  docs/config_field_map.manual.md   (human sidecar, never overwritten)

For every field with a human-asserted status the two must AGREE. Disagreement is
reported (and fails) - it is exactly the false-green/false-red catch the manual
sidecar exists for.

A4 REAL ORDER: gen -> crosscheck. Both inputs are FILES, so running this without
regenerating first can report agree=65 while both are stale - a circular green.
``tests/test_config_field_map.py::test_map_file_matches_live_status`` covers the
file-vs-live gap; this script covers file-vs-human.

``--out`` changes ONLY where the report is written (pin 1: the comparison logic,
the agree rule, the six-state vocabulary and the file-vs-live comparison are
untouched). The DEFAULT still writes docs/config_field_map.crosscheck.md, so the
real repository artifact keeps being covered (pin 2: the sandbox path and the
default path are parallel coverages, neither replaces the other).

Writes docs/config_field_map.crosscheck.md (or ``--out``).
Run: python scripts/crosscheck_config_map.py [--out PATH]
"""
from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MACHINE = ROOT / "docs" / "config_field_map.md"
MANUAL = ROOT / "docs" / "config_field_map.manual.md"
OUT = ROOT / "docs" / "config_field_map.crosscheck.md"


def _rows(path: Path, status_idx_from_end: int):
    """field -> status, parsing ``| `field` | ... | status |`` rows."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not (s.startswith("|") and s.endswith("|")):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if not cells or not cells[0].startswith("`"):
            continue
        field = cells[0].strip("`")
        status = cells[status_idx_from_end].strip()
        out[field] = status
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default="",
                    help="write the report here instead of the default "
                         "docs/config_field_map.crosscheck.md (location only; "
                         "the comparison logic is unchanged)")
    args = ap.parse_args(argv)
    out = Path(args.out) if args.out else OUT

    machine = _rows(MACHINE, -2)   # ... | status | site |  (2nd from end)
    manual = _rows(MANUAL, -1)     # ... | perturb | status | (last)
    common = sorted(set(machine) & set(manual))

    agree, disagree, unver = [], [], []
    for f in common:
        m, h = machine[f], manual[f]
        if not h or h in ("待验", "待填", "-"):
            unver.append(f)
        elif m == h:
            agree.append(f)
        else:
            disagree.append((f, m, h))

    lines = [
        "# 配置字段分类表 · 交叉验证（机器 vs 人工）",
        "",
        "> `scripts/crosscheck_config_map.py` 生成。两份**独立来源**：机器（③ 事实层）与人工 sidecar。",
        f"- 共同字段：{len(common)}  一致：{len(agree)}  不一致：{len(disagree)}  人工待验：{len(unver)}",
        "",
        "| 字段 | 机器 | 人工 | 判定 |",
        "|---|---|---|---|",
    ]
    for f, m, h in disagree:
        lines.append(f"| `{f}` | {m} | {h} | **MISMATCH** |")
    for f in agree:
        lines.append(f"| `{f}` | {machine[f]} | {manual[f]} | OK |")
    for f in unver:
        lines.append(f"| `{f}` | {machine[f]} | (待验) | 待验 |")
    lines.append("")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")

    print(f"crosscheck: common={len(common)} agree={len(agree)} "
          f"disagree={len(disagree)} 待验={len(unver)} -> {out}")
    for f, m, h in disagree:
        print(f"  MISMATCH {f}: machine={m} manual={h}")
    return 0 if not disagree else 2


if __name__ == "__main__":
    raise SystemExit(main())
