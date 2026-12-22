"""Offline mesh inventory and exact zone-role binding contract (route B P0).

This module is pure data + deterministic binding.  It never starts Fluent,
reads live solver settings, or talks to the network.  A user (or a later P1
real-mesh reader) supplies a manifest mapping or YAML/JSON file; this module
normalizes it into ``MeshInventory`` and resolves solver roles with exact,
auditable rules.

Binding rules (also recorded in ``ZoneBinding.rules``):

1. ``explicit_bindings`` (when not None) is the ONLY authoritative binding
   source for the call; manifest bindings are ignored.  With
   ``explicit_bindings=None`` the manifest ``bindings`` are the single
   effective source.  Sources are never merged; duplicate canonical aliases
   inside the effective source block instead of first-wins.
2. Otherwise precedence is: declared zone ``role_hints`` -> exact zone name
   equal to the role -> declared zone alias equal to the role -> unique
   type-compatible zone.
3. Matching is case-sensitive by default.  ``case_insensitive=True`` enables
   an exact case-folded comparison only; there is no substring, glob or fuzzy
   guessing and no prefix/suffix rewriting.
4. ``farfield`` is single-zone; ``force_wall`` is multi-zone but requires an
   explicit list, explicit role hints, or a unique candidate.  Missing roles
   or multiple candidates produce structured ``needs_input`` questions and
   are never auto-resolved by guessing.
5. A deterministic ``binding_hash`` covers the normalized inventory identity,
   zones, explicit bindings and resolution outcome (no timestamp).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

MESH_MANIFEST_SCHEMA_VERSION = "1.0"
BINDING_SCHEMA_VERSION = "1.0"

DEFAULT_REQUIRED_ROLES: Tuple[str, ...] = ("farfield", "force_wall")

#: Canonical roles and their accepted declared type strings (lowercase).
ROLE_SPECS: Dict[str, Dict[str, Any]] = {
    "farfield": {
        "multiple": False,
        "types": ("pressure-far-field", "pressure-farfield", "farfield"),
        "required_for": ["flow_boundary", "farfield_conditions"],
    },
    "force_wall": {
        "multiple": True,
        "types": ("wall",),
        "required_for": ["force_moment_integration"],
    },
    "fluid": {
        "multiple": False,
        "types": ("fluid", "fluid_cell"),
        "required_for": ["cell_zone"],
    },
    "symmetry": {
        "multiple": True,
        "types": ("symmetry",),
        "required_for": ["boundary_symmetry"],
    },
}

#: Explicit, small alias table for role keys/role hints.  No fuzzy matching.
ROLE_ALIASES: Dict[str, str] = {
    "far_field": "farfield",
    "farfield_zone": "farfield",
    "far_field_zone": "farfield",
    "force_walls": "force_wall",
    "forced_wall": "force_wall",
}


class MeshContractError(ValueError):
    """Invalid mesh manifest / binding contract input."""


def canonical_json(obj: Any) -> str:
    """Deterministic JSON text used by all hashes in the route-B P0 plan."""
    def _plain(value: Any) -> Any:
        if isinstance(value, Mapping):
            return {str(k): _plain(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [_plain(v) for v in value]
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, float):
            if value != value or value in (float("inf"), float("-inf")):
                raise MeshContractError("non-finite float cannot be serialized canonically")
            return value
        return value

    return json.dumps(_plain(obj), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def sha256_canonical(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def _sha256_file(path: Optional[str]) -> Tuple[Optional[str], Optional[int]]:
    if not path:
        return None, None
    p = Path(str(path))
    try:
        if not p.is_file():
            return None, None
        h = hashlib.sha256()
        with p.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest(), int(p.stat().st_size)
    except OSError:
        return None, None


def file_fingerprint(path: Optional[str],
                     declared_sha256: Optional[str] = None) -> Dict[str, Any]:
    """Offline file identity: computed SHA-256 when readable, else declared/null."""
    computed, size = _sha256_file(path)
    warnings: List[str] = []
    declared = str(declared_sha256) if declared_sha256 else None
    if computed is not None:
        sha = computed
        source = "computed"
        if declared and declared.lower() != computed:
            warnings.append("declared_sha256 differs from computed file sha256")
    elif declared:
        sha = declared.lower()
        source = "declared"
        warnings.append("file not readable; declared sha256 used without verification")
    else:
        sha = None
        source = None
    return {
        "path": str(path) if path else None,
        "bytes": size,
        "sha256": sha,
        "sha256_source": source,
        "exists": computed is not None,
        "warnings": warnings,
    }


def _canonical_role(name: Any) -> str:
    raw = str(name or "").strip()
    if not raw:
        return raw
    low = raw.lower()
    return ROLE_ALIASES.get(low, raw)


def _normalize_zone_type(value: Any) -> str:
    text = str(value or "unknown").strip().lower()
    text = text.replace("_", "-")
    if text in ("pressure-farfield", "far-field", "farfield"):
        return "pressure-far-field"
    return text


def _infer_mesh_format(path: Optional[str], declared: Optional[str] = None) -> str:
    if declared:
        return str(declared)
    low = str(path or "").lower()
    if low.endswith((".cas.h5", ".cas.gz", ".cas")):
        return "fluent_case"
    if low.endswith((".msh.h5", ".msh.gz", ".msh")):
        return "fluent_mesh"
    return "unknown"


def _as_str_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if v is not None and str(v).strip()]
    return [str(value)]


@dataclass
class Zone:
    """One named boundary or cell zone from an offline inventory."""

    name: str
    zone_type: str = "unknown"
    role_hints: List[str] = field(default_factory=list)
    aliases: List[str] = field(default_factory=list)
    source: str = "manifest"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "type": self.zone_type,
            "role_hints": list(self.role_hints),
            "aliases": list(self.aliases),
            "source": self.source,
        }


@dataclass
class MeshInventory:
    """Normalized offline mesh/boundary inventory (pure data)."""

    schema_version: str
    mesh_file: Optional[str]
    mesh_format: str
    units: Optional[str]
    bytes: Optional[int]
    sha256: Optional[str]
    sha256_source: Optional[str]
    zones: List[Zone]
    bindings: Dict[str, Any]
    model: Dict[str, Any]
    source: str
    warnings: List[str]
    grid_id: Optional[str] = None

    def zone_names(self) -> List[str]:
        return [z.name for z in self.zones]

    @property
    def format(self) -> str:
        """Schema-friendly alias for ``mesh_format``."""
        return self.mesh_format

    @property
    def size_bytes(self) -> Optional[int]:
        return self.bytes

    def zone_by_name(self, name: str) -> Optional[Zone]:
        for z in self.zones:
            if z.name == name:
                return z
        return None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "mesh_file": self.mesh_file,
            "format": self.mesh_format,
            "units": self.units,
            "bytes": self.bytes,
            "sha256": self.sha256,
            "sha256_source": self.sha256_source,
            "grid_id": self.grid_id,
            "zones": [z.to_dict() for z in self.zones],
            "bindings": dict(self.bindings),
            "model": dict(self.model),
            "source": self.source,
            "warnings": list(self.warnings),
        }

    def inventory_hash(self) -> str:
        """Stable identity hash (no source-path/time noise beyond mesh identity)."""
        payload = {
            "schema_version": self.schema_version,
            "mesh_file": self.mesh_file,
            "format": self.mesh_format,
            "units": self.units,
            "bytes": self.bytes,
            "sha256": self.sha256,
            "sha256_source": self.sha256_source,
            "grid_id": self.grid_id,
            "zones": [z.to_dict() for z in self.zones],
            "bindings": self.bindings,
            "model": self.model,
        }
        return sha256_canonical(payload)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *,
                  source: str = "manifest",
                  base_dir: Optional[str | Path] = None) -> "MeshInventory":
        if not isinstance(data, Mapping):
            raise MeshContractError("mesh manifest must be a mapping")
        schema_version = str(data.get("schema_version")
                             or MESH_MANIFEST_SCHEMA_VERSION)
        if schema_version != MESH_MANIFEST_SCHEMA_VERSION:
            raise MeshContractError(
                f"unsupported mesh manifest schema_version: {schema_version!r} "
                f"(supported: {MESH_MANIFEST_SCHEMA_VERSION!r})")

        mesh_raw = data.get("mesh", {})
        if isinstance(mesh_raw, str):
            mesh = {"file": mesh_raw}
        elif isinstance(mesh_raw, Mapping):
            mesh = dict(mesh_raw)
        elif mesh_raw in (None, ""):
            mesh = {}
        else:
            raise MeshContractError("mesh must be a mapping or path string")
        raw_file = mesh.get("file", data.get("mesh_file"))
        mesh_file: Optional[str] = None
        if raw_file is not None and str(raw_file).strip():
            raw_text = str(raw_file)
            p = Path(raw_text)
            if not p.is_absolute() and base_dir is not None:
                p = Path(base_dir) / p
            # Keep the real path when readable, otherwise the declared path.
            try:
                mesh_file = str(p.resolve()) if p.exists() else str(p)
            except OSError:
                mesh_file = str(p)
        declared_sha = mesh.get("sha256", data.get("sha256"))
        fp = file_fingerprint(mesh_file, declared_sha)
        warnings = list(fp["warnings"])
        if not mesh_file:
            warnings.append("mesh.file is missing")
        elif not fp["exists"]:
            warnings.append("mesh.file does not exist; hash unavailable (NOT_RUN)")
        units = mesh.get("units", data.get("units"))
        mesh_format = _infer_mesh_format(mesh_file, mesh.get("format", data.get("format")))
        grid_id = mesh.get("grid_id", data.get("grid_id"))
        if grid_id is None and mesh_file and fp["sha256"]:
            grid_id = f"{Path(mesh_file).name}:{str(fp['sha256'])[:12]}"

        raw_zones = data.get("zones", [])
        if isinstance(raw_zones, Mapping):
            zone_items: List[Mapping[str, Any]] = []
            for zname, zval in raw_zones.items():
                if isinstance(zval, Mapping):
                    zone_items.append({"name": str(zname), **dict(zval)})
                else:
                    zone_items.append({"name": str(zname), "type": str(zval)})
        elif isinstance(raw_zones, (list, tuple)):
            zone_items = []
            for item in raw_zones:
                if not isinstance(item, Mapping):
                    raise MeshContractError("zones entries must be mappings")
                zone_items.append(item)
        elif raw_zones is None:
            zone_items = []
        else:
            raise MeshContractError("zones must be a list or mapping")

        zones: List[Zone] = []
        seen_names: set = set()
        for item in zone_items:
            zname = str(item.get("name", "")).strip()
            if not zname:
                raise MeshContractError("zone entry missing non-empty name")
            if zname in seen_names:
                raise MeshContractError(f"duplicate zone name: {zname!r}")
            seen_names.add(zname)
            ztype = _normalize_zone_type(item.get("type", item.get("zone_type", "unknown")))
            hints_raw = []
            for key in ("role_hints", "roles", "role_hint", "role"):
                if key in item:
                    hints_raw.extend(_as_str_list(item.get(key)))
            hints = []
            for h in hints_raw:
                ch = _canonical_role(h)
                if ch and ch not in hints:
                    hints.append(ch)
            aliases = []
            for a in _as_str_list(item.get("aliases", item.get("alias"))):
                if a not in aliases:
                    aliases.append(a)
            zones.append(Zone(name=zname, zone_type=ztype,
                              role_hints=hints, aliases=aliases,
                              source=str(item.get("source", source))))
        zones.sort(key=lambda z: (z.name.casefold(), z.name))

        raw_bindings = data.get("bindings", data.get("zone_binding", None))
        if raw_bindings is None:
            raw_bindings = {}
        if not isinstance(raw_bindings, Mapping):
            raise MeshContractError("bindings must be a mapping")
        bindings = {str(k): v for k, v in raw_bindings.items()}
        raw_model = data.get("model", None)
        if raw_model is None:
            raw_model = {}
        model = raw_model
        if not isinstance(model, Mapping):
            raise MeshContractError("model must be a mapping")

        return cls(
            schema_version=schema_version,
            mesh_file=mesh_file,
            mesh_format=mesh_format,
            units=str(units) if units is not None else None,
            bytes=fp["bytes"],
            sha256=fp["sha256"],
            sha256_source=fp["sha256_source"],
            zones=zones,
            bindings=bindings,
            model=_plain_copy(dict(model)),
            source=str(data.get("source") or source),
            warnings=warnings,
            grid_id=str(grid_id) if grid_id is not None else None,
        )

    @classmethod
    def from_manifest_source(cls, source: Any, *,
                             base_dir: Optional[str | Path] = None) -> "MeshInventory":
        return mesh_inventory_from_source(source, base_dir=base_dir)

    @classmethod
    def load(cls, source: Any, *,
             base_dir: Optional[str | Path] = None) -> "MeshInventory":
        return mesh_inventory_from_source(source, base_dir=base_dir)


def _plain_copy(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _plain_copy(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain_copy(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    return value


def load_mesh_manifest(source: Any) -> Tuple[Dict[str, Any], Optional[Path]]:
    """Load a manifest mapping or YAML/JSON file; returns (data, source_path)."""
    if isinstance(source, Mapping):
        return dict(source), None
    if isinstance(source, (str, os.PathLike)):
        p = Path(source)
        if not p.is_file():
            raise MeshContractError(f"mesh manifest file not found: {p}")
        text = p.read_text(encoding="utf-8")
        if p.suffix.lower() == ".json":
            try:
                data = json.loads(text)
            except ValueError as exc:
                raise MeshContractError(f"invalid manifest JSON {p}: {exc}") from exc
        else:
            try:
                import yaml

                data = yaml.safe_load(text)
            except Exception as exc:  # noqa: BLE001
                raise MeshContractError(f"invalid manifest YAML {p}: {exc}") from exc
        if not isinstance(data, Mapping):
            raise MeshContractError("mesh manifest top-level must be a mapping")
        return dict(data), p
    raise MeshContractError("mesh manifest source must be a mapping or file path")


def mesh_inventory_from_source(source: Any, *,
                               base_dir: Optional[str | Path] = None) -> MeshInventory:
    """Assemble a MeshInventory from a mapping or YAML/JSON manifest path."""
    data, src_path = load_mesh_manifest(source)
    bdir = base_dir if base_dir is not None else (src_path.parent if src_path else None)
    return MeshInventory.from_dict(
        data, source=str(src_path) if src_path else "mapping", base_dir=bdir)


EXAMPLE_MANIFEST: Dict[str, Any] = {
    "schema_version": "1.0",
    "mesh": {
        "file": "models/example_existing_mesh.msh.h5",
        "format": "fluent_mesh",
        "units": "m",
    },
    "zones": [
        {"name": "farfield", "type": "pressure-far-field",
         "role_hints": ["farfield"], "aliases": ["far_field"]},
        {"name": "body", "type": "wall", "role_hints": ["force_wall"]},
        {"name": "fin_1", "type": "wall", "role_hints": ["force_wall"]},
        {"name": "fin_2", "type": "wall", "role_hints": ["force_wall"]},
    ],
    "bindings": {
        "farfield": "farfield",
        "force_wall": ["body", "fin_1", "fin_2"],
    },
    "model": {
        "coordinate_system": "solver_xyz",
        "reference": {
            "S_ref_m2": 0.01227,
            "d_ref_m": 0.35,
            "moment_center": [0.28, 0.0, 0.0],
            "moment_center_semantic": "CG",
        },
        "axes": {
            "lift_axis": "y", "drag_axis": "x", "moment_axis": "z",
            "body_x_aft": "+X", "normal_axis": "+Y",
            "side_axis": "+Z", "pitch_moment_axis": "+Z",
            "alpha_plane": "XY",
        },
        "flow": {
            "gauge_pressure_pa": 0.0,
            "operating_pressure_pa": 101325.0,
            "static_temperature_k": 288.15,
            "velocity_m_s": 260.0,
            "density_kg_m3": 1.0,
        },
    },
}


@dataclass
class ZoneBinding:
    """Result of exact role binding, including questions and binding hash."""

    schema_version: str
    bindings: Dict[str, Dict[str, Any]]
    unresolved: List[Dict[str, Any]]
    questions: List[Dict[str, Any]]
    status: str
    needs_input: bool
    binding_hash: str
    inventory_hash: str
    source: str
    rules: List[str]
    required_roles: List[str]
    case_insensitive: bool = False
    warnings: List[str] = field(default_factory=list)

    def bound_zones(self, role: str) -> List[str]:
        cid = _canonical_role(role)
        entry = self.bindings.get(cid) or {}
        return [str(x) for x in (entry.get("zones") or [])]

    def bound_zone(self, role: str) -> Optional[str]:
        zones = self.bound_zones(role)
        return zones[0] if len(zones) == 1 else None

    def role_zones(self, role: str) -> List[str]:
        return self.bound_zones(role)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "status": self.status,
            "needs_input": bool(self.needs_input),
            "binding_hash": self.binding_hash,
            "inventory_hash": self.inventory_hash,
            "required_roles": list(self.required_roles),
            "case_insensitive": bool(self.case_insensitive),
            "bindings": {
                role: {"zones": list(info.get("zones") or []),
                       "match": info.get("match")}
                for role, info in sorted(self.bindings.items())
            },
            "unresolved": [dict(x) for x in self.unresolved],
            "questions": [dict(q) for q in self.questions],
            "source": self.source,
            "rules": list(self.rules),
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ZoneBinding":
        if not isinstance(data, Mapping):
            raise MeshContractError("zone binding must be a mapping")
        raw_bindings = data.get("bindings")
        if raw_bindings is None:
            raw_bindings = {}
        if not isinstance(raw_bindings, Mapping):
            raise MeshContractError("zone binding bindings must be a mapping")
        cleaned_bindings: Dict[str, Dict[str, Any]] = {}
        for k, v in raw_bindings.items():
            if not isinstance(v, Mapping):
                raise MeshContractError("zone binding role entries must be mappings")
            cleaned_bindings[str(k)] = dict(v)

        def _raw_list(key: str) -> List[Any]:
            value = data.get(key)
            if value is None:
                return []
            if not isinstance(value, (list, tuple)):
                raise MeshContractError(f"zone binding {key} must be an array")
            for item in value:
                if not isinstance(item, Mapping):
                    raise MeshContractError(f"zone binding {key} entries must be mappings")
            return list(value)

        def _raw_str_list(key: str) -> List[str]:
            value = data.get(key)
            if value is None:
                return []
            if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
                raise MeshContractError(f"zone binding {key} must be an array of strings")
            return [str(x) for x in value]

        return cls(
            schema_version=str(data.get("schema_version") or BINDING_SCHEMA_VERSION),
            bindings=cleaned_bindings,
            unresolved=[dict(x) for x in _raw_list("unresolved")],
            questions=[dict(q) for q in _raw_list("questions")],
            status=str(data.get("status") or "needs_input"),
            needs_input=bool(data.get("needs_input", True)),
            binding_hash=str(data.get("binding_hash") or ""),
            inventory_hash=str(data.get("inventory_hash") or ""),
            source=str(data.get("source") or ""),
            rules=_raw_str_list("rules"),
            required_roles=_raw_str_list("required_roles"),
            case_insensitive=bool(data.get("case_insensitive", False)),
            warnings=_raw_str_list("warnings"),
        )


def _role_question(role: str, kind: str, candidates: Sequence[str],
                   spec: Mapping[str, Any], message: str,
                   extra: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    q = {
        "id": f"zone_binding.{role}.{kind}",
        "kind": kind,
        "role": role,
        "required": True,
        "required_for": list(spec.get("required_for") or ["study_plan", "solver_yaml"]),
        "type": "multi_choice" if spec.get("multiple") else "single_choice",
        "candidates": list(candidates),
        "prompt": message,
        "why": (
            "关键求解角色必须由真实 zone 名显式确认；禁止模糊匹配或自动猜测测力壁/来流边界。"
        ),
    }
    if extra:
        q.update(dict(extra))
    return q


def bind_roles(inventory: MeshInventory, *,
               explicit_bindings: Optional[Mapping[str, Any]] = None,
               required_roles: Sequence[str] = DEFAULT_REQUIRED_ROLES,
               case_insensitive: bool = False) -> ZoneBinding:
    """Resolve required roles using exact rules only; return questions if blocked."""
    if not isinstance(inventory, MeshInventory):
        raise MeshContractError("inventory must be a MeshInventory")
    inv_hash = inventory.inventory_hash()
    manifest_bindings = inventory.bindings
    if manifest_bindings is None:
        manifest_bindings = {}
    if not isinstance(manifest_bindings, Mapping):
        raise MeshContractError("inventory.bindings must be a mapping")
    if explicit_bindings is not None and not isinstance(explicit_bindings, Mapping):
        raise MeshContractError("explicit_bindings must be a mapping")
    if (isinstance(required_roles, (str, bytes))
            or not isinstance(required_roles, Sequence)):
        raise MeshContractError("required_roles must be a sequence of role names")
    # Lead-confirmed source semantics:
    # * explicit_bindings is not None -> it is the ONLY authoritative binding
    #   source for this call; manifest bindings are ignored completely.
    # * explicit_bindings is None -> manifest bindings are the single effective
    #   source (if present); otherwise role_hints/name/alias/unique-type resolve.
    # Duplicate alias/conflict detection is applied inside the used source only;
    # the manifest and an explicit argument are never merged into duplicates.
    if explicit_bindings is not None:
        effective_bindings: Mapping[str, Any] = explicit_bindings
        effective_source = "explicit_argument"
    else:
        effective_bindings = manifest_bindings
        effective_source = ("manifest_bindings" if effective_bindings
                            else "inventory_roles")

    # canonicalize declarations from the single effective source
    canonical_required: List[str] = []
    for r in required_roles:
        cr = _canonical_role(r)
        if cr and cr not in canonical_required:
            canonical_required.append(cr)
    declarations: Dict[str, List[Dict[str, Any]]] = {}

    def _collect_declarations(raw: Mapping[str, Any], source: str) -> None:
        for raw_role in sorted(raw.keys(), key=lambda x: str(x)):
            role = _canonical_role(raw_role)
            if not role:
                continue
            declarations.setdefault(role, []).append({
                "source": source,
                "raw_key": str(raw_role),
                "value": _plain_copy(raw[raw_role]),
            })

    if effective_bindings:
        _collect_declarations(effective_bindings, effective_source)

    explicit: Dict[str, Any] = {}
    pre_issues: Dict[str, List[Dict[str, Any]]] = {}
    for role in sorted(declarations):
        decls = declarations[role]
        if len(decls) == 1:
            explicit[role] = decls[0]["value"]
            continue
        values = [d["value"] for d in decls]
        try:
            first_canon = canonical_json(values[0])
            conflict = any(canonical_json(v) != first_canon for v in values[1:])
        except Exception:  # noqa: BLE001
            conflict = any(v != values[0] for v in values[1:])
        kind = "conflicting_binding" if conflict else "duplicate_alias"
        raw_keys = [d["raw_key"] for d in decls]
        sources = sorted({d["source"] for d in decls})
        message = (
            f"角色 {role} 有 {len(decls)} 个规范化后指向同一 canonical role 的声明 "
            f"(raw_keys={raw_keys}, sources={sources})；"
            + ("目标不一致（冲突）" if conflict else "目标相同但仍属重复别名")
            + "，不静默取第一个。请删除/合并重复声明后重试。"
        )
        pre_issues[role] = [{
            "role": role,
            "kind": kind,
            "required": True,
            "raw_keys": raw_keys,
            "aliases": [dict(d) for d in decls],
            "targets": values,
            "conflict": bool(conflict),
            "candidates": [],
            "message": message,
        }]
    all_roles = list(canonical_required)
    for role in sorted(explicit):
        if role not in all_roles:
            all_roles.append(role)
    for role in sorted(pre_issues):
        if role not in all_roles:
            all_roles.append(role)

    zone_names = [z.name for z in inventory.zones]
    zones_sorted = sorted(inventory.zones, key=lambda z: (z.name.casefold(), z.name))
    bindings: Dict[str, Dict[str, Any]] = {}
    unresolved: List[Dict[str, Any]] = []
    questions: List[Dict[str, Any]] = []
    warnings: List[str] = []

    def _name_match(name: str) -> Optional[Zone]:
        exact = [z for z in zones_sorted if z.name == name]
        if exact:
            return exact[0] if len(exact) == 1 else None
        if case_insensitive:
            fold = [z for z in zones_sorted if z.name.casefold() == name.casefold()]
            if len(fold) == 1:
                return fold[0]
        return None

    def _alias_matches(token: str) -> List[Zone]:
        out = []
        token_cf = token.casefold()
        for z in zones_sorted:
            if token in z.aliases:
                out.append(z)
            elif case_insensitive and any(a.casefold() == token_cf for a in z.aliases):
                out.append(z)
        return out

    def _resolve_name_token(token: str) -> Tuple[Optional[Zone], str, List[Zone]]:
        """Resolve explicit name/alias token to one zone; returns (zone, kind, ambiguous candidates)."""
        z = _name_match(token)
        if z is not None:
            kind = "exact_name" if z.name == token else "exact_name_casefold"
            return z, kind, []
        exact_names = [zz for zz in zones_sorted if zz.name == token]
        if len(exact_names) > 1:
            return None, "ambiguous", exact_names
        aliases = _alias_matches(token)
        if len(aliases) == 1:
            z = aliases[0]
            exact_alias = token in z.aliases
            return z, ("declared_alias" if exact_alias else "declared_alias_casefold"), []
        if len(aliases) > 1:
            return None, "ambiguous_alias", aliases
        return None, "unknown", []

    for role in all_roles:
        spec = ROLE_SPECS.get(role) or {
            "multiple": False, "types": (), "required_for": ["study_plan", "solver_yaml"],
        }
        multiple = bool(spec.get("multiple"))
        resolved: Optional[Dict[str, Any]] = None
        issue: Optional[Dict[str, Any]] = None

        if role in pre_issues:
            # Duplicate canonical aliases/conflicting declarations are never
            # silently collapsed to the first value.  No binding is produced
            # for this role; the structured issue/questions are the outcome.
            for pre in pre_issues[role]:
                unresolved.append(dict(pre))
                warnings.append(str(pre.get("message") or ""))
                extra = {
                    "raw_keys": list(pre.get("raw_keys") or []),
                    "aliases": [dict(a) for a in (pre.get("aliases") or [])],
                    "targets": list(pre.get("targets") or []),
                    "conflict": bool(pre.get("conflict")),
                }
                q = _role_question(role, pre["kind"], [], spec,
                                   str(pre.get("message") or ""), extra=extra)
                if multiple:
                    q["allow_multiple"] = True
                questions.append(q)
            continue

        if role in explicit:
            raw_val = explicit[role]
            if isinstance(raw_val, str):
                requested = [raw_val]
            elif isinstance(raw_val, (list, tuple)):
                requested = [str(x) for x in raw_val if x is not None and str(x).strip()]
            else:
                requested = []
                issue = {
                    "role": role, "kind": "invalid_binding",
                    "candidates": [], "required": True,
                    "message": f"角色 {role} 的显式绑定必须是 zone 名或名称列表",
                }
            if issue is None:
                if not requested:
                    issue = {
                        "role": role, "kind": "missing", "candidates": [],
                        "required": True,
                        "message": f"角色 {role} 的显式绑定为空",
                    }
                elif not multiple and len(requested) != 1:
                    issue = {
                        "role": role, "kind": "count_mismatch",
                        "candidates": requested, "required": True,
                        "message": f"角色 {role} 需要唯一 zone，实际绑定 {len(requested)} 个",
                    }
                else:
                    picked: List[str] = []
                    matches: List[str] = []
                    problems: List[Dict[str, Any]] = []
                    for token in requested:
                        z, kind, amb = _resolve_name_token(token)
                        if z is not None:
                            if z.name not in picked:
                                picked.append(z.name)
                            matches.append(kind)
                        elif kind in ("ambiguous", "ambiguous_alias"):
                            problems.append({
                                "role": role, "kind": "ambiguous_alias",
                                "candidates": [x.name for x in amb], "required": True,
                                "message": (
                                    f"显式绑定 {token!r} 匹配到多个 zone: "
                                    + ", ".join(x.name for x in amb)),
                            })
                        else:
                            problems.append({
                                "role": role, "kind": "unknown_zone",
                                "candidates": [], "requested": token, "required": True,
                                "message": (
                                    f"角色 {role} 显式绑定的 zone {token!r} 不存在；"
                                    "不会自动近似匹配。"),
                            })
                    if problems:
                        issue = problems[0]
                        if len(problems) > 1:
                            issue["additional_problems"] = problems[1:]
                    elif not picked:
                        issue = {
                            "role": role, "kind": "missing", "candidates": [],
                            "required": True,
                            "message": f"角色 {role} 未解析到任何 zone",
                        }
                    elif not multiple and len(picked) != 1:
                        issue = {
                            "role": role, "kind": "count_mismatch",
                            "candidates": picked, "required": True,
                            "message": f"角色 {role} 需要唯一 zone，解析到 {picked}",
                        }
                    else:
                        unique_matches = list(dict.fromkeys(matches))
                        match_kind = ("explicit" if unique_matches == ["exact_name"]
                                      else "explicit:" + "+".join(unique_matches))
                        resolved = {"zones": sorted(picked), "match": match_kind}
        else:
            # 1) declared role hints
            hints = [z for z in zones_sorted if role in z.role_hints]
            if hints:
                if not multiple and len(hints) > 1:
                    issue = {
                        "role": role, "kind": "ambiguous",
                        "candidates": [z.name for z in hints], "required": True,
                        "message": (
                            f"角色 {role} 有多个声明 role_hint 的候选: "
                            + ", ".join(z.name for z in hints)),
                    }
                else:
                    resolved = {"zones": [z.name for z in hints],
                                "match": "declared_role_hint"}
            else:
                # 2) exact zone name equal to role
                name_hits = [z for z in zones_sorted
                             if z.name == role or (case_insensitive and z.name.casefold() == role.casefold())]
                if name_hits:
                    if len(name_hits) > 1:
                        issue = {
                            "role": role, "kind": "ambiguous",
                            "candidates": [z.name for z in name_hits], "required": True,
                            "message": f"角色 {role} 匹配多个同名 zone",
                        }
                    else:
                        kind = "exact_name" if name_hits[0].name == role else "exact_name_casefold"
                        resolved = {"zones": [name_hits[0].name], "match": kind}
                else:
                    # 3) declared zone aliases equal to role
                    alias_hits = _alias_matches(role)
                    if alias_hits:
                        if len(alias_hits) > 1:
                            issue = {
                                "role": role, "kind": "ambiguous_alias",
                                "candidates": [z.name for z in alias_hits], "required": True,
                                "message": (
                                    f"角色 {role} 作为声明别名匹配多个 zone: "
                                    + ", ".join(z.name for z in alias_hits)),
                            }
                        else:
                            z = alias_hits[0]
                            resolved = {
                                "zones": [z.name],
                                "match": ("declared_alias" if role in z.aliases
                                          else "declared_alias_casefold"),
                            }
                    else:
                        # 4) unique type-compatible candidate only
                        types = tuple(spec.get("types") or ())
                        type_hits = [z for z in zones_sorted if z.zone_type in types]
                        if len(type_hits) == 1:
                            resolved = {"zones": [type_hits[0].name],
                                        "match": "unique_type"}
                        elif len(type_hits) > 1:
                            issue = {
                                "role": role, "kind": "ambiguous",
                                "candidates": [z.name for z in type_hits],
                                "required": True,
                                "message": (
                                    f"角色 {role} 有 {len(type_hits)} 个类型兼容的候选 zone: "
                                    + ", ".join(z.name for z in type_hits)
                                    + "；需要显式绑定/声明 role_hint。"),
                            }
                        else:
                            issue = {
                                "role": role, "kind": "missing",
                                "candidates": [], "required": True,
                                "message": (
                                    f"没有找到可绑定到角色 {role} 的 zone "
                                    f"(允许类型: {', '.join(types) or '无'})。"),
                            }

        if resolved is not None:
            # verify resolved zones actually exist in inventory
            znames = sorted(set(resolved["zones"]))
            missing = [n for n in znames if _name_match(n) is None]
            if missing:
                issue = {
                    "role": role, "kind": "unknown_zone",
                    "candidates": missing, "required": True,
                    "message": f"角色 {role} 解析到不存在的 zone: {missing}",
                }
            elif not multiple and len(znames) != 1:
                issue = {
                    "role": role, "kind": "count_mismatch",
                    "candidates": znames, "required": True,
                    "message": f"角色 {role} 需要唯一 zone，实际 {znames}",
                }
            else:
                bindings[role] = {"zones": znames, "match": resolved["match"]}
        if issue is not None:
            unresolved.append(issue)
            extra = {}
            if issue.get("requested"):
                extra["requested"] = issue["requested"]
            if issue.get("additional_problems"):
                extra["additional_problems"] = issue["additional_problems"]
            if not issue.get("candidates"):
                extra["available_zones"] = zone_names
            q = _role_question(role, issue["kind"], issue.get("candidates") or [],
                               spec, issue["message"], extra=extra)
            if multiple:
                q["allow_multiple"] = True
            questions.append(q)

    questions.sort(key=lambda q: q["id"])
    unresolved.sort(key=lambda u: (u.get("role", ""), u.get("kind", "")))
    bindings = dict(sorted(bindings.items()))
    for u in unresolved:
        msg = str(u.get("message") or "")
        if msg and msg not in warnings:
            warnings.append(msg)
    warnings = sorted(set(warnings))
    needs_input = bool(questions)
    rules = [
        "explicit_bindings when not None is the ONLY authoritative binding source; manifest bindings are ignored (never merged)",
        "with explicit_bindings=None, manifest bindings are the single effective source; otherwise role_hints/name/alias/unique-type precedence applies",
        "duplicate canonical aliases/declarations inside the effective source (same or different target) are never silently first-wins; they produce structured unresolved/questions and needs_input",
        "otherwise precedence: declared role_hints > exact zone name > declared zone alias > unique type-compatible candidate",
        ("case-insensitive exact comparison enabled; no substring/glob/fuzzy matching"
         if case_insensitive else "case-sensitive exact comparison; no substring/glob/fuzzy matching"),
        "farfield is single-zone; force_wall is multi-zone and requires explicit list, declared role_hints, or unique candidate",
        "missing role or multiple candidates -> structured needs_input/questions; no automatic guessing",
    ]
    hash_payload = {
        "schema_version": BINDING_SCHEMA_VERSION,
        "inventory_hash": inv_hash,
        "source": effective_source,
        "required_roles": canonical_required,
        "case_insensitive": bool(case_insensitive),
        "bindings": bindings,
        "unresolved": _plain_copy(unresolved),
        "warnings": list(warnings),
        "status": "needs_input" if needs_input else "resolved",
    }
    b_hash = sha256_canonical(hash_payload)
    return ZoneBinding(
        schema_version=BINDING_SCHEMA_VERSION,
        bindings=bindings,
        unresolved=unresolved,
        questions=questions,
        status=("needs_input" if needs_input else "resolved"),
        needs_input=needs_input,
        binding_hash=b_hash,
        inventory_hash=inv_hash,
        source=str(effective_source),
        rules=rules,
        required_roles=canonical_required,
        case_insensitive=bool(case_insensitive),
        warnings=warnings,
    )


def binding_from_source(inventory: MeshInventory, *,
                        manifest_bindings: Optional[Mapping[str, Any]] = None,
                        explicit_bindings: Optional[Mapping[str, Any]] = None,
                        required_roles: Sequence[str] = DEFAULT_REQUIRED_ROLES,
                        case_insensitive: bool = False) -> ZoneBinding:
    """Convenience: use manifest bindings unless explicit_bindings is supplied."""
    if explicit_bindings is None and manifest_bindings is not None:
        explicit_bindings = manifest_bindings
    return bind_roles(inventory, explicit_bindings=explicit_bindings,
                      required_roles=required_roles,
                      case_insensitive=case_insensitive)


def bind_zones(inventory: MeshInventory, *,
               explicit_bindings: Optional[Mapping[str, Any]] = None,
               required_roles: Sequence[str] = DEFAULT_REQUIRED_ROLES,
               case_insensitive: bool = False) -> ZoneBinding:
    """Alias of :func:`bind_roles` with a role/zone-oriented name."""
    return bind_roles(inventory, explicit_bindings=explicit_bindings,
                      required_roles=required_roles,
                      case_insensitive=case_insensitive)
