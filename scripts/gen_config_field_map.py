"""Generate the MACHINE skeleton of the config-field classification table.

Reads the ③ facts layer (``field_status`` / ``field_mapping``) + config defaults.

ANTI-CLOBBER: this writes ONLY ``docs/config_field_map.md``. It NEVER touches
the human sidecar ``docs/config_field_map.manual.md`` - rerunning the generator
must not erase audit annotations. The cross-check diffs the two.

Columns (machine): 字段 | 默认值 | 接线状态(机器) | 施加站点(示例)
States: imported from ``check_config_consumption.STATES`` (single source; a
hand-written list here is how the file drifts from the live facts).

A4 REAL ORDER: gen -> crosscheck. Running crosscheck WITHOUT regenerating first
compares two files and can report agree=65 while both are stale - that is a
circular green, not a verification. The map-file lock
(tests/test_config_field_map.py::test_map_file_matches_live_status) recomputes
the content in memory instead of trusting a snapshot.

Run: python scripts/gen_config_field_map.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from check_config_consumption import (  # noqa: E402
    STATES, config_fields, field_mapping, field_status,
)

OUT = ROOT / "docs" / "config_field_map.md"


def _defaults() -> dict:
    from cfdautopipe.config import SimulationConfig

    cfg = SimulationConfig.from_dict({"name": "_"})
    out = {}
    for p in config_fields():
        obj = cfg
        for part in p.split("."):
            obj = getattr(obj, part, None)
        if isinstance(obj, list):
            s = "[]" if not obj else repr(obj)[:40]
        elif isinstance(obj, dict):
            s = "{}" if not obj else repr(obj)[:40]
        else:
            s = str(obj)
        out[p] = s.replace("|", "\\|")
    return out


def _site_hint(sites) -> str:
    if not sites:
        return "-"
    s = sites[0]
    return f"{s.get('kind')}@{s.get('file')}:{s.get('line')}"


def render_text(fields=None, status=None, mapping=None, defaults=None) -> str:
    """Render the machine skeleton as text. PURE: no I/O, so the lock can
    recompute it in memory and diff against the file on disk."""
    fields = sorted(fields if fields is not None else config_fields())
    status = status if status is not None else field_status()
    mapping = mapping if mapping is not None else field_mapping()
    defaults = defaults if defaults is not None else _defaults()
    counts = {k: 0 for k in STATES}
    for v in status.values():
        counts[v] = counts.get(v, 0) + 1

    lines = [
        "# 配置字段分类表（机器骨架 / MACHINE）",
        "",
        "> 本文件由 `scripts/gen_config_field_map.py` 生成，可复跑（复跑只更新本文件）。",
        "> 人工出处/扰动结论/人工接线断言在 **sidecar** `docs/config_field_map.manual.md`，"
        "生成器**永不触碰**（防冲：可复跑不得抹掉审计痕迹）。",
        "",
        f"- 字段数：{len(fields)}",
        "- 状态分布：" + "  ".join(f"{k}={counts.get(k, 0)}" for k in STATES),
        "- 状态口径（判例⑩ + 切片六口径 A）：applied=有 arg/assign/iter 施加站点；"
        "gate=登记于 `GATE_FIELDS`；reference-only=仅 read/branch/进 NON_APPLY；"
        "**reserved=理由含“预留”且无施加点**（预留接口，带解除条件，非残渣）；"
        "dead=无站点且非预留；unknown=仅动态(getattr)访问，**不判死**。",
        "",
        "| 字段 | 默认值 | 接线状态(机器) | 施加站点(示例) |",
        "|---|---|---|---|",
    ]
    for p in fields:
        lines.append(f"| `{p}` | {defaults.get(p, '')} | {status.get(p, '')} | "
                     f"{_site_hint(mapping.get(p, []))} |")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    fields = config_fields()
    status = field_status()
    counts = {k: 0 for k in STATES}
    for v in status.values():
        counts[v] = counts.get(v, 0) + 1
    OUT.write_text(render_text(fields, status), encoding="utf-8")
    print(f"wrote {OUT}  ({len(fields)} fields; {counts})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
