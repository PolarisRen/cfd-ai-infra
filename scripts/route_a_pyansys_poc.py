"""Offline dry-run proof-of-concept for the route-A PyAnsys adapter skeleton.

This script only prints a JSON plan.  It never launches or connects to an
Ansys service, never imports the Ansys client packages unless ``--probe-api``
is explicitly passed, and never writes mesh/geometry files.

Examples::

    .venv\\Scripts\\python.exe scripts\\route_a_pyansys_poc.py --dry-run --pretty
    .venv\\Scripts\\python.exe scripts\\route_a_pyansys_poc.py --dry-run --probe-api
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cfdautopipe.route_a_pyansys import (  # noqa: E402
    PyAnsysPlanError,
    build_geometry_cleanup_request,
    build_prime_mesh_plan,
    probe_pyansys_backends,
)

POC_SCHEMA_VERSION = "route_a_pyansys_poc/0.1"


def build_demo_output(input_path: str, *, include_api: bool = False) -> dict:
    """Build the full dry-run payload without any service or file write."""
    probe = probe_pyansys_backends(include_api=include_api)
    geometry_request = build_geometry_cleanup_request(
        input_path,
        import_options={"import_names": True, "import_named_selections": True},
        steps=["inspect_geometry", "find_and_fix_stitch_faces"],
        step_params={"find_and_fix_stitch_faces": {"max_distance": None}},
        tessellation={
            "surface_deviation": 0.05,
            "angle_deviation_deg": 10.0,
            "watertight": True,
        },
        named_selections=["wall_main"],
    )
    prime_plan = build_prime_mesh_plan(
        input_path,
        length_unit="MM",
        global_sizing={"min": 4.0, "max": 20.0, "growth_rate": 1.2},
        size_controls=[
            {
                "name": "a0_curvature",
                "type": "CURVATURE",
                "params": {
                    "min": 4.0,
                    "max": 20.0,
                    "growth_rate": 1.2,
                    "normal_angle": 18.0,
                    "use_cad_curvature": False,
                },
                "scope": {
                    "entity_type": "FACEZONELETS",
                    "evaluation_type": "ZONES",
                    "zone_expression": "*",
                },
            },
            {
                "name": "a0_proximity",
                "type": "PROXIMITY",
                "params": {
                    "min": 4.0,
                    "max": 20.0,
                    "growth_rate": 1.2,
                    "elements_per_gap": 3.0,
                    "ignore_self_proximity": True,
                    "ignore_orientation": False,
                },
            },
        ],
        prism={
            "name": "a0_wall_bl_plan",
            "surface_scope": {
                "entity_type": "FACEZONELETS",
                "evaluation_type": "ZONES",
                "zone_expression": "*wall*",
            },
            "growth": {
                "offset_type": "UNIFORM",
                "n_layers": 6,
                "growth_rate": 1.15,
                "first_height": 0.003,
            },
        },
        volume={
            "fill_type": "TET",
            "size_field_type": "GEOMETRIC",
            "max_size": 20.0,
        },
        quality={
            "cell_quality_measures": ["SKEWNESS", "ORTHOSKEW"],
            "quality_limit": [0.90, 0.10],
            "scope": {
                "entity_type": "VOLUME",
                "evaluation_type": "ZONES",
                "zone_expression": "*",
            },
        },
    )
    return {
        "schema_version": POC_SCHEMA_VERSION,
        "dry_run": True,
        "executable": False,
        "service_launched": False,
        "license_checked": False,
        "input": input_path,
        "probe": probe,
        "geometry_cleanup_request": geometry_request,
        "prime_mesh_plan": prime_plan,
        "notes": [
            "Offline dry-run only; no service/Fluent/MPI/license/browser was started.",
            "Both plans are non-executable data; live execution needs explicit user approval and a separate executor.",
            "The geometry plan rejects STL for Modeler.open_file; this demo expects a CAD path such as model.stp.",
            "Prime prism/BOI/sizing values are illustrative placeholders, not a validated CFD recipe or quality guarantee.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Offline dry-run plan for the optional route-A PyAnsys adapter skeleton."
    )
    parser.add_argument("--dry-run", action="store_true", help="emit plans only; required (live execution is not implemented)")
    parser.add_argument("--input", default="model.stp", help="syntactic CAD path used in the plan (not read)")
    parser.add_argument("--probe-api", action="store_true", help="also import installed Ansys clients read-only to verify API symbols")
    parser.add_argument("--pretty", action="store_true", help="pretty-print JSON")
    args = parser.parse_args(argv)

    if not args.dry_run:
        error = {
            "success": False,
            "error": "dry_run_required",
            "message": (
                "Only --dry-run is supported. Live PyGeometry/PyPrimeMesh execution "
                "requires explicit user approval and is intentionally not implemented by this POC."
            ),
            "service_launched": False,
        }
        print(json.dumps(error, ensure_ascii=True), file=sys.stderr)
        return 2
    try:
        payload = build_demo_output(args.input, include_api=args.probe_api)
    except PyAnsysPlanError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=True), file=sys.stderr)
        return 2
    print(json.dumps(payload, ensure_ascii=True, indent=2 if args.pretty else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
