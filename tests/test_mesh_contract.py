"""Route B P0 offline mesh manifest and exact zone-role binding contract.

Pure offline tests; no Fluent, no report, no solver imports.
Run: python tests/test_mesh_contract.py
"""
import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import mesh_contract as MC  # noqa: E402


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_mesh(td, name="mesh.msh.h5", data=b"mesh-bytes") -> Path:
    p = Path(td) / name
    p.write_bytes(data)
    return p


def test_manifest_yaml_json_mapping_and_relative_paths():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        mesh = _write_mesh(td, "base.msh.h5", b"base-mesh-data")
        manifest = {
            "schema_version": "1.0",
            "mesh": {"file": "base.msh.h5", "format": "fluent_mesh", "units": "m"},
            "zones": [{"name": "wall", "type": "wall", "role_hints": ["force_wall"]}],
            "bindings": {"far_field": "farfield", "force_walls": ["wall"]},
            "model": {"delta_deg": 0.0},
        }
        yaml_path = td / "manifest.yaml"
        yaml_path.write_text(json.dumps(manifest), encoding="utf-8")

        loaded, src = MC.load_mesh_manifest(yaml_path)
        assert src == yaml_path and loaded["mesh"]["file"] == "base.msh.h5"
        assert MC.load_mesh_manifest(manifest) == (manifest, None)
        assert MC.load_mesh_manifest(str(yaml_path))[0]["mesh"]["units"] == "m"

        inv = MC.mesh_inventory_from_source(yaml_path)
        assert inv.mesh_file == str(mesh.resolve())
        assert inv.format == inv.mesh_format == "fluent_mesh"
        assert inv.size_bytes == inv.bytes == len(b"base-mesh-data")
        assert inv.sha256 == _sha(b"base-mesh-data")
        assert inv.sha256_source == "computed"
        assert inv.grid_id == f"{mesh.name}:{_sha(b'base-mesh-data')[:12]}"
        assert inv.units == "m" and inv.warnings == []
        assert inv.source == str(yaml_path)
        assert inv.zone_by_name("wall").role_hints == ["force_wall"]
        assert inv.zone_names() == ["wall"]

        json_path = td / "manifest.json"
        json_path.write_text(json.dumps(manifest), encoding="utf-8")
        inv_json = MC.MeshInventory.from_manifest_source(json_path)
        assert inv_json.mesh_file == inv.mesh_file
        assert inv_json.source == str(json_path)
        assert inv_json.sha256 == inv.sha256
        assert MC.MeshInventory.load(str(json_path)).sha256 == inv.sha256

        # Relative-to-manifest default, then explicit base_dir override.
        other = td / "other"
        other.mkdir()
        _write_mesh(other, "base.msh.h5", b"other-mesh-data")
        inv_other = MC.mesh_inventory_from_source(manifest, base_dir=other)
        assert inv_other.mesh_file == str((other / "base.msh.h5").resolve())
        assert inv_other.sha256 == _sha(b"other-mesh-data")
        assert inv_other.source == "mapping"
        direct = MC.MeshInventory.from_dict(manifest, base_dir=other)
        assert direct.mesh_file == inv_other.mesh_file

        d = inv.to_dict()
        assert d["schema_version"] == MC.MESH_MANIFEST_SCHEMA_VERSION
        assert d["format"] == "fluent_mesh" and "mesh_format" not in d
        assert d["zones"] == [{
            "name": "wall", "type": "wall", "role_hints": ["force_wall"],
            "aliases": [], "source": str(yaml_path)}]
        assert d["bindings"] == manifest["bindings"]
        assert d["grid_id"] == inv.grid_id


def test_manifest_missing_files_sha_warnings_and_declared():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        missing = td / "missing.msh.h5"
        inv = MC.MeshInventory.from_dict({"mesh": {"file": str(missing)}})
        assert inv.mesh_file == str(missing)
        assert inv.bytes is None and inv.sha256 is None and inv.sha256_source is None
        assert inv.grid_id is None
        assert any("does not exist" in w and "NOT_RUN" in w for w in inv.warnings)
        assert inv.format == "fluent_mesh"

        # Declared SHA is used only as unverified fallback when file is unreadable.
        declared = "AB" * 32
        inv_decl = MC.MeshInventory.from_dict({
            "mesh": {"file": str(missing), "sha256": declared}})
        assert inv_decl.sha256 == declared.lower()
        assert inv_decl.sha256_source == "declared"
        assert inv_decl.bytes is None
        assert inv_decl.grid_id == f"missing.msh.h5:{declared.lower()[:12]}"
        assert any("declared sha256 used without verification" in w
                   for w in inv_decl.warnings)
        assert any("does not exist" in w for w in inv_decl.warnings)

        # Readable file + wrong declared SHA: computed value wins, warning is kept.
        mesh = _write_mesh(td, "real.msh.h5", b"real-mesh")
        inv_mismatch = MC.MeshInventory.from_dict({
            "mesh": {"file": str(mesh), "sha256": "0" * 64}})
        assert inv_mismatch.sha256 == _sha(b"real-mesh")
        assert inv_mismatch.sha256_source == "computed"
        assert inv_mismatch.bytes == len(b"real-mesh")
        assert any("declared_sha256 differs" in w for w in inv_mismatch.warnings)
        assert inv_mismatch.grid_id == f"real.msh.h5:{_sha(b'real-mesh')[:12]}"

        # Matching declared SHA (case-insensitive) produces no mismatch warning.
        inv_match = MC.MeshInventory.from_dict({
            "mesh": {"file": str(mesh), "sha256": _sha(b"real-mesh").upper()}})
        assert inv_match.sha256 == _sha(b"real-mesh")
        assert inv_match.sha256_source == "computed"
        assert inv_match.warnings == []

        fp = MC.file_fingerprint(str(missing), declared)
        assert fp["exists"] is False and fp["sha256"] == declared.lower()
        assert fp["sha256_source"] == "declared" and fp["warnings"]
        fp_none = MC.file_fingerprint(str(missing), None)
        assert fp_none["sha256"] is None and fp_none["sha256_source"] is None

        inv_empty = MC.MeshInventory.from_dict({"zones": []})
        assert inv_empty.mesh_file is None and inv_empty.grid_id is None
        assert inv_empty.warnings == ["mesh.file is missing"]
        assert inv_empty.format == "unknown"


def test_manifest_invalid_sources_and_schema_errors():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        try:
            MC.load_mesh_manifest(td / "nope.yaml")
        except MC.MeshContractError as exc:
            assert "not found" in str(exc)
        else:
            raise AssertionError("missing manifest file must fail")

        for name, text in (
            ("bad.json", "{not json"),
            ("bad.yaml", "a: [unterminated"),
            ("list.json", "[1, 2]"),
            ("scalar.yaml", "just a scalar"),
        ):
            p = td / name
            p.write_text(text, encoding="utf-8")
            try:
                MC.load_mesh_manifest(p)
            except MC.MeshContractError:
                pass
            else:
                raise AssertionError(f"{name} must be rejected")
        try:
            MC.load_mesh_manifest(123)
        except MC.MeshContractError:
            pass
        else:
            raise AssertionError("unsupported source type must fail")

        bad_inputs = [
            ([], "mapping"),
            ({"schema_version": "2.0"}, "schema_version"),
            ({"mesh": 123}, "mesh must be"),
            ({"zones": "wall"}, "zones must be"),
            ({"zones": [{"type": "wall"}]}, "missing non-empty name"),
            ({"zones": [{"name": "a"}, {"name": "a"}]}, "duplicate zone"),
            ({"mesh": {"file": "x"}, "bindings": [1]}, "bindings"),
            ({"mesh": {"file": "x"}, "model": [1]}, "model"),
        ]
        for data, needle in bad_inputs:
            try:
                MC.MeshInventory.from_dict(data)
            except MC.MeshContractError as exc:
                assert needle in str(exc), (data, str(exc))
            else:
                raise AssertionError(f"invalid manifest accepted: {data}")

        # Non-mapping typed sections are rejected even when falsy/empty.
        for section in ("bindings", "model"):
            for bad_value in ([], "", "not-a-mapping", 0, False):
                data = {"mesh": {"file": "x"}, section: bad_value}
                try:
                    MC.MeshInventory.from_dict(data)
                except MC.MeshContractError:
                    pass
                else:
                    raise AssertionError(
                        f"{section}={bad_value!r} accepted as mapping")
            for good_value in (None, {}):
                inv_ok = MC.MeshInventory.from_dict(
                    {"mesh": {"file": "x"}, section: good_value})
                assert getattr(inv_ok, section) == {}

        for bad in (float("nan"), float("inf"), float("-inf")):
            try:
                MC.canonical_json({"x": bad})
            except MC.MeshContractError:
                pass
            else:
                raise AssertionError(f"non-finite {bad} must not serialize")


def test_zone_normalization_sorted_order_hints_and_aliases():
    inv = MC.MeshInventory.from_dict({
        "zones": {
            "wall2": {"type": "WALL"},
            "Far": {"type": "pressure_far_field",
                    "role_hints": ["far_field", "far_field_zone"],
                    "aliases": ["front", "front"]},
            "wall1": {"zone_type": "wall", "roles": ["force_walls"],
                      "alias": "rear"},
            "wall3": {"type": "wall", "role_hint": "forced_wall"},
        },
        "bindings": {"far_field": "Far", "force_walls": ["wall1", "wall2"]},
    })
    assert inv.zone_names() == ["Far", "wall1", "wall2", "wall3"]
    far = inv.zone_by_name("Far")
    assert far.zone_type == "pressure-far-field"
    assert far.role_hints == ["farfield"]
    assert far.aliases == ["front"]
    assert inv.zone_by_name("wall1").role_hints == ["force_wall"]
    assert inv.zone_by_name("wall1").aliases == ["rear"]
    assert inv.zone_by_name("wall3").role_hints == ["force_wall"]
    assert inv.zone_by_name("nope") is None

    b = MC.bind_roles(inv)
    assert b.status == "resolved" and b.needs_input is False
    # manifest role aliases normalize; explicit tokens resolve to canonical names.
    assert b.bound_zone("farfield") == "Far"
    assert b.bound_zones("far_field") == ["Far"]
    assert b.bound_zones("force_wall") == ["wall1", "wall2"]
    assert b.bound_zone("force_wall") is None
    assert b.bindings["farfield"]["match"] == "explicit"
    assert b.bindings["force_wall"]["match"] == "explicit"
    assert b.source == "manifest_bindings"

    # Source values are normalized and no timestamp is present.
    d = b.to_dict()
    assert "created_at" not in d and "timestamp" not in d
    assert d["bindings"]["farfield"] == {"zones": ["Far"], "match": "explicit"}
    assert d["bindings"]["force_wall"] == {
        "zones": ["wall1", "wall2"], "match": "explicit"}
    cloned = MC.ZoneBinding.from_dict(d)
    assert cloned.to_dict() == d
    assert cloned.binding_hash == b.binding_hash


def test_explicit_bindings_override_manifest_and_from_source():
    inv = MC.MeshInventory.from_dict({
        "zones": [{"name": "f", "type": "pressure-far-field"},
                  {"name": "w1", "type": "wall"},
                  {"name": "w2", "type": "wall"},
                  {"name": "w3", "type": "wall"}],
        "bindings": {"farfield": "f", "force_wall": ["w1"]},
    })
    manifest_b = MC.bind_roles(inv)
    assert manifest_b.bound_zones("force_wall") == ["w1"]
    assert manifest_b.source == "manifest_bindings"

    explicit = MC.bind_roles(inv, explicit_bindings={
        "force_wall": ["w3", "w2"], "farfield": "f"})
    assert explicit.bound_zones("force_wall") == ["w2", "w3"]
    assert explicit.source == "explicit_argument"
    assert explicit.binding_hash != manifest_b.binding_hash

    # Explicit value can be an alias; canonical zone name is emitted.
    inv_alias = MC.MeshInventory.from_dict({
        "zones": [{"name": "far_real", "type": "pressure-far-field",
                   "aliases": ["front"]},
                  {"name": "wall_real", "type": "wall", "aliases": ["side"]}],
    })
    aliased = MC.bind_roles(inv_alias, explicit_bindings={
        "farfield": "front", "force_wall": ["side"]})
    assert aliased.bound_zones("farfield") == ["far_real"]
    assert aliased.bound_zones("force_wall") == ["wall_real"]
    assert aliased.bindings["farfield"]["match"] == "explicit:declared_alias"
    assert aliased.status == "resolved"

    from_source = MC.binding_from_source(
        inv, manifest_bindings={"farfield": "f", "force_wall": ["w2"]})
    assert from_source.bound_zones("force_wall") == ["w2"]
    assert MC.bind_zones(inv).binding_hash == manifest_b.binding_hash

    # Invalid explicit values become structured questions, never silent guessing.
    cases = [
        ({"farfield": "f", "force_wall": ["ghost"]},
         "zone_binding.force_wall.unknown_zone", "unknown_zone"),
        ({"farfield": "f", "force_wall": []},
         "zone_binding.force_wall.missing", "missing"),
        ({"farfield": "f", "force_wall": 7},
         "zone_binding.force_wall.invalid_binding", "invalid_binding"),
        ({"farfield": ["f", "w1"], "force_wall": "w1"},
         "zone_binding.farfield.count_mismatch", "count_mismatch"),
    ]
    for bindings, qid, kind in cases:
        b = MC.bind_roles(inv, explicit_bindings=bindings)
        assert b.needs_input is True and b.status == "needs_input", (bindings, b.to_dict())
        assert any(q["id"] == qid and q["kind"] == kind for q in b.questions), (
            bindings, b.questions)
        assert any(u["role"] and u["kind"] == kind for u in b.unresolved), b.unresolved

    try:
        MC.bind_roles("not-an-inventory")  # type: ignore[arg-type]
    except MC.MeshContractError:
        pass
    else:
        raise AssertionError("non-inventory must raise MeshContractError")


def test_binding_precedence_hints_exact_alias_unique_type():
    # 1) role_hints win over an exact-name zone and unique-type possibility.
    inv = MC.MeshInventory.from_dict({"zones": [
        {"name": "farfield", "type": "wall"},
        {"name": "zone_hint", "type": "wall", "role_hints": ["farfield"]},
        {"name": "ff_type", "type": "pressure-far-field"},
        {"name": "w", "type": "wall", "role_hints": ["force_wall"]},
    ]})
    b = MC.bind_roles(inv)
    assert b.bindings["farfield"] == {"zones": ["zone_hint"],
                                      "match": "declared_role_hint"}

    # 2) exact zone name wins over declared alias and unique type.
    inv = MC.MeshInventory.from_dict({"zones": [
        {"name": "farfield", "type": "wall"},
        {"name": "outer", "type": "wall", "aliases": ["farfield"]},
        {"name": "ff_type", "type": "pressure-far-field"},
        {"name": "w", "type": "wall", "role_hints": ["force_wall"]},
    ]})
    b = MC.bind_roles(inv)
    assert b.bindings["farfield"] == {"zones": ["farfield"], "match": "exact_name"}

    # 3) declared alias wins over unique type.
    inv = MC.MeshInventory.from_dict({"zones": [
        {"name": "outer", "type": "wall", "aliases": ["farfield"]},
        {"name": "ff_type", "type": "pressure-far-field"},
        {"name": "w", "type": "wall", "role_hints": ["force_wall"]},
    ]})
    b = MC.bind_roles(inv)
    assert b.bindings["farfield"] == {"zones": ["outer"], "match": "declared_alias"}

    # 4) unique type-compatible candidate is the last deterministic fallback.
    inv = MC.MeshInventory.from_dict({"zones": [
        {"name": "outer", "type": "pressure_far_field"},
        {"name": "w", "type": "wall", "role_hints": ["force_wall"]},
    ]})
    b = MC.bind_roles(inv)
    assert b.bindings["farfield"] == {"zones": ["outer"], "match": "unique_type"}

    # Explicit bindings are authoritative even when a declared hint exists.
    inv = MC.MeshInventory.from_dict({"zones": [
        {"name": "farfield", "type": "pressure-far-field",
         "role_hints": ["farfield"]},
        {"name": "other_far", "type": "pressure-far-field"},
        {"name": "w", "type": "wall", "role_hints": ["force_wall"]},
    ]})
    b = MC.bind_roles(inv, explicit_bindings={"farfield": "other_far"})
    assert b.bindings["farfield"] == {"zones": ["other_far"], "match": "explicit"}


def test_force_wall_multiple_walls_require_explicit_or_hint():
    inv = MC.MeshInventory.from_dict({"zones": [
        {"name": "farfield", "type": "pressure-far-field"},
        {"name": "wall_b", "type": "wall"},
        {"name": "wall_a", "type": "wall"},
    ]})
    b = MC.bind_roles(inv)
    assert b.status == "needs_input" and b.needs_input is True
    assert b.bound_zone("farfield") == "farfield"
    assert "force_wall" not in b.bindings
    assert b.unresolved == [{
        "role": "force_wall", "kind": "ambiguous",
        "candidates": ["wall_a", "wall_b"], "required": True,
        "message": "角色 force_wall 有 2 个类型兼容的候选 zone: wall_a, wall_b；需要显式绑定/声明 role_hint。",
    }]
    q = next(q for q in b.questions if q["role"] == "force_wall")
    assert q["id"] == "zone_binding.force_wall.ambiguous"
    assert q["kind"] == "ambiguous" and q["type"] == "multi_choice"
    assert q["allow_multiple"] is True
    assert q["candidates"] == ["wall_a", "wall_b"]
    assert q["required"] is True and "force_moment_integration" in q["required_for"]

    explicit = MC.bind_roles(inv, explicit_bindings={
        "farfield": "farfield", "force_wall": ["wall_b", "wall_a"]})
    assert explicit.status == "resolved"
    assert explicit.bound_zones("force_wall") == ["wall_a", "wall_b"]

    hinted = MC.MeshInventory.from_dict({"zones": [
        {"name": "farfield", "type": "pressure-far-field"},
        {"name": "wall_a", "type": "wall", "role_hints": ["force_wall"]},
        {"name": "wall_b", "type": "wall", "role_hints": ["force_wall"]},
        {"name": "wall_c", "type": "wall"},
    ]})
    hb = MC.bind_roles(hinted)
    assert hb.status == "resolved"
    assert hb.bindings["force_wall"] == {
        "zones": ["wall_a", "wall_b"], "match": "declared_role_hint"}

    single = MC.MeshInventory.from_dict({"zones": [
        {"name": "farfield", "type": "pressure-far-field"},
        {"name": "wall_only", "type": "wall"},
    ]})
    sb = MC.bind_roles(single)
    assert sb.bindings["force_wall"] == {"zones": ["wall_only"],
                                         "match": "unique_type"}

    none = MC.MeshInventory.from_dict({"zones": [
        {"name": "farfield", "type": "pressure-far-field"}]})
    nb = MC.bind_roles(none)
    assert nb.needs_input is True
    q2 = next(q for q in nb.questions if q["role"] == "force_wall")
    assert q2["id"] == "zone_binding.force_wall.missing"
    assert q2["kind"] == "missing" and q2["candidates"] == []
    assert q2["available_zones"] == ["farfield"]


def test_missing_farfield_unknown_zone_and_zone_alias_conflict_questions():
    # Missing farfield is a required single-choice question; available zones named.
    inv = MC.MeshInventory.from_dict({"zones": [
        {"name": "wall", "type": "wall", "role_hints": ["force_wall"]}]})
    b = MC.bind_roles(inv)
    assert b.status == "needs_input" and b.needs_input is True
    assert "farfield" not in b.bindings
    q = next(q for q in b.questions if q["role"] == "farfield")
    assert q["id"] == "zone_binding.farfield.missing"
    assert q["kind"] == "missing" and q["type"] == "single_choice"
    assert q["candidates"] == [] and q["available_zones"] == ["wall"]
    assert b.bound_zones("force_wall") == ["wall"]

    # Explicit unknown zone is never approximated.
    b_unknown = MC.bind_roles(inv, explicit_bindings={
        "farfield": "far-zone", "force_wall": ["wall"]})
    assert b_unknown.needs_input is True
    q_u = next(q for q in b_unknown.questions if q["role"] == "farfield")
    assert q_u["id"] == "zone_binding.farfield.unknown_zone"
    assert q_u["kind"] == "unknown_zone" and q_u["requested"] == "far-zone"
    assert q_u["candidates"] == []
    assert "farfield" not in b_unknown.bindings

    # Two zones declaring the same alias conflict -> structured ambiguous_alias.
    inv_conflict = MC.MeshInventory.from_dict({"zones": [
        {"name": "z_b", "type": "wall", "aliases": ["shared"]},
        {"name": "z_a", "type": "wall", "aliases": ["shared"]},
        {"name": "far", "type": "pressure-far-field"},
        {"name": "w", "type": "wall", "role_hints": ["force_wall"]},
    ]})
    b_conflict = MC.bind_roles(inv_conflict, explicit_bindings={
        "farfield": "shared", "force_wall": ["w"]})
    assert b_conflict.status == "needs_input"
    q_a = next(q for q in b_conflict.questions if q["role"] == "farfield")
    assert q_a["id"] == "zone_binding.farfield.ambiguous_alias"
    assert q_a["kind"] == "ambiguous_alias"
    assert q_a["candidates"] == ["z_a", "z_b"]
    assert "farfield" not in b_conflict.bindings
    # Same conflict through the heuristic alias-equals-role branch.
    inv_auto = MC.MeshInventory.from_dict({"zones": [
        {"name": "z_b", "type": "pressure-far-field", "aliases": ["farfield"]},
        {"name": "z_a", "type": "pressure-far-field", "aliases": ["farfield"]},
        {"name": "w", "type": "wall", "role_hints": ["force_wall"]},
    ]})
    b_auto = MC.bind_roles(inv_auto)
    assert b_auto.status == "needs_input"
    q_b = next(q for q in b_auto.questions if q["role"] == "farfield")
    assert q_b["id"] == "zone_binding.farfield.ambiguous_alias"
    assert q_b["kind"] == "ambiguous_alias" and q_b["candidates"] == ["z_a", "z_b"]


def test_duplicate_role_aliases_are_flagged_in_effective_source_only():
    """Same/different targets inside explicit or manifest are never silent."""
    inv = MC.MeshInventory.from_dict({"zones": [
        {"name": "f1", "type": "pressure-far-field"},
        {"name": "f2", "type": "pressure-far-field"},
        {"name": "wall", "type": "wall", "role_hints": ["force_wall"]},
    ]})
    manifest_inv = MC.MeshInventory.from_dict({
        "zones": [{"name": "f1", "type": "pressure-far-field"},
                  {"name": "f2", "type": "pressure-far-field"},
                  {"name": "wall", "type": "wall",
                   "role_hints": ["force_wall"]}],
        "bindings": {},
    })
    cases = [
        # (targets, expected_kind, question id suffix, conflict flag)
        ("f2", "conflicting_binding", "conflicting_binding", True),
        ("f1", "duplicate_alias", "duplicate_alias", False),
    ]
    for second_target, kind, suffix, conflict in cases:
        bindings = {"farfield": "f1", "far_field": second_target,
                    "force_wall": ["wall"]}
        manifest_inv.bindings = dict(bindings)
        inv_explicit = MC.MeshInventory.from_dict({
            "zones": [{"name": "f1", "type": "pressure-far-field"},
                      {"name": "f2", "type": "pressure-far-field"},
                      {"name": "wall", "type": "wall",
                       "role_hints": ["force_wall"]}],
        })
        for label, b in (
            ("explicit", MC.bind_roles(inv_explicit, explicit_bindings=bindings)),
            ("manifest", MC.bind_roles(manifest_inv)),
        ):
            assert b.needs_input is True and b.status == "needs_input", (
                label, b.to_dict())
            qid = f"zone_binding.farfield.{suffix}"
            q = next((q for q in b.questions if q["id"] == qid), None)
            assert q is not None, (label, kind, b.questions)
            assert q["kind"] == kind and q["role"] == "farfield"
            assert q["required"] is True
            assert q.get("conflict") is conflict, (label, q)
            assert "farfield" not in b.bindings, (label, b.bindings)
            assert any(u.get("role") == "farfield" and u.get("kind") == kind
                       and u.get("conflict") is conflict for u in b.unresolved), (
                label, b.unresolved)
            assert b.warnings, (label, b.warnings)
            assert b.to_dict()["warnings"] == b.warnings
            cloned = MC.ZoneBinding.from_dict(b.to_dict())
            assert cloned.warnings == b.warnings
            assert cloned.to_dict() == b.to_dict()
            assert cloned.binding_hash == b.binding_hash
            if conflict:
                assert any("目标不一致" in w for w in b.warnings)
            else:
                assert any("目标相同" in w for w in b.warnings)


def test_explicit_source_is_exclusive_and_missing_role_uses_inference():
    """Non-None explicit_bindings ignores manifest bindings completely."""
    inv = MC.MeshInventory.from_dict({
        "mesh": {"file": "x"},
        "zones": [
            {"name": "farfield", "type": "pressure-far-field"},
            {"name": "wall_manifest", "type": "wall"},
            {"name": "wall_hint", "type": "wall", "role_hints": ["force_wall"]},
        ],
        "bindings": {"farfield": "farfield",
                     "force_wall": ["wall_manifest"]},
    })
    # Missing role in explicit source uses role_hints, never manifest binding.
    b = MC.bind_roles(inv, explicit_bindings={"farfield": "farfield"})
    assert b.status == "resolved" and b.needs_input is False, b.to_dict()
    assert b.source == "explicit_argument"
    assert b.bound_zones("force_wall") == ["wall_hint"]
    assert b.bindings["force_wall"]["match"] == "declared_role_hint"
    assert b.bindings["farfield"]["match"] == "explicit"
    assert b.warnings == []

    # Without a hint, two walls are ambiguous; manifest's single wall is ignored.
    inv_amb = MC.MeshInventory.from_dict({
        "zones": [
            {"name": "farfield", "type": "pressure-far-field"},
            {"name": "w1", "type": "wall"},
            {"name": "w2", "type": "wall"},
        ],
        "bindings": {"farfield": "farfield", "force_wall": ["w1"]},
    })
    b_amb = MC.bind_roles(inv_amb, explicit_bindings={"farfield": "farfield"})
    assert b_amb.status == "needs_input" and b_amb.needs_input is True
    assert "force_wall" not in b_amb.bindings
    q = next(q for q in b_amb.questions if q["role"] == "force_wall")
    assert q["id"] == "zone_binding.force_wall.ambiguous"
    assert q["candidates"] == ["w1", "w2"]
    assert b_amb.source == "explicit_argument"

    # A clean explicit mapping fully overrides the manifest, including other target.
    override = MC.bind_roles(inv, explicit_bindings={
        "farfield": "farfield", "force_wall": ["wall_manifest"]})
    assert override.status == "resolved" and override.source == "explicit_argument"
    assert override.bound_zones("force_wall") == ["wall_manifest"]
    # Manifest-only call consumes manifest bindings normally.
    manifest_b = MC.bind_roles(inv)
    assert manifest_b.status == "resolved" and manifest_b.source == "manifest_bindings"
    assert manifest_b.bound_zones("force_wall") == ["wall_manifest"]
    assert override.binding_hash != manifest_b.binding_hash  # source is hashed

    # With neither manifest nor explicit bindings, heuristic source is recorded.
    inv_plain = MC.MeshInventory.from_dict({"zones": [
        {"name": "f", "type": "pressure-far-field"},
        {"name": "w", "type": "wall"},
    ]})
    plain = MC.bind_roles(inv_plain)
    assert plain.status == "resolved" and plain.source == "inventory_roles"
    assert plain.bound_zones("farfield") == ["f"]
    assert plain.bound_zones("force_wall") == ["w"]
    assert plain.binding_hash != MC.bind_roles(
        inv_plain, explicit_bindings={"farfield": "f", "force_wall": ["w"]}
    ).binding_hash


def test_case_insensitive_is_opt_in_exact_only_not_fuzzy():
    # Exact zone name: default sensitive -> missing; opt-in -> exact_name_casefold.
    inv = MC.MeshInventory.from_dict({"zones": [
        {"name": "FarField", "type": "wall"},
        {"name": "w", "type": "wall", "role_hints": ["force_wall"]},
    ]})
    strict = MC.bind_roles(inv)
    assert strict.status == "needs_input"
    assert any(q["id"] == "zone_binding.farfield.missing" for q in strict.questions)
    fold = MC.bind_roles(inv, case_insensitive=True)
    assert fold.status == "resolved"
    assert fold.bound_zone("farfield") == "FarField"
    assert fold.bindings["farfield"]["match"] == "exact_name_casefold"

    # Declared alias: default sensitive -> missing; opt-in -> alias_casefold.
    inv_alias = MC.MeshInventory.from_dict({"zones": [
        {"name": "outer", "type": "wall", "aliases": ["FarField"]},
        {"name": "w", "type": "wall", "role_hints": ["force_wall"]},
    ]})
    assert MC.bind_roles(inv_alias).status == "needs_input"
    fold_alias = MC.bind_roles(inv_alias, case_insensitive=True)
    assert fold_alias.bound_zone("farfield") == "outer"
    assert fold_alias.bindings["farfield"]["match"] == "declared_alias_casefold"

    # Explicit token: default sensitive -> unknown_zone; opt-in resolves.
    inv_exp = MC.MeshInventory.from_dict({"zones": [
        {"name": "Wall_1", "type": "wall"},
        {"name": "FF", "type": "pressure-far-field"},
    ]})
    bad = MC.bind_roles(inv_exp, explicit_bindings={
        "farfield": "ff", "force_wall": ["wall_1"]})
    assert bad.status == "needs_input"
    assert any(q["id"] == "zone_binding.farfield.unknown_zone" for q in bad.questions)
    good = MC.bind_roles(inv_exp, explicit_bindings={
        "farfield": "ff", "force_wall": ["wall_1"]}, case_insensitive=True)
    assert good.status == "resolved"
    assert good.bound_zones("farfield") == ["FF"]
    assert good.bound_zones("force_wall") == ["Wall_1"]
    assert good.bindings["farfield"]["match"] == "explicit:exact_name_casefold"

    # No substring/glob/prefix/fuzzy matching even when case_insensitive=True.
    inv_fuzzy = MC.MeshInventory.from_dict({"zones": [
        {"name": "farfield_extra", "type": "wall"},
        {"name": "wall_outer", "type": "wall"},
        {"name": "w", "type": "wall", "role_hints": ["force_wall"]},
    ]})
    for token in ("far", "far*", "farfield_", "farfield_extra_2", "wall_outer_extra"):
        fb = MC.bind_roles(inv_fuzzy, explicit_bindings={
            "farfield": token, "force_wall": ["w"]}, case_insensitive=True)
        assert fb.needs_input is True and "farfield" not in fb.bindings, token
        assert any(q["role"] == "farfield" and q["kind"] == "unknown_zone"
                   for q in fb.questions), token


def test_binding_and_inventory_hashes_are_deterministic_and_sensitive():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        mesh = _write_mesh(td, "m.msh.h5", b"mesh-one")
        data_a = {
            "mesh": {"file": str(mesh), "units": "m"},
            "zones": [
                {"name": "z_b", "type": "wall", "aliases": ["b"]},
                {"name": "z_a", "type": "wall", "aliases": ["a"]},
                {"name": "far", "type": "pressure-far-field"},
            ],
            "bindings": {"farfield": "far", "force_wall": ["z_b", "z_a"]},
            "model": {"reference": {"S_ref_m2": 1.0}},
        }
        # Reordered input zones / bindings produces the same normalized facts/hash.
        data_b = {
            "mesh": {"units": "m", "file": str(mesh)},
            "zones": [
                {"name": "far", "type": "pressure-far-field"},
                {"name": "z_a", "type": "wall", "aliases": ["a"]},
                {"name": "z_b", "type": "wall", "aliases": ["b"]},
            ],
            "bindings": {"force_wall": ["z_b", "z_a"], "farfield": "far"},
            "model": {"reference": {"S_ref_m2": 1.0}},
        }
        inv_a = MC.MeshInventory.from_dict(data_a)
        inv_b = MC.MeshInventory.from_dict(data_b)
        ha = inv_a.inventory_hash()
        assert ha == inv_b.inventory_hash() == inv_a.inventory_hash()
        assert len(ha) == 64 and all(c in "0123456789abcdef" for c in ha)
        assert "created_at" not in inv_a.to_dict() and "timestamp" not in inv_a.to_dict()

        ba = MC.bind_roles(inv_a)
        bb = MC.bind_roles(inv_b)
        assert ba.binding_hash == bb.binding_hash == ba.binding_hash
        assert ba.inventory_hash == ha
        assert len(ba.binding_hash) == 64
        assert "created_at" not in ba.to_dict() and "timestamp" not in ba.to_dict()
        assert ba.bound_zones("force_wall") == ["z_a", "z_b"]

        # Hash changes when mesh content, zones, bindings or resolution changes.
        mesh2 = _write_mesh(td, "m2.msh.h5", b"mesh-two")
        inv_mesh2 = MC.MeshInventory.from_dict({
            **data_a, "mesh": {"file": str(mesh2), "units": "m"}})
        assert inv_mesh2.inventory_hash() != ha
        inv_units = MC.MeshInventory.from_dict({
            **data_a, "mesh": {"file": str(mesh), "units": "mm"}})
        assert inv_units.inventory_hash() != ha
        inv_zones = MC.MeshInventory.from_dict({
            **data_a, "zones": data_a["zones"] + [
                {"name": "z_c", "type": "wall"}]})
        assert inv_zones.inventory_hash() != ha
        inv_bind = MC.MeshInventory.from_dict({
            **data_a, "bindings": {"farfield": "far", "force_wall": ["z_a"]}})
        assert inv_bind.inventory_hash() != ha

        b_explicit = MC.bind_roles(inv_a, explicit_bindings={
            "farfield": "far", "force_wall": ["z_a"]})
        assert b_explicit.binding_hash != ba.binding_hash
        b_required = MC.bind_roles(inv_a, required_roles=("farfield",))
        assert b_required.binding_hash != ba.binding_hash
        assert b_required.required_roles == ["farfield"]
        b_fold = MC.bind_roles(inv_a, case_insensitive=True)
        assert b_fold.binding_hash != ba.binding_hash
        assert b_fold.case_insensitive is True
        assert "case-insensitive" in " ".join(b_fold.rules)
        assert "case-sensitive" in " ".join(ba.rules)
        assert b_fold.to_dict()["case_insensitive"] is True


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all mesh-contract tests passed ({len(fns)})")
