"""Optional offline/mock adapter skeleton for PyAnsys in route A.

This module is deliberately a *planning-only* boundary between CFDAutoPipe's
route-A recipe layer and two optional Ansys client packages:

* ``ansys-geometry-core`` (PyAnsys Geometry, inspected against 0.15.5)
* ``ansys-meshing-prime`` (PyPrimeMesh, inspected against 0.10.4)

It never launches or connects to SpaceClaim, Discovery, the Geometry service,
Prime Server, Fluent or MPI, and it never checks out a license.  The Ansys
packages are optional: nothing here imports them at module import time, and
``probe_pyansys_backends(include_api=False)`` reads distribution metadata and
checks package paths without importing them.  ``include_api=True`` performs
read-only imports of the client modules to verify symbol presence; it still
does not start a service.

The builders return plain JSON-serialisable dictionaries that are explicitly
marked ``executable=False``.  A future, separately approved executor must add
license/service checks, live entity readback, unit conversion and Fluent
solver-mode quality gates.  The real API findings behind these plan shapes are
recorded in the internal evaluation report (not distributed with this
repository).
"""
from __future__ import annotations

import copy
import importlib
import importlib.metadata
import importlib.util
import math
import numbers
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

__all__ = [
    "API_VERIFIED_AGAINST",
    "GEOMETRY_DISTRIBUTION",
    "PRIME_DISTRIBUTION",
    "PROBE_SCHEMA_VERSION",
    "PyAnsysPlanError",
    "SCHEMA_VERSION",
    "build_geometry_cleanup_request",
    "build_prime_mesh_plan",
    "probe_pyansys_backends",
]

SCHEMA_VERSION = "route_a_pyansys_plan/0.1"
PROBE_SCHEMA_VERSION = "route_a_pyansys_probe/0.1"
GEOMETRY_DISTRIBUTION = "ansys-geometry-core"
PRIME_DISTRIBUTION = "ansys-meshing-prime"
GEOMETRY_MODULE = "ansys.geometry.core"
PRIME_MODULE = "ansys.meshing.prime"

#: Versions whose installed APIs were inspected read-only for this skeleton.
API_VERIFIED_AGAINST = {
    GEOMETRY_DISTRIBUTION: "0.15.5",
    PRIME_DISTRIBUTION: "0.10.4",
}


class PyAnsysPlanError(ValueError):
    """Invalid plan input (stable ``code`` for callers/tests)."""

    def __init__(self, message: str, *, code: str = "invalid_plan_input"):
        super().__init__(message)
        self.code = code

    def to_dict(self) -> dict[str, Any]:
        return {"success": False, "error": self.code, "message": str(self)}


# ---------------------------------------------------------------------------
# Capability probe (read-only, never starts a service)
# ---------------------------------------------------------------------------

# Dotted attribute paths checked only when include_api=True.  These are the
# client classes/functions that the plan schema refers to, not an execution
# whitelist for live calls.
_GEOMETRY_API_CHECK: dict[str, tuple[str, ...]] = {
    "ansys.geometry.core": (
        "Modeler",
        "launch_modeler_with_geometry_service",
        "launch_modeler_with_spaceclaim",
        "launch_modeler_with_discovery",
        "launch_modeler_with_core_service",
        "launch_docker_modeler",
        "launch_remote_modeler",
    ),
    "ansys.geometry.core.misc.options": (
        "ImportOptions",
        "TessellationOptions",
        "FMDExportOptions",
        "PMDBExportOptions",
    ),
    "ansys.geometry.core.designer.design": ("Design", "DesignFileFormat"),
    "ansys.geometry.core.tools.repair_tools": ("RepairTools",),
    "ansys.geometry.core.tools.prepare_tools": ("PrepareTools",),
    "ansys.geometry.core.modeler": ("Modeler",),
}

_PRIME_API_CHECK: dict[str, tuple[str, ...]] = {
    "ansys.meshing.prime": (
        "launch_prime",
        "Model",
        "FileIO",
        "ImportCadParams",
        "GlobalSizingParams",
        "CurvatureSizingParams",
        "ProximitySizingParams",
        "SoftSizingParams",
        "HardSizingParams",
        "BoiSizingParams",
        "ScopeDefinition",
        "PrismControl",
        "PrismControlGrowthParams",
        "AutoMeshParams",
        "AutoMesh",
        "AutoMeshResults",
        "VolumeFillType",
        "VolumeSearch",
        "VolumeQualitySummaryParams",
        "CellQualityMeasure",
        "CheckMeshParams",
        "CheckMeshResults",
        "SurfaceUtilities",
        "CreateBOIParams",
        "BOIType",
        "ExportFluentMeshingMeshParams",
        "ExportFluentCaseParams",
        "ExportSTLParams",
        "SizeControl",
        "ControlData",
        "SizeField",
        "VolumetricSizeFieldComputeParams",
        "VolumeMeshTool",
        "Part",
        "Wrapper",
        "WrapperControl",
        "WrapParams",
        "Surfer",
    ),
}


def _package_present(module_name: str) -> bool:
    """Check a dotted package path without importing the optional package."""
    parts = module_name.split(".")
    try:
        spec = importlib.util.find_spec(parts[0])
    except (ImportError, AttributeError, ValueError):
        return False
    if spec is None:
        return False
    if len(parts) == 1:
        return True
    locations = spec.submodule_search_locations
    if not locations:
        return False
    rel = Path(*parts[1:]) / "__init__.py"
    try:
        return any((Path(loc) / rel).is_file() for loc in locations)
    except OSError:
        return False


def _walk_attr(obj: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        obj = getattr(obj, part)
    return obj


def _probe_backend(
    distribution: str,
    module: str,
    api_check: Mapping[str, Sequence[str]],
    *,
    include_api: bool,
) -> dict[str, Any]:
    version: str | None = None
    requires_python: str | None = None
    metadata_error: str | None = None
    try:
        version = importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        pass
    except Exception as exc:  # corrupted metadata must not break planning
        metadata_error = f"{type(exc).__name__}: {exc}"
    if version is not None:
        try:
            requires_python = importlib.metadata.metadata(distribution).get(
                "Requires-Python"
            )
        except Exception as exc:
            if metadata_error is None:
                metadata_error = f"{type(exc).__name__}: {exc}"

    spec_found = _package_present(module)
    info: dict[str, Any] = {
        "distribution": distribution,
        "module": module,
        "distribution_installed": version is not None,
        "version": version,
        "requires_python": requires_python,
        "module_spec_found": spec_found,
        "available": bool(spec_found),
        "import_checked": False,
        "import_ok": None,
        "api_ok": None,
        "missing_api": [],
        "error": metadata_error,
        "service_launched": False,
    }
    if spec_found and version is not None:
        info["status"] = "available_offline_metadata"
    elif spec_found:
        info["status"] = "importable_version_unknown"
    elif version is not None:
        info["status"] = "distribution_found_but_module_missing"
    else:
        info["status"] = "not_installed"

    if include_api and spec_found:
        info["import_checked"] = True
        missing: list[str] = []
        import_errors: list[str] = []
        imported_any = False
        for mod_name, attrs in api_check.items():
            try:
                mod = importlib.import_module(mod_name)
                imported_any = True
            except Exception as exc:
                import_errors.append(f"{mod_name}: {type(exc).__name__}: {exc}")
                continue
            for attr in attrs:
                try:
                    _walk_attr(mod, attr)
                except AttributeError:
                    missing.append(f"{mod_name}.{attr}")
        info["missing_api"] = missing
        info["import_ok"] = imported_any and not import_errors
        info["api_ok"] = bool(imported_any and not import_errors and not missing)
        if import_errors:
            info["error"] = "; ".join(import_errors)
        if info["api_ok"]:
            info["status"] = "api_verified_offline_no_service"
        elif not imported_any:
            info["status"] = "import_failed"
        else:
            info["status"] = "api_incomplete"
    return info


def probe_pyansys_backends(*, include_api: bool = False) -> dict[str, Any]:
    """Return read-only availability information for both optional backends.

    Parameters
    ----------
    include_api:
        When ``True`` and a package is present, import the client modules and
        verify the required class/function names.  This is still offline:
        no launcher is called, no server is contacted and no license is used.
        When ``False`` (default), only distribution metadata and package paths
        are read; ``ansys`` is not imported.
    """
    geometry = _probe_backend(
        GEOMETRY_DISTRIBUTION,
        GEOMETRY_MODULE,
        _GEOMETRY_API_CHECK,
        include_api=include_api,
    )
    prime = _probe_backend(
        PRIME_DISTRIBUTION,
        PRIME_MODULE,
        _PRIME_API_CHECK,
        include_api=include_api,
    )
    backends = {"geometry": geometry, "prime": prime}
    return {
        "schema_version": PROBE_SCHEMA_VERSION,
        "mode": "read_only_probe_no_service_launch",
        "service_launched": False,
        "license_checked": False,
        "include_api": bool(include_api),
        "python": {
            "version": ".".join(str(v) for v in sys.version_info[:3]),
            "executable": sys.executable,
        },
        "backends": backends,
        "any_available": any(b["available"] for b in backends.values()),
        "all_available": all(b["available"] for b in backends.values()),
        "notes": [
            "Metadata/package-path probe only unless include_api=True.",
            "include_api=True imports client modules read-only; it never calls a launcher or checks a license.",
            "Installed packages may be older than PyPI latest; this probe performs no network access.",
        ],
    }


# ---------------------------------------------------------------------------
# Shared API bindings and validators
# ---------------------------------------------------------------------------

_API_BINDINGS: dict[str, Any] = {
    "geometry": {
        "distribution": GEOMETRY_DISTRIBUTION,
        "module": GEOMETRY_MODULE,
        "launch": [
            "ansys.geometry.core.launch_modeler_with_geometry_service",
            "ansys.geometry.core.launch_modeler_with_spaceclaim",
            "ansys.geometry.core.launch_modeler_with_discovery",
            "ansys.geometry.core.launch_modeler_with_core_service",
            "ansys.geometry.core.launch_docker_modeler",
            "ansys.geometry.core.launch_remote_modeler",
        ],
        "import": "ansys.geometry.core.modeler.Modeler.open_file",
        "import_options": "ansys.geometry.core.misc.options.ImportOptions",
        "inspect": "ansys.geometry.core.tools.repair_tools.RepairTools.inspect_geometry",
        "repair": "ansys.geometry.core.tools.repair_tools.RepairTools.repair_geometry",
        "stitch": "ansys.geometry.core.tools.repair_tools.RepairTools.find_and_fix_stitch_faces",
        "share_topology": "ansys.geometry.core.tools.prepare_tools.PrepareTools.share_topology",
        "enhanced_share_topology": "ansys.geometry.core.tools.prepare_tools.PrepareTools.enhanced_share_topology",
        "tessellate": "ansys.geometry.core.designer.design.Design.get_raw_tessellation",
        "tessellate_single_body": "ansys.geometry.core.designer.body.Body.get_raw_tessellation",
        "tessellation_options": "ansys.geometry.core.misc.options.TessellationOptions",
        "create_named_selection": "ansys.geometry.core.designer.design.Design.create_named_selection",
        "get_named_selections": "ansys.geometry.core.designer.design.Design.get_named_selections",
        "export": "ansys.geometry.core.designer.design.Design.download",
        "export_formats": "ansys.geometry.core.designer.design.DesignFileFormat",
    },
    "prime": {
        "distribution": PRIME_DISTRIBUTION,
        "module": PRIME_MODULE,
        "launch": "ansys.meshing.prime.launch_prime",
        "model": "ansys.meshing.prime.Model",
        "import": "ansys.meshing.prime.FileIO.import_cad",
        "import_params": "ansys.meshing.prime.ImportCadParams",
        "global_sizing": "ansys.meshing.prime.Model.set_global_sizing_params",
        "global_sizing_params": "ansys.meshing.prime.GlobalSizingParams",
        "create_size_control": "ansys.meshing.prime.ControlData.create_size_control",
        "curvature_sizing": "ansys.meshing.prime.SizeControl.set_curvature_sizing_params",
        "proximity_sizing": "ansys.meshing.prime.SizeControl.set_proximity_sizing_params",
        "soft_sizing": "ansys.meshing.prime.SizeControl.set_soft_sizing_params",
        "hard_sizing": "ansys.meshing.prime.SizeControl.set_hard_sizing_params",
        "boi_sizing": "ansys.meshing.prime.SizeControl.set_boi_sizing_params",
        "size_scope": "ansys.meshing.prime.SizeControl.set_scope",
        "size_field": "ansys.meshing.prime.SizeField.compute_volumetric",
        "create_boi": "ansys.meshing.prime.SurfaceUtilities.create_boi",
        "create_boi_params": "ansys.meshing.prime.CreateBOIParams",
        "create_prism_control": "ansys.meshing.prime.ControlData.create_prism_control",
        "prism_surface_scope": "ansys.meshing.prime.PrismControl.set_surface_scope",
        "prism_growth": "ansys.meshing.prime.PrismControl.set_growth_params",
        "prism_growth_params": "ansys.meshing.prime.PrismControlGrowthParams",
        "volume_mesh": "ansys.meshing.prime.AutoMesh.mesh",
        "volume_mesh_params": "ansys.meshing.prime.AutoMeshParams",
        "check_mesh": "ansys.meshing.prime.VolumeMeshTool.check_mesh",
        "check_mesh_params": "ansys.meshing.prime.CheckMeshParams",
        "quality_summary": "ansys.meshing.prime.VolumeSearch.get_volume_quality_summary",
        "quality_summary_params": "ansys.meshing.prime.VolumeQualitySummaryParams",
        "export_fluent_mesh": "ansys.meshing.prime.FileIO.export_fluent_meshing_mesh",
        "export_fluent_case": "ansys.meshing.prime.FileIO.export_fluent_case",
        "export_stl": "ansys.meshing.prime.FileIO.export_stl",
    },
}

# Supported formats for Modeler.open_file follow the 0.15.5 docstring's
# supported CAD readers (AutoCAD, CATIA, Creo, IGES, Inventor, JT, NX, Rhino,
# Solid Edge, SOLIDWORKS, STEP AP242).  STL is intentionally absent.
_GEOMETRY_IMPORT_SUFFIXES = frozenset({
    ".scdocx", ".scdoc", ".dsco", ".pmdb", ".fmd",
    ".step", ".stp", ".iges", ".igs",
    ".sat", ".sab", ".x_t", ".x_b", ".jt",
    ".catpart", ".catproduct", ".3dxml", ".cgr",
    ".prt", ".asm", ".sldprt", ".sldasm", ".ipt", ".iam",
    ".dwg", ".dxf", ".3dm",
})

# Prime FileIO.import_cad docstring-supported suffixes (including STL).
_PRIME_IMPORT_SUFFIXES = frozenset({
    ".scdoc", ".scdocx", ".dsco", ".fmd", ".agdb", ".pmdb", ".meshdat",
    ".mechdat", ".dsdb", ".cmdb", ".sat", ".sab", ".dwg", ".dxf", ".model",
    ".exp", ".catpart", ".catproduct", ".cgr", ".3dxml", ".prt", ".asm",
    ".iges", ".igs", ".ipt", ".iam", ".jt", ".x_t", ".x_b", ".par", ".psm",
    ".sldprt", ".sldasm", ".step", ".stp", ".stl", ".plmxml", ".tgf",
})

_IMPORT_OPTION_DEFAULTS: dict[str, bool] = {
    "cleanup_bodies": False,
    "import_coordinate_systems": False,
    "import_curves": False,
    "import_hidden_components_and_geometry": False,
    "import_names": False,
    "import_planes": False,
    "import_points": False,
    "import_named_selections": True,
}

_GEOMETRY_LAUNCHERS = frozenset({
    "launch_modeler_with_geometry_service",
    "launch_modeler_with_spaceclaim",
    "launch_modeler_with_discovery",
    "launch_modeler_with_core_service",
    "launch_docker_modeler",
    "launch_remote_modeler",
})

_GEOMETRY_EXPORT_FORMATS = frozenset({
    "SCDOCX", "PARASOLID_TEXT", "PARASOLID_BIN", "FMD", "STEP", "IGES",
    "PMDB", "STRIDE", "DISCO",
})

_GEOMETRY_STEP_SPECS: dict[str, dict[str, Any]] = {
    "inspect_geometry": {
        "api": "ansys.geometry.core.tools.repair_tools.RepairTools.inspect_geometry",
        "receiver": "modeler.repair_tools",
        "mutates_geometry": False,
        "optional_params": {},
    },
    "repair_geometry": {
        "api": "ansys.geometry.core.tools.repair_tools.RepairTools.repair_geometry",
        "receiver": "modeler.repair_tools",
        "mutates_geometry": True,
        "optional_params": {},
    },
    "find_and_fix_stitch_faces": {
        "api": "ansys.geometry.core.tools.repair_tools.RepairTools.find_and_fix_stitch_faces",
        "receiver": "modeler.repair_tools",
        "mutates_geometry": True,
        "optional_params": {
            "max_distance": "nonnegative_or_none",
            "allow_multiple_bodies": "bool",
            "maintain_components": "bool",
            "check_for_coincidence": "bool",
        },
    },
    "find_and_fix_extra_edges": {
        "api": "ansys.geometry.core.tools.repair_tools.RepairTools.find_and_fix_extra_edges",
        "receiver": "modeler.repair_tools",
        "mutates_geometry": True,
        "optional_params": {"comprehensive_result": "bool"},
    },
    "share_topology": {
        "api": "ansys.geometry.core.tools.prepare_tools.PrepareTools.share_topology",
        "receiver": "modeler.prepare_tools",
        "mutates_geometry": True,
        "optional_params": {"tol": "nonnegative", "preserve_instances": "bool"},
    },
    "enhanced_share_topology": {
        "api": "ansys.geometry.core.tools.prepare_tools.PrepareTools.enhanced_share_topology",
        "receiver": "modeler.prepare_tools",
        "mutates_geometry": True,
        "optional_params": {"tol": "nonnegative", "preserve_instances": "bool"},
    },
}

_SCOPE_KEYS = (
    "entity_type", "evaluation_type", "part_expression", "label_expression",
    "zone_expression",
)
_SCOPE_ENTITY_TYPES = frozenset({
    "FACEZONELETS", "EDGEZONELETS", "FACEANDEDGEZONELETS", "VOLUME",
})
_SCOPE_EVAL_TYPES = frozenset({"LABELS", "ZONES"})

_PRIME_LENGTH_UNITS = frozenset({"M", "CM", "MM", "UM", "NM", "IN", "FT"})
_PRIME_PART_CREATION_TYPES = frozenset({"MODEL", "ASSEMBLY", "PART", "BODY"})
_PRIME_CAD_ROUTES = frozenset({
    "PROGRAMCONTROLLED", "NATIVE", "WORKBENCH", "SPACECLAIM", "DISCOVERY",
})
_PRIME_VOLUME_FILL_TYPES = frozenset({"TET", "POLY", "HEXCORETET", "HEXCOREPOLY"})
_PRIME_SIZE_FIELD_TYPES = frozenset({
    "GEOMETRIC", "VOLUMETRIC", "GEODESIC", "CONSTANT", "MESHEDGEODESIC",
})
_PRIME_CELL_QUALITY_MEASURES = frozenset({
    "SKEWNESS", "ASPECTRATIO", "WARP", "ORTHOSKEW", "FLUENTASPECTRATIO",
    "INVERSEORTHOGONAL", "INVERSEORTHOGONAL_V2", "ELEMENTQUALITY",
})
_PRIME_BOI_TYPES = frozenset({"OFFSETBOX", "OFFSETSURFACE"})
_PRIME_FLOW_DIRECTIONS = frozenset({"X", "Y", "Z"})
_PRIME_PRISM_OFFSET_TYPES = frozenset({"UNIFORM", "ASPECTRATIO", "LASTRATIO"})
_PRIME_BOI_PARAM_KEYS = frozenset({
    "boi_type", "perform_initial_wrap", "wrap_size", "flow_dir", "side_scale",
    "wake_scale", "wake_levels", "suggested_part_name",
    "suggested_label_prefix", "number_of_threads",
})
_SIZE_CONTROL_PARAMS: dict[str, dict[str, str]] = {
    "CURVATURE": {
        "min": "positive", "max": "positive", "growth_rate": "growth_rate",
        "normal_angle": "positive", "use_cad_curvature": "bool",
    },
    "PROXIMITY": {
        "min": "positive", "max": "positive", "growth_rate": "growth_rate",
        "elements_per_gap": "positive", "ignore_self_proximity": "bool",
        "ignore_orientation": "bool",
    },
    "SOFT": {"max": "positive", "growth_rate": "growth_rate"},
    "HARD": {"min": "positive", "growth_rate": "growth_rate"},
    "BOI": {"max": "positive", "growth_rate": "growth_rate"},
}


def _fail(message: str, code: str) -> None:
    raise PyAnsysPlanError(message, code=code)


def _is_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _as_mapping(value: Any, label: str, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        _fail(f"{label} must be a mapping, got {type(value).__name__}", code)
    return dict(value)


def _check_keys(
    mapping: Mapping[str, Any], allowed: set[str] | frozenset[str], label: str, code: str
) -> None:
    unknown = sorted(set(mapping) - set(allowed))
    if unknown:
        _fail(f"{label} has unsupported key(s): {unknown}; allowed={sorted(allowed)}", code)


def _nonempty_str(value: Any, label: str, code: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(f"{label} must be a non-empty string, got {value!r}", code)
    if "\x00" in value:
        _fail(f"{label} must not contain NUL characters", code)
    return value.strip()


def _finite_number(
    value: Any, label: str, code: str, *, positive: bool = False, nonnegative: bool = False
) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        _fail(f"{label} must be a finite number, got {value!r}", code)
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        _fail(f"{label} must be a finite number: {exc}", code)
    if not math.isfinite(out):
        _fail(f"{label} must be finite (NaN/Inf are not allowed), got {value!r}", code)
    if positive and not out > 0.0:
        _fail(f"{label} must be > 0, got {value!r}", code)
    if nonnegative and not out >= 0.0:
        _fail(f"{label} must be >= 0, got {value!r}", code)
    return out


def _positive_int(value: Any, label: str, code: str, *, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        _fail(f"{label} must be an integer >= {minimum}, got {value!r}", code)
    return int(value)


def _int_list(value: Any, label: str, code: str) -> list[int]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        _fail(f"{label} must be a sequence of non-negative integers", code)
    out = []
    for idx, item in enumerate(value):
        out.append(_positive_int(item, f"{label}[{idx}]", code, minimum=0))
    return out


def _enum_name(value: Any, allowed: frozenset[str], label: str, code: str) -> str:
    if not isinstance(value, str):
        _fail(f"{label} must be one of {sorted(allowed)}, got {value!r}", code)
    name = value.strip().upper()
    if name not in allowed:
        _fail(f"{label} must be one of {sorted(allowed)}, got {value!r}", code)
    return name


def _validated_source_path(
    value: Any, label: str, suffixes: frozenset[str], code: str
) -> tuple[str, str]:
    if value is None or isinstance(value, bool):
        _fail(f"{label} must be a non-empty file path", code)
    try:
        raw = str(value)
        path = Path(value)
    except (TypeError, ValueError, OSError) as exc:
        _fail(f"{label} is not a valid path: {exc}", code)
    if not raw.strip() or "\x00" in raw:
        _fail(f"{label} must be a non-empty file path", code)
    suffix = path.suffix.lower()
    if suffix not in suffixes:
        if suffix == ".stl":
            _fail(
                f"{label} {raw!r}: STL is not accepted by this Geometry cleanup plan; "
                "Modeler.open_file in ansys-geometry-core 0.15.5 documents CAD readers "
                "(e.g. STEP/IGES/SDOCX), not STL. Use a CAD format or the Prime import plan.",
                code,
            )
        _fail(
            f"{label} {raw!r} has unsupported suffix {suffix!r}; allowed examples: "
            f"{sorted(suffixes)[:10]}",
            code,
        )
    return raw, suffix


def _validated_output_path(value: Any, label: str, code: str) -> str:
    if value is None or isinstance(value, bool):
        _fail(f"{label} must be a non-empty file path", code)
    try:
        raw = str(value)
        Path(value)
    except (TypeError, ValueError, OSError) as exc:
        _fail(f"{label} is not a valid path: {exc}", code)
    if not raw.strip() or "\x00" in raw:
        _fail(f"{label} must be a non-empty file path", code)
    return raw


# ---------------------------------------------------------------------------
# PyGeometry cleanup/export plan (pure data, no service)
# ---------------------------------------------------------------------------

def _validate_import_options(value: Mapping[str, Any] | None) -> dict[str, bool]:
    if value is None:
        return dict(_IMPORT_OPTION_DEFAULTS)
    mapping = _as_mapping(value, "import_options", "invalid_import_options")
    _check_keys(mapping, set(_IMPORT_OPTION_DEFAULTS), "import_options",
                "unknown_import_option")
    merged = dict(_IMPORT_OPTION_DEFAULTS)
    for key, item in mapping.items():
        if not _is_bool(item):
            _fail(f"import_options.{key} must be a bool, got {item!r}",
                  "invalid_import_options")
        merged[key] = item
    return merged


def _validate_step_value(rule: str, value: Any, label: str) -> Any:
    code = "invalid_step_parameter"
    if rule == "bool":
        if not _is_bool(value):
            _fail(f"{label} must be a bool, got {value!r}", code)
        return value
    if rule == "nonnegative":
        return _finite_number(value, label, code, nonnegative=True)
    if rule == "nonnegative_or_none":
        if value is None:
            return None
        return _finite_number(value, label, code, nonnegative=True)
    _fail(f"internal error: unknown validation rule {rule!r}", code)


def _validate_steps(
    steps: Sequence[str] | None, step_params: Mapping[str, Mapping[str, Any]] | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if steps is None:
        names = ["inspect_geometry"]
    elif isinstance(steps, (str, bytes)) or not isinstance(steps, Sequence):
        _fail("steps must be a sequence of step names", "invalid_geometry_steps")
    else:
        names = [str(item).strip() for item in steps if isinstance(item, str)]
        if len(names) != len(steps) or any(not item for item in names):
            _fail("steps must contain non-empty string names", "invalid_geometry_steps")
    if not names:
        _fail("steps must contain at least one step (default: inspect_geometry)",
              "empty_geometry_steps")
    for name in names:
        if name not in _GEOMETRY_STEP_SPECS:
            _fail(
                f"unsupported geometry cleanup step {name!r}; known={sorted(_GEOMETRY_STEP_SPECS)}",
                "unsupported_geometry_step",
            )
    if len(set(names)) != len(names):
        _fail("geometry cleanup steps must be unique", "duplicate_geometry_step")
    has_mutation = any(_GEOMETRY_STEP_SPECS[n]["mutates_geometry"] for n in names)
    if has_mutation and names[0] != "inspect_geometry":
        _fail(
            "inspect_geometry must be the first step before any mutating repair/share step",
            "inspect_geometry_required_first",
        )

    params_by_step: dict[str, dict[str, Any]] = {name: {} for name in names}
    if step_params is not None:
        mapping = _as_mapping(step_params, "step_params", "invalid_step_parameter")
        for step_name, raw in mapping.items():
            if step_name not in params_by_step:
                _fail(
                    f"step_params contains step {step_name!r} that is not selected in steps",
                    "invalid_step_parameter",
                )
            entry = _as_mapping(raw, f"step_params.{step_name}", "invalid_step_parameter")
            allowed = _GEOMETRY_STEP_SPECS[step_name]["optional_params"]
            _check_keys(entry, set(allowed), f"step_params.{step_name}",
                        "invalid_step_parameter")
            for key, val in entry.items():
                params_by_step[step_name][key] = _validate_step_value(
                    allowed[key], val, f"step_params.{step_name}.{key}"
                )

    planned: list[dict[str, Any]] = []
    api_steps: list[dict[str, Any]] = []
    for name in names:
        spec = _GEOMETRY_STEP_SPECS[name]
        params = params_by_step[name]
        planned.append({
            "step": name,
            "api": spec["api"],
            "receiver": spec["receiver"],
            "mutates_geometry": spec["mutates_geometry"],
            "parameters": params,
            "entity_refs": "live Design Body objects resolved by the future executor; not serialised",
            "requires_service": True,
            "requires_live_readback": True,
        })
        api_steps.append({
            "step": name,
            "api": spec["api"],
            "receiver": spec["receiver"],
            "arguments": params,
        })
    return planned, api_steps


def _validate_tessellation(value: Mapping[str, Any] | None) -> dict[str, Any]:
    api = "ansys.geometry.core.designer.design.Design.get_raw_tessellation"
    if value is None:
        return {
            "status": "not_requested",
            "api": api,
            "api_single_body": "ansys.geometry.core.designer.body.Body.get_raw_tessellation",
            "options_type": "ansys.geometry.core.misc.options.TessellationOptions",
        }
    mapping = _as_mapping(value, "tessellation", "invalid_tessellation")
    allowed = {
        "surface_deviation", "angle_deviation_deg", "max_aspect_ratio",
        "max_edge_length", "watertight",
    }
    _check_keys(mapping, allowed, "tessellation", "invalid_tessellation")
    if "surface_deviation" not in mapping or "angle_deviation_deg" not in mapping:
        _fail(
            "tessellation requires surface_deviation and angle_deviation_deg "
            "(in document length unit / degrees) so no unit is guessed",
            "invalid_tessellation",
        )
    surface_dev = _finite_number(mapping["surface_deviation"],
                                 "tessellation.surface_deviation",
                                 "invalid_tessellation", positive=True)
    angle_deg = _finite_number(mapping["angle_deviation_deg"],
                               "tessellation.angle_deviation_deg",
                               "invalid_tessellation", positive=True)
    max_aspect = _finite_number(mapping.get("max_aspect_ratio", 0.0),
                                "tessellation.max_aspect_ratio",
                                "invalid_tessellation", nonnegative=True)
    max_edge = _finite_number(mapping.get("max_edge_length", 0.0),
                              "tessellation.max_edge_length",
                              "invalid_tessellation", nonnegative=True)
    watertight = mapping.get("watertight", False)
    if not _is_bool(watertight):
        _fail("tessellation.watertight must be a bool", "invalid_tessellation")
    return {
        "status": "planned_not_executed",
        "api": api,
        "api_single_body": "ansys.geometry.core.designer.body.Body.get_raw_tessellation",
        "options_type": "ansys.geometry.core.misc.options.TessellationOptions",
        "options": {
            "surface_deviation": surface_dev,
            "surface_deviation_unit": "document_length_unit (API Real default unit)",
            "angle_deviation_rad": math.radians(angle_deg),
            "angle_deviation_deg": angle_deg,
            "max_aspect_ratio": max_aspect,
            "max_edge_length": max_edge,
            "max_edge_length_unit": "document_length_unit (API Real default unit)",
            "watertight": watertight,
        },
        "requires_service": True,
        "requires_live_readback": True,
        "note": (
            "TessellationOptions(surface_deviation, angle_deviation, max_aspect_ratio=0.0, "
            "max_edge_length=0.0, watertight=False): a real angle_deviation is in radians; "
            "a real length is in the document's default length unit."
        ),
    }


def _validate_named_selections(names: Sequence[str] | None) -> list[str]:
    code = "invalid_named_selections"
    if names is None:
        return []
    if isinstance(names, (str, bytes)) or not isinstance(names, Sequence):
        _fail("named_selections must be a sequence of names", code)
    cleaned: list[str] = []
    for idx, item in enumerate(names):
        name = _nonempty_str(item, f"named_selections[{idx}]", code)
        if name in cleaned:
            _fail(f"named_selections contains duplicate name {name!r}",
                  "duplicate_named_selection")
        cleaned.append(name)
    return cleaned


def _validate_geometry_export(
    export_path: Any, export_format: Any
) -> dict[str, Any]:
    api = "ansys.geometry.core.designer.design.Design.download"
    fmt = _enum_name(export_format, _GEOMETRY_EXPORT_FORMATS, "export_format",
                     "unsupported_export_format")
    if export_path is None:
        return {
            "status": "not_requested",
            "api": api,
            "format": fmt,
            "supported_formats": sorted(_GEOMETRY_EXPORT_FORMATS),
        }
    location = _validated_output_path(export_path, "export_path",
                                      "invalid_export_path")
    return {
        "status": "planned_not_executed",
        "api": api,
        "parameters": {
            "file_location": location,
            "format": fmt,
            "write_body_facets": False,
            "fmd_options": None,
            "pmdb_options": None,
        },
        "requires_service": True,
        "requires_live_readback": True,
        "note": (
            "Design.download(file_location, format=DesignFileFormat.<FMT>, "
            "write_body_facets=False, fmd_options=None, pmdb_options=None). "
            "FMD/PMDB options require backend 27.1+ for options; not checked here."
        ),
    }


def build_geometry_cleanup_request(
    input_path: str | Path,
    *,
    import_options: Mapping[str, Any] | None = None,
    steps: Sequence[str] | None = None,
    step_params: Mapping[str, Mapping[str, Any]] | None = None,
    tessellation: Mapping[str, Any] | None = None,
    export_path: str | Path | None = None,
    export_format: str = "SCDOCX",
    named_selections: Sequence[str] | None = None,
    service_launcher: str = "launch_modeler_with_geometry_service",
) -> dict[str, Any]:
    """Build a pure-data PyGeometry cleanup/tessellation/export request.

    No file is read, no Ansys module is imported and no service is started.
    Paths are validated syntactically only.  The request describes the real
    0.15.5 client API surface but is explicitly non-executable.
    """
    path, suffix = _validated_source_path(
        input_path, "input_path", _GEOMETRY_IMPORT_SUFFIXES,
        "unsupported_geometry_format",
    )
    options = _validate_import_options(import_options)
    planned_steps, api_steps = _validate_steps(steps, step_params)
    tess = _validate_tessellation(tessellation)
    selection_names = _validate_named_selections(named_selections)
    export = _validate_geometry_export(export_path, export_format)
    launcher = _nonempty_str(service_launcher, "service_launcher",
                             "unsupported_geometry_launcher")
    if launcher not in _GEOMETRY_LAUNCHERS:
        _fail(
            f"unsupported geometry service launcher {launcher!r}; "
            f"choose one of {sorted(_GEOMETRY_LAUNCHERS)}",
            "unsupported_geometry_launcher",
        )
    selection_plans = [
        {
            "name": name,
            "api": "ansys.geometry.core.designer.design.Design.create_named_selection",
            "members": None,
            "requires_live_selection_objects": True,
            "note": "bodies/faces/edges must be resolved from a live Design; never guessed from names here",
        }
        for name in selection_names
    ]
    warnings = [
        "Plan only: no CAD file was opened, no geometry was modified, and no service/license was used.",
        "Modeler.open_file in 0.15.5 has no explicit length-unit parameter; confirm document units live before tessellation/export.",
        "Format whitelist follows the 0.15.5 open_file docstring CAD readers; STL is not accepted for this Geometry path.",
        "Named-selection membership and repair success require live entity readback.",
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "plan_kind": "geometry_cleanup_request",
        "status": "plan_only_not_executed",
        "executable": False,
        "service_started": False,
        "license_checked": False,
        "requires_explicit_approval": True,
        "backend": {
            "distribution": GEOMETRY_DISTRIBUTION,
            "module": GEOMETRY_MODULE,
            "api_verified_against": API_VERIFIED_AGAINST[GEOMETRY_DISTRIBUTION],
        },
        "source": {"path": path, "suffix": suffix},
        "modeler": {
            "factory": "ansys.geometry.core.Modeler",
            "launch": {
                "status": "not_launched",
                "service": launcher,
                "service_required": True,
                "license_required_for_live_calls": True,
                "license_checked": False,
                "approval_required": True,
            },
        },
        "import": {
            "api": "ansys.geometry.core.modeler.Modeler.open_file",
            "parameters": {
                "file_path": path,
                "upload_to_server": False,
                "import_options": options,
                "import_options_definitions": {"import_named_selections_keys": None},
            },
            "import_options": options,
            "requires_service": True,
            "requires_live_readback": True,
        },
        "steps": planned_steps,
        "step_calls": api_steps,
        "tessellation": tess,
        "named_selection_plan": {
            "create_api": "ansys.geometry.core.designer.design.Design.create_named_selection",
            "get_api": "ansys.geometry.core.designer.design.Design.get_named_selections",
            "import_names": options["import_named_selections"],
            "selections": selection_plans,
        },
        "export": export,
        "api_bindings": copy.deepcopy(_API_BINDINGS["geometry"]),
        "warnings": warnings,
        "notes": [
            "Steps are ordered; any mutating repair/share step must follow inspect_geometry.",
            "Use a separate, later approved executor for launch/connect and live readback.",
        ],
    }


# ---------------------------------------------------------------------------
# PyPrimeMesh plan (pure data, no service)
# ---------------------------------------------------------------------------

def _validate_scope(value: Any, label: str, code: str) -> dict[str, Any]:
    mapping = _as_mapping(value, label, code)
    _check_keys(mapping, set(_SCOPE_KEYS), label, code)
    if "entity_type" not in mapping or "evaluation_type" not in mapping:
        _fail(f"{label} requires entity_type and evaluation_type", code)
    entity_type = _enum_name(mapping["entity_type"], _SCOPE_ENTITY_TYPES,
                             f"{label}.entity_type", code)
    evaluation_type = _enum_name(mapping["evaluation_type"], _SCOPE_EVAL_TYPES,
                                 f"{label}.evaluation_type", code)
    out: dict[str, Any] = {
        "entity_type": entity_type,
        "evaluation_type": evaluation_type,
        "part_expression": None,
        "label_expression": None,
        "zone_expression": None,
    }
    for key in ("part_expression", "label_expression", "zone_expression"):
        if key in mapping and mapping[key] is not None:
            out[key] = _nonempty_str(mapping[key], f"{label}.{key}", code)
    if evaluation_type == "LABELS":
        if not out["label_expression"]:
            _fail(f"{label} with evaluation_type=LABELS requires label_expression", code)
    else:
        if not (out["zone_expression"] or out["part_expression"]):
            _fail(
                f"{label} with evaluation_type=ZONES requires zone_expression or part_expression",
                code,
            )
    return out


def _validate_prime_import(
    input_path: str | Path,
    length_unit: Any,
    part_creation_type: Any,
    cad_reader_route: Any,
) -> tuple[dict[str, Any], str, str]:
    path, suffix = _validated_source_path(
        input_path, "input_path", _PRIME_IMPORT_SUFFIXES,
        "unsupported_prime_import_format",
    )
    unit = _enum_name(length_unit, _PRIME_LENGTH_UNITS, "length_unit",
                      "unsupported_length_unit")
    part_type = _enum_name(part_creation_type, _PRIME_PART_CREATION_TYPES,
                           "part_creation_type", "unsupported_part_creation_type")
    route = _enum_name(cad_reader_route, _PRIME_CAD_ROUTES, "cad_reader_route",
                       "unsupported_cad_reader_route")
    return {
        "api": "ansys.meshing.prime.FileIO.import_cad",
        "params_type": "ansys.meshing.prime.ImportCadParams",
        "parameters": {
            "file_name": path,
            "length_unit": unit,
            "part_creation_type": part_type,
            "cad_reader_route": route,
        },
        "requires_service": True,
        "requires_live_readback": True,
        "note": (
            "FileIO(model).import_cad(file_name, ImportCadParams(model=model, ...)); "
            "ImportCadParams needs a live Model for defaults in 0.10.4."
        ),
    }, path, suffix


def _validate_prime_global_sizing(value: Mapping[str, Any] | None) -> dict[str, Any]:
    api = "ansys.meshing.prime.Model.set_global_sizing_params"
    if value is None:
        return {"status": "not_requested", "api": api,
                "params_type": "ansys.meshing.prime.GlobalSizingParams"}
    mapping = _as_mapping(value, "global_sizing", "invalid_global_sizing")
    allowed = {"min", "max", "growth_rate"}
    _check_keys(mapping, allowed, "global_sizing", "invalid_global_sizing")
    missing = sorted(allowed - set(mapping))
    if missing:
        _fail(f"global_sizing requires all of {sorted(allowed)}; missing={missing}",
              "invalid_global_sizing")
    lo = _finite_number(mapping["min"], "global_sizing.min", "invalid_global_sizing",
                        positive=True)
    hi = _finite_number(mapping["max"], "global_sizing.max", "invalid_global_sizing",
                        positive=True)
    growth = _finite_number(mapping["growth_rate"], "global_sizing.growth_rate",
                            "invalid_global_sizing", positive=True)
    if lo > hi:
        _fail(f"global_sizing.min ({lo}) must be <= max ({hi})", "invalid_global_sizing")
    if growth <= 1.0:
        _fail(f"global_sizing.growth_rate must be > 1.0, got {growth}",
              "invalid_global_sizing")
    return {
        "status": "planned_not_executed",
        "api": api,
        "params_type": "ansys.meshing.prime.GlobalSizingParams",
        "parameters": {"min": lo, "max": hi, "growth_rate": growth},
    }


def _validate_size_controls(
    controls: Sequence[Mapping[str, Any]] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if controls is None:
        return [], []
    if isinstance(controls, (str, bytes)) or not isinstance(controls, Sequence):
        _fail("size_controls must be a sequence of mappings", "invalid_size_controls")
    planned: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, raw in enumerate(controls):
        label = f"size_controls[{idx}]"
        code = "invalid_size_control"
        mapping = _as_mapping(raw, label, code)
        _check_keys(mapping, {"name", "type", "params", "scope"}, label, code)
        name = _nonempty_str(mapping.get("name"), f"{label}.name", code)
        if name in seen:
            _fail(f"size_controls contains duplicate name {name!r}",
                  "duplicate_size_control_name")
        seen.add(name)
        if "type" not in mapping:
            _fail(f"{label} requires type", code)
        kind = _enum_name(mapping["type"], frozenset(_SIZE_CONTROL_PARAMS),
                          f"{label}.type", "unsupported_size_control_type")
        if "params" not in mapping:
            _fail(f"{label} requires params for type {kind}", code)
        params_in = _as_mapping(mapping["params"], f"{label}.params", code)
        expected = _SIZE_CONTROL_PARAMS[kind]
        _check_keys(params_in, set(expected), f"{label}.params", code)
        missing = sorted(set(expected) - set(params_in))
        if missing:
            _fail(f"{label}.params for {kind} missing required keys {missing}",
                  code)
        params: dict[str, Any] = {}
        for key, rule in expected.items():
            if rule == "positive":
                params[key] = _finite_number(params_in[key], f"{label}.params.{key}",
                                             code, positive=True)
            elif rule == "growth_rate":
                val = _finite_number(params_in[key], f"{label}.params.{key}",
                                     code, positive=True)
                if val <= 1.0:
                    _fail(f"{label}.params.{key} must be > 1.0, got {val}", code)
                params[key] = val
            elif rule == "bool":
                if not _is_bool(params_in[key]):
                    _fail(f"{label}.params.{key} must be a bool, got {params_in[key]!r}",
                          code)
                params[key] = params_in[key]
        if "min" in params and "max" in params and params["min"] > params["max"]:
            _fail(f"{label}.params.min ({params['min']}) must be <= max ({params['max']})",
                  code)
        scope = None
        if "scope" in mapping and mapping["scope"] is not None:
            scope = _validate_scope(mapping["scope"], f"{label}.scope", code)
        setter = {
            "CURVATURE": "set_curvature_sizing_params",
            "PROXIMITY": "set_proximity_sizing_params",
            "SOFT": "set_soft_sizing_params",
            "HARD": "set_hard_sizing_params",
            "BOI": "set_boi_sizing_params",
        }[kind]
        params_type = {
            "CURVATURE": "CurvatureSizingParams",
            "PROXIMITY": "ProximitySizingParams",
            "SOFT": "SoftSizingParams",
            "HARD": "HardSizingParams",
            "BOI": "BoiSizingParams",
        }[kind]
        entry = {
            "status": "planned_not_executed",
            "name": name,
            "type": kind,
            "params_type": f"ansys.meshing.prime.{params_type}",
            "params": params,
            "scope": scope,
            "api": f"ansys.meshing.prime.SizeControl.{setter}",
            "creation_api": "ansys.meshing.prime.ControlData.create_size_control",
        }
        planned.append(entry)
        steps.append({
            "step": f"create_size_control:{name}",
            "api": "ansys.meshing.prime.ControlData.create_size_control",
            "params_type": "ansys.meshing.prime.SizingType",
            "parameters": {"sizing_type": kind, "name": name},
            "follow_up_api": [entry["api"]] + (["ansys.meshing.prime.SizeControl.set_scope"] if scope else []),
            "parameters_to_apply": {"params": params, "scope": scope},
        })
    return planned, steps


def _validate_prime_boi(value: Mapping[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if value is None:
        return {
            "status": "not_requested",
            "api": "ansys.meshing.prime.SurfaceUtilities.create_boi",
            "note": "Prime BOI is created from selected face zonelets via CreateBOIParams (OFFSETBOX/OFFSETSURFACE), not from arbitrary min/max boxes.",
        }, []
    code = "invalid_boi"
    mapping = _as_mapping(value, "boi", code)
    _check_keys(mapping, {"name", "face_zonelets", "params"}, "boi", code)
    if "face_zonelets" not in mapping:
        _fail("boi requires face_zonelets (non-empty sequence of ids)", code)
    face_zonelets = _int_list(mapping["face_zonelets"], "boi.face_zonelets", code)
    if not face_zonelets:
        _fail("boi.face_zonelets must not be empty", code)
    name = None
    if "name" in mapping and mapping["name"] is not None:
        name = _nonempty_str(mapping["name"], "boi.name", code)
    if "params" not in mapping:
        _fail("boi requires params for CreateBOIParams", code)
    raw_params = _as_mapping(mapping["params"], "boi.params", code)
    _check_keys(raw_params, _PRIME_BOI_PARAM_KEYS, "boi.params", code)
    if "boi_type" not in raw_params:
        _fail("boi.params requires boi_type (OFFSETBOX or OFFSETSURFACE)", code)
    params: dict[str, Any] = {
        "boi_type": _enum_name(raw_params["boi_type"], _PRIME_BOI_TYPES,
                               "boi.params.boi_type", code),
    }
    if "flow_dir" in raw_params:
        params["flow_dir"] = _enum_name(raw_params["flow_dir"], _PRIME_FLOW_DIRECTIONS,
                                        "boi.params.flow_dir", code)
    if "perform_initial_wrap" in raw_params:
        val = raw_params["perform_initial_wrap"]
        if not _is_bool(val):
            _fail("boi.params.perform_initial_wrap must be a bool", code)
        params["perform_initial_wrap"] = val
    for key in ("wrap_size", "side_scale", "wake_scale"):
        if key in raw_params:
            params[key] = _finite_number(raw_params[key], f"boi.params.{key}", code,
                                         positive=True)
    if "wake_levels" in raw_params:
        params["wake_levels"] = _positive_int(raw_params["wake_levels"],
                                              "boi.params.wake_levels", code,
                                              minimum=0)
    for key in ("suggested_part_name", "suggested_label_prefix"):
        if key in raw_params:
            params[key] = _nonempty_str(raw_params[key], f"boi.params.{key}", code)
    if "number_of_threads" in raw_params:
        params["number_of_threads"] = _positive_int(raw_params["number_of_threads"],
                                                    "boi.params.number_of_threads", code)
    if name is not None:
        params.setdefault("suggested_part_name", name)
        params.setdefault("suggested_label_prefix", name)
    entry = {
        "status": "planned_not_executed",
        "name": name,
        "api": "ansys.meshing.prime.SurfaceUtilities.create_boi",
        "receiver": "SurfaceUtilities(model)",
        "params_type": "ansys.meshing.prime.CreateBOIParams",
        "face_zonelets": face_zonelets,
        "params": params,
        "result_ref": "CreateBOIResults.part_id",
        "requires_result_readback": True,
        "note": (
            "CreateBOIParams creates an OFFSETBOX/OFFSETSURFACE BOI relative to "
            "input face zonelets; it is not a rectangular min/max box primitive. "
            "The returned part id/label scope must be read back before BOI sizing."
        ),
    }
    steps = [{
        "step": "create_boi",
        "api": "ansys.meshing.prime.SurfaceUtilities.create_boi",
        "receiver": "SurfaceUtilities(model)",
        "parameters": {
            "face_zonelet_ids": face_zonelets,
            "params_type": "ansys.meshing.prime.CreateBOIParams",
            "params": params,
        },
        "result_ref": "CreateBOIResults.part_id",
    }]
    return entry, steps


def _validate_prime_prism(value: Mapping[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if value is None:
        return {
            "status": "not_requested",
            "api": "ansys.meshing.prime.ControlData.create_prism_control",
            "growth_api": "ansys.meshing.prime.PrismControl.set_growth_params",
            "params_type": "ansys.meshing.prime.PrismControlGrowthParams",
        }, []
    code = "invalid_prism"
    mapping = _as_mapping(value, "prism", code)
    _check_keys(mapping, {"name", "surface_scope", "volume_scope", "growth"}, "prism", code)
    if "surface_scope" not in mapping or "growth" not in mapping:
        _fail("prism requires surface_scope and growth", code)
    surface_scope = _validate_scope(mapping["surface_scope"], "prism.surface_scope", code)
    volume_scope = None
    if mapping.get("volume_scope") is not None:
        volume_scope = _validate_scope(mapping["volume_scope"], "prism.volume_scope", code)
    name = None
    if mapping.get("name") is not None:
        name = _nonempty_str(mapping["name"], "prism.name", code)
    growth_in = _as_mapping(mapping["growth"], "prism.growth", code)
    allowed_growth = {
        "offset_type", "n_layers", "growth_rate", "first_height",
        "first_aspect_ratio", "last_aspect_ratio", "min_aspect_ratio",
    }
    _check_keys(growth_in, allowed_growth, "prism.growth", code)
    offset_type = _enum_name(growth_in.get("offset_type", "UNIFORM"),
                             _PRIME_PRISM_OFFSET_TYPES, "prism.growth.offset_type", code)
    if "n_layers" not in growth_in:
        _fail("prism.growth requires n_layers", code)
    growth: dict[str, Any] = {
        "offset_type": offset_type,
        "n_layers": _positive_int(growth_in["n_layers"], "prism.growth.n_layers", code),
    }
    if offset_type in ("UNIFORM", "ASPECTRATIO"):
        if "growth_rate" not in growth_in:
            _fail(f"prism.growth with offset_type={offset_type} requires growth_rate", code)
        rate = _finite_number(growth_in["growth_rate"], "prism.growth.growth_rate",
                              code, positive=True)
        if rate <= 1.0:
            _fail(f"prism.growth.growth_rate must be > 1.0, got {rate}", code)
        growth["growth_rate"] = rate
    elif "growth_rate" in growth_in and growth_in["growth_rate"] is not None:
        growth["growth_rate"] = _finite_number(growth_in["growth_rate"],
                                               "prism.growth.growth_rate", code,
                                               positive=True)
    if offset_type == "UNIFORM":
        if "first_height" not in growth_in:
            _fail("prism.growth with offset_type=UNIFORM requires first_height "
                  "(in declared model length unit)", code)
        growth["first_height"] = _finite_number(growth_in["first_height"],
                                                "prism.growth.first_height", code,
                                                positive=True)
    elif offset_type == "ASPECTRATIO":
        if "first_aspect_ratio" not in growth_in:
            _fail("prism.growth with offset_type=ASPECTRATIO requires first_aspect_ratio", code)
        growth["first_aspect_ratio"] = _finite_number(
            growth_in["first_aspect_ratio"], "prism.growth.first_aspect_ratio", code,
            positive=True)
    elif offset_type == "LASTRATIO":
        if "last_aspect_ratio" not in growth_in or "first_height" not in growth_in:
            _fail("prism.growth with offset_type=LASTRATIO requires last_aspect_ratio and first_height", code)
        growth["last_aspect_ratio"] = _finite_number(
            growth_in["last_aspect_ratio"], "prism.growth.last_aspect_ratio", code,
            positive=True)
        growth["first_height"] = _finite_number(growth_in["first_height"],
                                                "prism.growth.first_height", code,
                                                positive=True)
    for key in ("first_aspect_ratio", "last_aspect_ratio", "min_aspect_ratio"):
        if key in growth_in and growth_in[key] is not None and key not in growth:
            growth[key] = _finite_number(growth_in[key], f"prism.growth.{key}", code,
                                         positive=True)
    entry = {
        "status": "planned_not_executed",
        "name": name,
        "api": "ansys.meshing.prime.ControlData.create_prism_control",
        "growth_api": "ansys.meshing.prime.PrismControl.set_growth_params",
        "params_type": "ansys.meshing.prime.PrismControlGrowthParams",
        "surface_scope": surface_scope,
        "volume_scope": volume_scope,
        "growth": growth,
        "result_ref": "PrismControl.id -> AutoMeshParams.prism_control_ids",
        "note": "Prism layer height is in the declared model length unit; not tied to Fluent's solver hard gate.",
    }
    steps = [
        {
            "step": "create_prism_control",
            "api": "ansys.meshing.prime.ControlData.create_prism_control",
            "receiver": "model.control_data",
            "parameters": {"name": name},
            "result_ref": "prism_control",
        },
        {
            "step": "set_prism_surface_scope",
            "api": "ansys.meshing.prime.PrismControl.set_surface_scope",
            "receiver": "prism_control",
            "params_type": "ansys.meshing.prime.ScopeDefinition",
            "parameters": surface_scope,
        },
        {
            "step": "set_prism_growth_params",
            "api": "ansys.meshing.prime.PrismControl.set_growth_params",
            "receiver": "prism_control",
            "params_type": "ansys.meshing.prime.PrismControlGrowthParams",
            "parameters": growth,
        },
    ]
    if volume_scope is not None:
        steps.insert(2, {
            "step": "set_prism_volume_scope",
            "api": "ansys.meshing.prime.PrismControl.set_volume_scope",
            "receiver": "prism_control",
            "params_type": "ansys.meshing.prime.ScopeDefinition",
            "parameters": volume_scope,
        })
    return entry, steps


def _validate_prime_volume(
    value: Mapping[str, Any] | None, *, prism_present: bool
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if value is None:
        return {
            "status": "not_requested",
            "api": "ansys.meshing.prime.AutoMesh.mesh",
            "params_type": "ansys.meshing.prime.AutoMeshParams",
        }, []
    code = "invalid_volume_mesh"
    mapping = _as_mapping(value, "volume", code)
    _check_keys(mapping, {"fill_type", "size_field_type", "max_size"}, "volume", code)
    if "fill_type" not in mapping:
        _fail("volume requires fill_type (TET, POLY, HEXCORETET, HEXCOREPOLY)", code)
    fill_type = _enum_name(mapping["fill_type"], _PRIME_VOLUME_FILL_TYPES,
                           "volume.fill_type", "unsupported_volume_fill_type")
    size_field_type = _enum_name(mapping.get("size_field_type", "GEOMETRIC"),
                                 _PRIME_SIZE_FIELD_TYPES, "volume.size_field_type",
                                 "unsupported_size_field_type")
    params: dict[str, Any] = {
        "volume_fill_type": fill_type,
        "size_field_type": size_field_type,
    }
    if "max_size" in mapping and mapping["max_size"] is not None:
        params["max_size"] = _finite_number(mapping["max_size"], "volume.max_size",
                                            code, positive=True)
    if prism_present:
        params["prism_control_ids"] = "<ref: prism_control ids from create_prism_control>"
    entry = {
        "status": "planned_not_executed",
        "api": "ansys.meshing.prime.AutoMesh.mesh",
        "receiver": "AutoMesh(model)",
        "params_type": "ansys.meshing.prime.AutoMeshParams",
        "parameters": params,
        "requires_service": True,
        "requires_live_readback": True,
        "note": (
            "AutoMesh(model).mesh(part_id, AutoMeshParams(model=model, ...)); "
            "part_id and prism control ids must come from live import/control readback."
        ),
    }
    steps = [{
        "step": "generate_volume_mesh",
        "api": "ansys.meshing.prime.AutoMesh.mesh",
        "receiver": "AutoMesh(model)",
        "parameters": {
            "part_id": "<runtime: imported part id>",
            "params_type": "ansys.meshing.prime.AutoMeshParams",
            "params": params,
        },
        "result_ref": "AutoMeshResults",
    }]
    return entry, steps


def _validate_prime_quality(value: Mapping[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    gate = {
        "project_hard_gate": {
            "min_orthogonal_quality_ge": 0.05,
            "max_cell_equivolume_skewness_le": 0.90,
            "evaluated": False,
            "note": "Hard gate belongs to independent Fluent solver-mode readback, not this Prime plan.",
        }
    }
    if value is None:
        return {
            "status": "not_requested",
            "api": "ansys.meshing.prime.VolumeSearch.get_volume_quality_summary",
            "check_api": "ansys.meshing.prime.VolumeMeshTool.check_mesh",
            **gate,
        }, []
    code = "invalid_quality"
    mapping = _as_mapping(value, "quality", code)
    _check_keys(mapping, {"cell_quality_measures", "quality_limit", "scope"}, "quality", code)
    if "cell_quality_measures" not in mapping:
        _fail("quality requires cell_quality_measures", code)
    raw_measures = mapping["cell_quality_measures"]
    if isinstance(raw_measures, (str, bytes)) or not isinstance(raw_measures, Sequence) or not raw_measures:
        _fail("quality.cell_quality_measures must be a non-empty sequence", code)
    measures = [
        _enum_name(item, _PRIME_CELL_QUALITY_MEASURES,
                   f"quality.cell_quality_measures[{idx}]", code)
        for idx, item in enumerate(raw_measures)
    ]
    if len(set(measures)) != len(measures):
        _fail("quality.cell_quality_measures must not contain duplicates", code)
    limits = None
    if "quality_limit" in mapping and mapping["quality_limit"] is not None:
        raw_limits = mapping["quality_limit"]
        if isinstance(raw_limits, (str, bytes)) or not isinstance(raw_limits, Sequence):
            _fail("quality.quality_limit must be a sequence of numbers", code)
        if len(raw_limits) != len(measures):
            _fail("quality.quality_limit length must equal cell_quality_measures length", code)
        limits = [
            _finite_number(item, f"quality.quality_limit[{idx}]", code, nonnegative=True)
            for idx, item in enumerate(raw_limits)
        ]
    scope = None
    if "scope" in mapping and mapping["scope"] is not None:
        scope = _validate_scope(mapping["scope"], "quality.scope", code)
    entry = {
        "status": "planned_not_executed",
        "api": "ansys.meshing.prime.VolumeSearch.get_volume_quality_summary",
        "params_type": "ansys.meshing.prime.VolumeQualitySummaryParams",
        "cell_quality_measures": measures,
        "quality_limit": limits,
        "scope": scope,
        "check_api": "ansys.meshing.prime.VolumeMeshTool.check_mesh",
        "check_params_type": "ansys.meshing.prime.CheckMeshParams",
        **gate,
    }
    steps = [
        {
            "step": "check_mesh",
            "api": "ansys.meshing.prime.VolumeMeshTool.check_mesh",
            "receiver": "VolumeMeshTool(model)",
            "parameters": {
                "part_id": "<runtime: imported part id>",
                "params_type": "ansys.meshing.prime.CheckMeshParams",
                "params": {},
            },
        },
        {
            "step": "volume_quality_summary",
            "api": "ansys.meshing.prime.VolumeSearch.get_volume_quality_summary",
            "receiver": "VolumeSearch(model=model)",
            "parameters": {
                "params_type": "ansys.meshing.prime.VolumeQualitySummaryParams",
                "cell_quality_measures": measures,
                "quality_limit": limits,
                "scope": scope,
            },
        },
    ]
    return entry, steps


def _validate_prime_export(
    export_path: Any, export_format: Any, part_ids: Any = None
) -> dict[str, Any]:
    code = "unsupported_prime_export_format"
    if not isinstance(export_format, str):
        _fail("export_format must be a string", code)
    fmt = export_format.strip().upper()
    if fmt not in ("FLUENT_MESH", "FLUENT_CASE", "STL"):
        _fail(f"export_format must be one of ['FLUENT_CASE', 'FLUENT_MESH', 'STL'], got {export_format!r}", code)
    if export_path is None:
        return {"status": "not_requested", "format": fmt}
    location = _validated_output_path(export_path, "export_path", "invalid_export_path")
    if fmt == "FLUENT_MESH":
        return {
            "status": "planned_not_executed",
            "api": "ansys.meshing.prime.FileIO.export_fluent_meshing_mesh",
            "params_type": "ansys.meshing.prime.ExportFluentMeshingMeshParams",
            "parameters": {"file_name": location, "cff_format": False},
            "requires_service": True,
            "requires_live_readback": True,
        }
    if fmt == "FLUENT_CASE":
        return {
            "status": "planned_not_executed",
            "api": "ansys.meshing.prime.FileIO.export_fluent_case",
            "params_type": "ansys.meshing.prime.ExportFluentCaseParams",
            "parameters": {"file_name": location, "cff_format": False},
            "requires_service": True,
            "requires_live_readback": True,
        }
    ids = None if part_ids is None else _int_list(part_ids, "export_part_ids",
                                                  "invalid_export_part_ids")
    return {
        "status": "planned_not_executed",
        "api": "ansys.meshing.prime.FileIO.export_stl",
        "params_type": "ansys.meshing.prime.ExportSTLParams",
        "parameters": {"file_name": location, "part_ids": ids},
        "requires_service": True,
        "requires_live_readback": True,
    }


def _validate_unmapped_boxes(
    boxes: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    if boxes is None:
        return []
    if isinstance(boxes, (str, bytes)) or not isinstance(boxes, Sequence):
        _fail("boxes must be a sequence of mappings", "invalid_a0_boxes")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, raw in enumerate(boxes):
        label = f"boxes[{idx}]"
        code = "invalid_a0_boxes"
        mapping = _as_mapping(raw, label, code)
        _check_keys(mapping, {"name", "role", "bounds", "target_cell_size"}, label, code)
        name = _nonempty_str(mapping.get("name"), f"{label}.name", code)
        if name in seen:
            _fail(f"boxes contains duplicate name {name!r}", "duplicate_box_name")
        seen.add(name)
        if "bounds" not in mapping or "target_cell_size" not in mapping:
            _fail(f"{label} requires bounds and target_cell_size", code)
        bounds_in = _as_mapping(mapping["bounds"], f"{label}.bounds", code)
        _check_keys(bounds_in, {"x", "y", "z"}, f"{label}.bounds", code)
        if set(bounds_in) != {"x", "y", "z"}:
            _fail(f"{label}.bounds requires x, y, z pairs", code)
        bounds: dict[str, list[float]] = {}
        for axis in ("x", "y", "z"):
            pair = bounds_in[axis]
            if isinstance(pair, (str, bytes)) or not isinstance(pair, Sequence) or len(pair) != 2:
                _fail(f"{label}.bounds.{axis} must be [low, high]", code)
            lo = _finite_number(pair[0], f"{label}.bounds.{axis}[0]", code)
            hi = _finite_number(pair[1], f"{label}.bounds.{axis}[1]", code)
            if lo >= hi:
                _fail(f"{label}.bounds.{axis} must satisfy low < high, got {pair!r}", code)
            bounds[axis] = [lo, hi]
        target = _finite_number(mapping["target_cell_size"],
                                f"{label}.target_cell_size", code, positive=True)
        role = None
        if mapping.get("role") is not None:
            role = _nonempty_str(mapping["role"], f"{label}.role", code)
        out.append({
            "name": name,
            "role": role,
            "bounds": bounds,
            "target_cell_size": target,
            "target_size_unit": "declared_length_unit",
            "mapping_status": "unmapped_no_rectangular_box_boi_api",
            "mapping_note": (
                "ansys-meshing-prime 0.10.4 exposes SurfaceUtilities.create_boi("
                "face_zonelet_ids, CreateBOIParams(OFFSETBOX/OFFSETSURFACE)) and "
                "SizeControl.set_boi_sizing_params, but no direct rectangular "
                "min/max box BOI constructor was found in the inspected API. "
                "Do not silently map these A0 boxes to CreateBOIParams."
            ),
        })
    return out


def build_prime_mesh_plan(
    input_path: str | Path,
    *,
    length_unit: str = "MM",
    part_creation_type: str = "BODY",
    cad_reader_route: str = "PROGRAMCONTROLLED",
    global_sizing: Mapping[str, Any] | None = None,
    size_controls: Sequence[Mapping[str, Any]] | None = None,
    boi: Mapping[str, Any] | None = None,
    boxes: Sequence[Mapping[str, Any]] | None = None,
    prism: Mapping[str, Any] | None = None,
    volume: Mapping[str, Any] | None = None,
    quality: Mapping[str, Any] | None = None,
    export_path: str | Path | None = None,
    export_format: str = "FLUENT_MESH",
    export_part_ids: Sequence[int] | None = None,
) -> dict[str, Any]:
    """Build a pure-data PyPrimeMesh mesh plan without launching Prime Server.

    All dimensional inputs (sizing, box bounds, prism first_height, etc.) are
    passed through unchanged in the declared ``length_unit`` (default ``MM``)
    because Prime sizing parameters are plain floats in the model length unit.
    No unit conversion is performed here.

    ``boxes`` are A0-style rectangular boxes.  The inspected 0.10.4 API has no
    direct rectangular min/max box BOI constructor, so boxes are preserved as
    ``unmapped_a0_boxes`` with an explicit warning/status rather than silently
    converted into ``CreateBOIParams``.  Face-zonelet based BOI planning is
    available separately via ``boi``.
    """
    import_plan, path, suffix = _validate_prime_import(
        input_path, length_unit, part_creation_type, cad_reader_route
    )
    unit = import_plan["parameters"]["length_unit"]
    global_plan = _validate_prime_global_sizing(global_sizing)
    controls_plan, control_steps = _validate_size_controls(size_controls)
    boi_plan, boi_steps = _validate_prime_boi(boi)
    prism_plan, prism_steps = _validate_prime_prism(prism)
    volume_plan, volume_steps = _validate_prime_volume(volume, prism_present=prism is not None)
    quality_plan, quality_steps = _validate_prime_quality(quality)
    export_plan = _validate_prime_export(export_path, export_format, export_part_ids)
    unmapped_boxes = _validate_unmapped_boxes(boxes)

    steps: list[dict[str, Any]] = [{
        "step": "launch_prime_requires_approval",
        "api": "ansys.meshing.prime.launch_prime",
        "status": "not_launched",
        "requires_service": True,
        "requires_license_verification": True,
        "approval_required": True,
    }, {
        "step": "import_cad",
        "api": import_plan["api"],
        "receiver": "FileIO(model=model)",
        "parameters": import_plan["parameters"],
        "params_type": import_plan["params_type"],
    }]
    if global_plan.get("status") == "planned_not_executed":
        steps.append({
            "step": "set_global_sizing_params",
            "api": global_plan["api"],
            "receiver": "model",
            "params_type": global_plan["params_type"],
            "parameters": global_plan["parameters"],
        })
    steps.extend(control_steps)
    steps.extend(boi_steps)
    steps.extend(prism_steps)
    steps.extend(volume_steps)
    steps.extend(quality_steps)
    if export_plan.get("status") == "planned_not_executed":
        steps.append({
            "step": "export_mesh",
            "api": export_plan["api"],
            "receiver": "FileIO(model=model)",
            "params_type": export_plan["params_type"],
            "parameters": export_plan["parameters"],
        })

    warnings: list[str] = [
        "Plan only: no Prime Server was launched, no mesh was generated and no license was checked.",
        "All dimensional inputs use the declared model length unit; no conversion is applied by this module.",
        "Prime quality summary is not proof of the route-A Fluent solver-mode hard gate.",
    ]
    if unmapped_boxes:
        warnings.append(
            f"{len(unmapped_boxes)} A0 box(es) are preserved but unmapped: the inspected "
            "ansys-meshing-prime 0.10.4 API has no direct rectangular min/max box BOI "
            "constructor (SurfaceUtilities.create_boi operates on face zonelets with "
            "CreateBOIParams). A live/custom mapping must be validated before use."
        )
    status = "plan_only_with_unmapped_boi_boxes" if unmapped_boxes else "plan_only_not_executed"
    return {
        "schema_version": SCHEMA_VERSION,
        "plan_kind": "prime_mesh_plan",
        "status": status,
        "executable": False,
        "automatic_execution_ready": False,
        "service_started": False,
        "license_checked": False,
        "requires_explicit_approval": True,
        "backend": {
            "distribution": PRIME_DISTRIBUTION,
            "module": PRIME_MODULE,
            "api_verified_against": API_VERIFIED_AGAINST[PRIME_DISTRIBUTION],
        },
        "source": {"path": path, "suffix": suffix},
        "units": {
            "length_unit": unit,
            "inputs_are_in_length_unit": True,
            "unit_conversion_applied": False,
            "note": (
                "Prime sizing/scope numeric lengths are floats in the model length unit; "
                "convert geometry_semantics/advice metres explicitly before calling this plan."
            ),
        },
        "launch": {
            "status": "not_launched",
            "factory": "ansys.meshing.prime.launch_prime",
            "requires_service": True,
            "requires_license_verification": True,
            "license_checked": False,
            "approval_required": True,
        },
        "import": import_plan,
        "global_sizing": global_plan,
        "size_controls": controls_plan,
        "boi": boi_plan,
        "prism": prism_plan,
        "volume": volume_plan,
        "quality": quality_plan,
        "export": export_plan,
        "unmapped_a0_boxes": unmapped_boxes,
        "steps": steps,
        "api_bindings": copy.deepcopy(_API_BINDINGS["prime"]),
        "warnings": warnings,
        "notes": [
            "PyPrimeMesh uses a live Model for most parameter defaults; keep this as plain data until an approved live executor exists.",
            "Face-zonelet based BOI plans use CreateBOIParams(OFFSETBOX/OFFSETSURFACE); rectangular A0 boxes are explicitly unmapped.",
        ],
    }
