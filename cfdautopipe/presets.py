"""Reusable calculation-settings presets (``extends`` -> deep merge -> provenance).

The rules are deliberately small and deterministic:

* A layer file is a normal config-shaped mapping, optionally with a top-level
  ``extends`` naming one preset (string) or several presets (list, applied
  left-to-right, later wins).  A preset may itself extend other presets.
* Merge order is: base defaults -> scene template(s) -> case overrides.
* mappings merge recursively by key; scalars and lists replace the inherited
  value as a whole (a list is atomic, never element-merged);
* ``null`` in a higher layer REMOVES the inherited key (any depth).  It never
  stores a literal null in the resolved config.  ``{}`` is *not* a delete: it
  merges as an empty mapping and leaves inherited keys alone;
* unknown top-level keys and unknown keys inside the declared config
  dataclasses fail closed here (plain non-extends YAML keeps its historical
  warn-only behaviour in ``config.py``);
* every final leaf path records the layer that last set it.

Relative paths *inside the config* (geometry.file / case_file / restart_file /
output_dir) are resolved by the existing loader against the entry case YAML's
directory, also when the value came from a preset.  Presets in this repository
therefore carry no file paths.  A written resolved YAML is self-contained only
while it stays in that same directory (or the paths in it are made absolute).

Public API
----------
``resolve_preset_file(path) -> ResolvedPreset``
    Pure resolution of a case/preset YAML into ``config`` (plain dict, no
    ``extends``), ``sources`` (dotted final leaf -> layer label), ``layers``
    (merge order + raw file sha256), canonical ``resolved_yaml`` and its
    ``sha256``.
``write_resolved_config(resolved, yaml_path, provenance=True)``
    Write the resolved YAML and (by default) a ``*.provenance.json`` sidecar.
``load_preset_sim(path, **kwargs)``
    Preset-aware file loader: delegates to the ONE canonical normalization
    entry ``config.load_and_validate`` (so ``extends`` also works through
    ``load_sim`` / ``load_and_validate``); on extended files the returned
    config carries ``_preset_resolution`` with the provenance above.

Nothing in this module launches Fluent or mutates a config object.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import typing
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from cfdautopipe.config import SimulationConfig, normalize_config
from cfdautopipe.errors import ConfigError


class PresetError(ConfigError):
    """Preset resolution error (missing file, cycle, bad extends, unknown key)."""

    code = "preset"


@dataclass(frozen=True)
class PresetLayer:
    """One file in merge order (base presets first, entry case last)."""

    kind: str                 # "preset" | "case"
    label: str                # value used in ``sources`` ("case" / "preset:<ref>")
    path: str                 # absolute path of the layer file
    reference: str            # extends text as written ("" for the entry case)
    sha256: str               # sha256 of the raw layer file bytes
    extends: Tuple[str, ...] = ()


@dataclass
class ResolvedPreset:
    """Result of resolving a case/preset YAML and its ``extends`` chain."""

    entry_path: str
    config: Dict[str, Any]
    sources: Dict[str, str]
    layers: List[PresetLayer] = field(default_factory=list)
    resolved_yaml: str = ""
    sha256: str = ""

    def provenance_dict(self) -> Dict[str, Any]:
        """JSON-serializable record for run/audit storage (no config body)."""
        return {
            "entry_path": self.entry_path,
            "sha256": self.sha256,
            "resolved_yaml_sha256": self.sha256,
            "layers": [asdict(layer) for layer in self.layers],
            "sources": dict(self.sources),
        }


# ---------------------------------------------------------------------------
# Schema knowledge for the strict fail-closed check (derived from the
# dataclasses themselves, never a second hand-written field list).
# ---------------------------------------------------------------------------
def _dataclass_fields(cls: Any) -> Dict[str, Any]:
    hints = typing.get_type_hints(cls)
    return {f.name: hints.get(f.name) for f in dataclasses.fields(cls)}


def _strict_check_mapping(data: Dict[str, Any], cls: Any, prefix: str,
                          where: Path) -> None:
    """Reject unknown keys at the top level and in declared dataclass sections.

    Free-form containers (boundary zone maps, reference / convergence /
    pyfluent_overrides dicts, lists) are user data and are not descended into.
    """
    fields = _dataclass_fields(cls)
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if key not in fields:
            raise PresetError(
                f"{where}: 未知配置项 {path!r} 不在现有 config schema 中，"
                "预设解析拒绝静默忽略（请检查拼写或先在 config.py 建模）")
        ftype = fields.get(key)
        if isinstance(ftype, type) and dataclasses.is_dataclass(ftype) \
                and isinstance(value, dict):
            _strict_check_mapping(value, ftype, path, where)


_TOP_KEYS = frozenset(f.name for f in dataclasses.fields(SimulationConfig))


# ---------------------------------------------------------------------------
# Loading / merge helpers
# ---------------------------------------------------------------------------
def _read_yaml_mapping(path: Path) -> Tuple[Dict[str, Any], str]:
    if not path.is_file():
        raise PresetError(f"配置文件不存在: {path}")
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PresetError(f"{path}: 不是有效 UTF-8: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise PresetError(f"{path}: YAML 解析失败: {exc}") from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise PresetError(f"{path}: 顶层 YAML 必须是映射")
    return data, digest


def _normalize_extends(raw: Any, where: Path) -> List[str]:
    """``extends`` is one non-empty path string or a non-empty list of them."""
    if raw is None:
        return []
    if isinstance(raw, str):
        refs = [raw]
    elif isinstance(raw, (list, tuple)):
        refs = list(raw)
        if not refs:
            raise PresetError(
                f"{where}: extends 为空列表；没有要继承的预设就请删除 extends 键")
    else:
        raise PresetError(
            f"{where}: extends 必须是预设路径字符串或字符串列表，收到 "
            f"{type(raw).__name__}")
    out: List[str] = []
    for item in refs:
        if not isinstance(item, str) or not item.strip():
            raise PresetError(
                f"{where}: extends 列表的每一项都必须是非空路径字符串，收到 {item!r}")
        out.append(item.strip())
    return out


def _drop_sources(sources: Dict[str, str], path: str) -> None:
    """Remove ``path`` and every descendant leaf source."""
    prefix = path + "."
    for key in [k for k in sources if k == path or k.startswith(prefix)]:
        del sources[key]


def _merge_mapping(acc: Dict[str, Any], sources: Dict[str, str],
                   patch: Dict[str, Any], label: str, where: Path,
                   prefix: str = "") -> None:
    for key, value in patch.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if value is None:
            # Explicit null: delete the inherited key at this position.
            acc.pop(key, None)
            _drop_sources(sources, path)
            continue
        current = acc.get(key)
        if isinstance(value, dict):
            if not isinstance(current, dict):
                # Replacing a scalar/list (or filling an absent key) with a map.
                _drop_sources(sources, path)
                current = {}
                acc[key] = current
            _merge_mapping(current, sources, value, label, where, path)
            continue
        # Scalar or list: atomic replacement of the whole subtree.
        _drop_sources(sources, path)
        acc[key] = _copy_jsonish(value, where)
        sources[path] = label


def _copy_jsonish(value: Any, where: Path) -> Any:
    """Defensive copy that also rejects YAML values YAML/JSON cannot round-trip."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, list):
        return [_copy_jsonish(item, where) for item in value]
    if isinstance(value, dict):
        return {str(k): _copy_jsonish(v, where) for k, v in value.items()}
    raise PresetError(
        f"{where}: 配置值 {value!r} 不是可序列化的 YAML/JSON 标量、列表或映射")


def _apply_file(path: Path, *, kind: str, reference: str, stack: List[Path],
                acc: Dict[str, Any], sources: Dict[str, str],
                layers: List[PresetLayer]) -> None:
    resolved = path.resolve()
    if resolved in stack:
        chain = " -> ".join(str(p) for p in [*stack, resolved])
        raise PresetError(f"extends 循环引用: {chain}")
    data, digest = _read_yaml_mapping(resolved)

    has_extends = "extends" in data
    raw_extends = data.pop("extends", None) if has_extends else None
    refs = _normalize_extends(raw_extends, resolved) if has_extends else []

    # Canonicalise legacy keys inside THIS layer before merging, so a legacy
    # alias cannot slip past the strict check or silently beat a canonical key
    # from another layer.
    canonical = normalize_config(data)
    unknown_top = sorted(k for k in canonical if k not in _TOP_KEYS)
    if unknown_top:
        raise PresetError(
            f"{resolved}: 未知顶层键 {', '.join(repr(k) for k in unknown_top)}；"
            "预设/extends 配置只允许现有 SimulationConfig 顶层字段")
    _strict_check_mapping(canonical, SimulationConfig, "", resolved)

    # Parents first (left-to-right for a list, later preset overrides earlier).
    for ref in refs:
        child = (resolved.parent / ref)
        if not child.is_file():
            raise PresetError(
                f"extends 引用的预设不存在: {ref!r}（声明于 {resolved}；"
                f"解析为 {child.resolve()}）")
        _apply_file(child, kind="preset", reference=ref,
                    stack=[*stack, resolved], acc=acc, sources=sources,
                    layers=layers)

    label = "case" if kind == "case" else f"preset:{reference}"
    layers.append(PresetLayer(
        kind=kind, label=label, path=str(resolved), reference=reference,
        sha256=digest, extends=tuple(refs)))
    _merge_mapping(acc, sources, canonical, label, resolved)


def _dump_resolved_yaml(config: Dict[str, Any]) -> str:
    return yaml.safe_dump(config, sort_keys=True, allow_unicode=True,
                          default_flow_style=False)


def resolve_preset_file(path: str | Path) -> ResolvedPreset:
    """Resolve ``path`` plus its ``extends`` chain into an effective config.

    Accepts a case YAML or a preset YAML (a preset need not have ``name``;
    loading it as a SimulationConfig still requires ``name`` as before).
    Raises :class:`PresetError` (a :class:`ConfigError`) for missing files,
    cycles, malformed ``extends`` and unknown schema keys.
    """
    entry = Path(path)
    if not entry.is_file():
        raise PresetError(f"配置文件不存在: {entry}")
    acc: Dict[str, Any] = {}
    sources: Dict[str, str] = {}
    layers: List[PresetLayer] = []
    _apply_file(entry, kind="case", reference="", stack=[], acc=acc,
                sources=sources, layers=layers)
    resolved_yaml = _dump_resolved_yaml(acc)
    digest = hashlib.sha256(resolved_yaml.encode("utf-8")).hexdigest()
    return ResolvedPreset(entry_path=str(entry.resolve()), config=acc,
                          sources=sources, layers=layers,
                          resolved_yaml=resolved_yaml, sha256=digest)


def write_resolved_config(resolved: ResolvedPreset, yaml_path: str | Path,
                          *, provenance: bool = True) -> Dict[str, Any]:
    """Write the effective YAML (and provenance sidecar) and return the paths.

    The YAML bytes are exactly ``resolved.resolved_yaml.encode('utf-8')`` so
    the written file's SHA-256 equals ``resolved.sha256`` (no CRLF rewriting).
    With ``provenance=True`` the sidecar is ``<yaml_path>.provenance.json``
    containing layer files/hashes and per-leaf sources.
    """
    out = Path(yaml_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(resolved.resolved_yaml.encode("utf-8"))
    prov_path: Optional[Path] = None
    if provenance:
        prov_path = out.with_name(out.name + ".provenance.json")
        prov_path.write_text(
            json.dumps(resolved.provenance_dict(), ensure_ascii=False, indent=2)
            + "\n", encoding="utf-8")
    return {"yaml": str(out), "provenance": str(prov_path) if prov_path else None,
            "sha256": resolved.sha256}


def load_preset_sim(path: str | Path, **kwargs: Any) -> SimulationConfig:
    """Load a case through the canonical entry, resolving ``extends`` first.

    Same signature/behaviour as :func:`cfdautopipe.config.load_and_validate`
    (``**kwargs`` are forwarded).  Extended files expose provenance as
    ``cfg._preset_resolution`` (a :class:`ResolvedPreset`).
    """
    from cfdautopipe.config import load_and_validate

    return load_and_validate(path, **kwargs)
