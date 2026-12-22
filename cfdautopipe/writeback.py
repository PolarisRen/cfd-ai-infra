'''Scope guard for mesh-product configuration writebacks.

A writeback may extend or adjust grid settings but must never alter physics,
solver semantics, boundary conditions, results, reports, or case identity.
Violations are rejected with a message describing the offending changes.
'''
from __future__ import annotations  # keep annotations as postponed strings

from typing import (
    Any,
    Dict,
    Iterable,
    List,
    Optional,
)

PRODUCT_SECTIONS = ('mesh',)
SEMANTIC_SECTIONS = (
    'fluid',
    'solve',
    'boundary',
    'results',
    'report',
)
SEMANTIC_TOP = (
    'name',
    'dimension',
    'geometry',
    'case_file',
)
_SEMANTIC_HEADS = frozenset(SEMANTIC_SECTIONS)
_TOP_KEYS = frozenset(SEMANTIC_TOP)


def _top_of(
    path: str,
) -> str:
    head = str(path).split('.', 1)[0]
    return head.split('[', 1)[0].strip()


def guard_product_fields(
    paths: Iterable[str],
) -> Optional[str]:
    """Reject any field path outside the allowed mesh namespace."""
    allowed = frozenset(PRODUCT_SECTIONS)
    rejected = sorted({item for item in paths if _top_of(item) not in allowed})
    if not rejected:
        return
    return (
        '回写只允许补网格产物字段（mesh.*）；以下字段属物理/求解器语义，'
        '已拒绝：' + ', '.join(rejected)
    )


def semantic_changes(
    old: Dict[str, Any],
    new: Dict[str, Any],
) -> List[str]:
    """List leaf-level changes touching protected configuration sections."""
    import cfdautopipe.config as _config

    findings: List[str] = []
    for description in _config.diff_config(old or {}, new or {}):
        leaf = description.split(':', 1)[0].strip()
        if (
            _top_of(leaf) in _SEMANTIC_HEADS
            or leaf in _TOP_KEYS
            or _top_of(leaf) in _TOP_KEYS
        ):
            findings.append(description)
    return findings


def guard_product_writeback(
    old: Dict[str, Any],
    new: Dict[str, Any],
) -> Optional[str]:
    """Reject a product writeback that changes protected semantics."""
    violations = semantic_changes(old, new)
    if not violations:
        return
    prefix = (
        '回写只允许补网格产物字段（如 mesh.target_size / final_zones）；'
        '检测到物理/求解器语义变更，已拒绝：\n  '
    )
    return prefix + '\n  '.join(violations[:8])
