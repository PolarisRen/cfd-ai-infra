"""重写后验证器的结构锁与行为锁。

覆盖数据驱动的枚举规则表、纯生成器发射器、公开结果/报告结构，以及各小节的
关键分支。只读写内存中的配置，不接触 Fluent、文件系统运行目录或外部进程。
"""

import dataclasses
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import config as config_mod
from cfdautopipe import validation as V
from cfdautopipe.config import SimulationConfig


def _cfg(**over):
    data = {
        "name": "rewrite",
        "output_dir": "out",
        "geometry": {"file": "x.step"},
        "boundary": {"boundaries": {
            "in": {"type": "velocity-inlet", "magnitude": 1.0},
            "out": {"type": "pressure-outlet", "reference": 0.0},
        }},
    }
    data.update(over)
    return SimulationConfig.from_dict(data)


def _codes(result):
    return [issue.code for issue in result.issues]


def test_public_surface_and_rule_registry():
    assert dataclasses.is_dataclass(V.ValidationIssue)
    assert dataclasses.is_dataclass(V.ValidationResult)
    assert [item.value for item in V.IssueSeverity] == [
        "error", "warning", "info"]
    assert isinstance(V.IssueSeverity.ERROR, str)
    assert V.VALID_GEOMETRY_UNITS is config_mod.VALID_GEOMETRY_UNITS
    assert V.VALID_MESH_ENGINES is config_mod.VALID_MESH_ENGINES
    assert V.VALID_MESH_METHODS is config_mod.VALID_MESH_METHODS
    assert V.VALID_SOLVER_MODELS is config_mod.VALID_SOLVER_MODELS
    assert V.VALID_VISCOSITY_MODELS is config_mod.VALID_VISCOSITY_MODELS
    assert V.VALID_RADIATION_MODELS is config_mod.VALID_RADIATION_MODELS
    assert V.VALID_MULTIPHASE_MODELS is config_mod.VALID_MULTIPHASE_MODELS
    assert V.VALID_TIME_SETTINGS is config_mod.VALID_TIME_SETTINGS
    paths = [rule.path for rule in V._ENUM_RULES]
    assert set(paths) == {
        "geometry.units", "mesh.method", "mesh.engine", "fluid.model",
        "fluid.time", "fluid.viscosity_model", "fluid.radiation_model",
        "fluid.multiphase",
    }
    assert len(paths) == len(set(paths))
    assert set(V._ENUM_BY_PATH) == set(paths)
    for rule in V._ENUM_RULES:
        assert rule.level in (V.IssueSeverity.ERROR, V.IssueSeverity.WARNING)
        assert list(config_mod.enum_of(rule.path))
        assert V._ENUM_BY_PATH[rule.path] is rule


def test_issue_result_views_and_strings():
    plain = V.ValidationIssue(V.IssueSeverity.INFO, "x.y", "说明")
    hinted = V.ValidationIssue(
        V.IssueSeverity.WARNING, "x.z", "注意", "section", "修复")
    assert str(plain) == "[INFO] 说明"
    assert str(hinted) == "[WARNING] 注意 (建议: 修复)"
    assert str(V.IssueSeverity.ERROR) == "IssueSeverity.ERROR"
    result = V.ValidationResult()
    assert result.ok and result.summary() == "errors=0, warnings=0, infos=0"
    result.add_warning("w.one", "警告")
    result.add_info("i.one", "信息")
    assert result.ok and len(result.errors) == 0
    assert len(result.warnings) == 1 and len(result.infos) == 1
    result.add(V.ValidationIssue(V.IssueSeverity.ERROR, "e.one", "错误"))
    assert not result.ok
    assert result.summary() == "errors=1, warnings=1, infos=1"
    manual = V.ValidationResult()
    manual.add_error("e.two", "错误2", "sec", "改")
    manual.add_warning("w.two", "警告2")
    manual.add_info("i.two", "信息2")
    assert [i.code for i in manual.errors] == ["e.two"]
    assert manual.errors[0].section == "sec"
    assert manual.warnings[0].code == "w.two"
    assert manual.infos[0].code == "i.two"


def test_validation_report_text_exact_layout():
    empty = V.ValidationResult()
    assert V.validation_report_text(empty) == (
        "配置校验报告\n"
        "====================\n"
        "\n"
        "通过：errors=0, warnings=0, infos=0\n"
    )
    result = V.ValidationResult()
    result.add(V.ValidationIssue(V.IssueSeverity.ERROR, "e", "boom", hint="fix"))
    result.add(V.ValidationIssue(V.IssueSeverity.WARNING, "w", "warn"))
    result.add(V.ValidationIssue(V.IssueSeverity.INFO, "i", "note"))
    text = V.validation_report_text(result)
    assert text == (
        "配置校验报告\n"
        "====================\n"
        "\n"
        "未通过：errors=1, warnings=1, infos=1\n"
        "\n"
        "[错误 1]\n"
        "  [ERROR] boom (建议: fix)\n"
        "\n"
        "[警告 1]\n"
        "  [WARNING] warn\n"
        "\n"
        "[信息 1]\n"
        "  [INFO] note\n"
    )


def test_enum_rules_are_data_driven():
    base = _cfg()
    for rule in V._ENUM_RULES:
        section_name, _, field_name = rule.path.partition(".")
        section = getattr(base, section_name)
        setattr(section, field_name, "__bad_value__")
        validator = V.ConfigValidator(base)
        assert validator._check_enum(rule.path) is None
        assert len(validator.result.issues) == 1
        issue = validator.result.issues[0]
        assert issue.severity is rule.level
        assert issue.code == rule.code
        assert issue.section == rule.path
        assert issue.message == f"{rule.label}: __bad_value__"
        allowed = sorted(config_mod.enum_of(rule.path))
        assert issue.hint == f"{rule.hint_word}: {allowed}"
        valid = allowed[0]
        setattr(section, field_name, valid.upper() if rule.fold_case else valid)
        clean = V.ConfigValidator(base)
        assert clean._check_enum(rule.path) is None
        assert clean.result.issues == []


def test_check_methods_chain_and_run_all_logs():
    cfg = _cfg(
        geometry={"file": "x.xyz"},
        fluid={"radiation": True},
    )
    validator = V.ConfigValidator(cfg)
    assert validator.check_name() is validator
    assert validator.check_ansys_version() is validator
    assert validator.result.issues == []
    assert validator.check_geometry() is validator
    assert "geometry.unknown_ext" in _codes(validator.result)
    records = []

    class _Handler(logging.Handler):
        def emit(self, record):
            records.append((record.levelno, record.getMessage()))

    target = logging.getLogger("cfdautopipe.validation")
    handler = _Handler()
    old_level = target.level
    target.addHandler(handler)
    target.setLevel(logging.DEBUG)
    try:
        result = validator.run_all()
        assert result is validator.result
    finally:
        target.removeHandler(handler)
        target.setLevel(old_level)
    assert "fluid.radiation" in _codes(result)
    logged = [message for _level, message in records]
    for issue in result.issues:
        assert str(issue) in logged
    assert f"校验完成: {result.summary()}" in logged
    # radiation/radiation_model are reserved but not implemented by the Fluent
    # execution path: validation must surface an error, not a harmless note.
    assert any(level == logging.ERROR for level, _msg in records) is True


def test_unimplemented_physics_rejected_fail_closed():
    cases = [
        {"multiphase": "vof"},
        {"multiphase": "mixture"},
        {"multiphase": "eulerian"},
        {"radiation": True, "radiation_model": "p1"},
        {"radiation": False, "radiation_model": "p1"},
        {"acoustics_fwh": True},
    ]
    for overrides in cases:
        result = V.validate_config(_cfg(fluid=overrides))
        codes = _codes(result)
        assert result.ok is False, (overrides, codes)
        if "multiphase" in overrides:
            assert "fluid.multiphase" in codes, (overrides, codes)
        if "radiation" in overrides or "radiation_model" in overrides:
            assert "fluid.radiation" in codes, (overrides, codes)
        if overrides.get("acoustics_fwh"):
            assert "fluid.acoustics_fwh" in codes, (overrides, codes)
    clean = V.validate_config(_cfg())
    clean_codes = _codes(clean)
    assert not ({"fluid.multiphase", "fluid.radiation", "fluid.acoustics_fwh"} & set(clean_codes)), clean_codes


def test_boundary_matrix_and_visible_declarations():
    empty_codes = _codes(V.validate_config(_cfg(boundary={"boundaries": {}})))
    assert "boundary.none" in empty_codes
    assert "boundary.none_with_case" not in empty_codes
    with_case = _cfg(case_file="c.cas", boundary={"boundaries": {}})
    result = V.validate_config(with_case)
    assert "boundary.none_with_case" in _codes(result)
    assert not result.ok
    declared = _cfg(case_file="c.cas", boundary={
        "boundaries": {}, "use_case_bcs": True})
    result = V.validate_config(declared)
    assert "boundary.use_case_bcs" in _codes(result)
    assert result.ok
    dual = _cfg(case_file="c.cas", boundary={
        "boundaries": {"in": {"type": "velocity-inlet", "magnitude": 1}},
        "use_case_bcs": True,
    })
    result = V.validate_config(dual)
    assert any(issue.code == "boundary.dual_bc_decl" and
               V.VALIDATION_MSG_DUAL_BC_DECL in issue.message
               for issue in result.warnings)

    cfg = _cfg(boundary={"boundaries": {
        "bad": "not-a-mapping",
        "missing": {},
        "odd": {"type": "weird-kind"},
        "in0": {"type": "velocity-inlet"},
        "in1": {"type": "mass-flow-inlet", "value": -2},
        "in2": {"type": "pressure-inlet", "magnitude": None, "value": 5},
        "wall": {
            "type": "wall", "roughness": 0.1,
            "roughness_height": 0.2, "adhesion": True},
        "out": {"type": "outflow"},
    }})
    result = V.validate_config(cfg)
    codes = _codes(result)
    assert "boundary.not_dict" in codes
    assert "boundary.no_type" in codes
    assert "boundary.unknown_type" in codes
    assert codes.count("boundary.inlet_no_magnitude") == 2
    assert "boundary.inlet_negative" in codes
    rough = [i for i in result.errors
             if i.code == "boundary.roughness_not_supported"]
    assert len(rough) == 1 and "roughness）" in rough[0].message
    assert "boundary.adhesion" in codes
    assert "boundary.outlet_no_ref" in codes
    assert not any(code.startswith("balance.") for code in codes)

    no_inlet = _cfg(boundary={"boundaries": {
        "out": {"type": "pressure-outlet", "reference": 0}}})
    assert "balance.no_inlet" in _codes(V.validate_config(no_inlet))
    no_outlet = _cfg(boundary={"boundaries": {
        "in": {"type": "velocity-inlet", "magnitude": 1}}})
    assert "balance.no_outlet" in _codes(V.validate_config(no_outlet))


def test_geometry_fluid_and_numeric_guards():
    faceted = _cfg(geometry={"file": "Part.STL"})
    result = V.validate_config(faceted)
    assert "geometry.facet_not_meshable" in _codes(result)
    assert result.errors[0].hint == "STL/OBJ 不能直接进入 Fluent Meshing 水密工作流"
    manual = _cfg(geometry={"file": "Part.STL"}, mesh_mode="manual")
    assert "geometry.facet_not_meshable" not in _codes(V.validate_config(manual))
    prime = _cfg(geometry={"file": "Part.STL"},
                 mesh={"engine": "ansys-meshing"})
    assert "geometry.facet_not_meshable" not in _codes(V.validate_config(prime))
    bad_units = _cfg(geometry={"file": "x.step", "units": "banana"})
    issues = V.validate_config(bad_units).errors
    assert any(i.code == "geometry.bad_units" and "banana" in i.message
               for i in issues)
    null_units = _cfg(geometry={"file": "x.step", "units": None})
    assert "geometry.bad_units" in _codes(V.validate_config(null_units))
    no_file = _cfg(geometry={"file": "", "units": "banana"})
    assert "geometry.bad_units" not in _codes(V.validate_config(no_file))

    fluid_bad = _cfg(fluid={
        "density": 0, "viscosity": 0, "temperature": 0,
        "model": "density-based", "time": "steady",
        "radiation": True, "radiation_model": "none",
    })
    result = V.validate_config(fluid_bad)
    codes = _codes(result)
    assert "fluid.density_nonpositive" in codes
    assert "fluid.viscosity_nonpositive" in codes
    assert "fluid.temperature_abs" in codes
    assert "fluid.density_steady" in codes
    assert "fluid.radiation" in codes
    assert "fluid.radiation_none" in codes
    no_temp = _cfg()
    no_temp.fluid.temperature = None
    assert "fluid.temperature_abs" not in _codes(V.validate_config(no_temp))

    mesh_bad = _cfg(mesh={
        "growth_rate": 1.0, "inflation_layers": -3,
        "target_size": 1e-9,
        "refinements": [
            {"region": "r0", "target_size": 0},
            {"region": "r1", "target_size": "abc"},
            {"region": "r2", "target_size": "2.5"},
            {"region": "r3", "target_size": "nan"},
            {"target_size": 1},
            "junk",
        ],
    })
    result = V.validate_config(mesh_bad)
    codes = _codes(result)
    assert "mesh.growth_rate" in codes
    assert "mesh.inflation_negative" in codes
    assert "mesh.size_tiny" in codes
    assert codes.count("mesh.region_unnamed") == 2
    assert any(i.code == "mesh.region_size" and "r0" in i.message
               for i in result.errors)
    assert any(i.code == "mesh.region_size" and "r1" in i.message
               for i in result.errors)
    assert not any(i.section == "mesh.refinements" and
                   ("r2" in i.message or "r3" in i.message)
                   for i in result.issues)


def test_solve_results_and_online_gates():
    solve_bad = _cfg(fluid={"time": "transient"}, solve={
        "max_iterations": 0, "transient_time_step": 0, "parallel": -1,
        "convergence": {"residuals": "abc"},
    })
    assert set(_codes(V.validate_config(solve_bad))) >= {
        "solve.iterations", "solve.time_step_nonpositive",
        "solve.parallel_negative", "solve.bad_residual_tol"}
    steady_step = _cfg(solve={
        "max_iterations": 100001, "transient_time_step": 0.1,
        "parallel": 300, "convergence": {"residuals": 1.5},
    })
    assert set(_codes(V.validate_config(steady_step))) >= {
        "solve.iterations_large", "solve.steady_time_step",
        "solve.parallel_large", "solve.residual_tol_range"}
    nan_tol = _cfg()
    nan_tol.solve.convergence = {"residuals": float("nan")}
    assert "solve.residual_tol_range" not in _codes(V.validate_config(nan_tol))
    results_bad = _cfg(results={
        "fields": [], "export_formats": []})
    assert set(_codes(V.validate_config(results_bad))) >= {
        "results.no_fields", "results.no_export"}

    cfg = _cfg(results={"forces": ["wall"]})
    offline = V.validate_config(cfg)
    assert "boundary.type_consistency_unchecked" in _codes(offline)
    assert "boundary.unknown_zone" not in _codes(offline)
    online = V.validate_config(
        cfg, known_zones=["wall"], known_reports=["flow-time"],
        known_zone_types={"in": "wall"},
    )
    codes = _codes(online)
    assert "boundary.unknown_zone" in codes
    assert "results.unknown_force_zone" not in codes
    assert "boundary.retype_undeclared" in codes
    explicit = _cfg(boundary={"boundaries": {
        "in": {"type": "velocity-inlet", "magnitude": 1, "retype": True},
        "out": {"type": "pressure-outlet", "reference": 0},
    }})
    res = V.validate_config(explicit, known_zone_types={"in": "wall"})
    assert "boundary.retype_explicit" in _codes(res)
    assert "boundary.retype_undeclared" not in _codes(res)
    assert res.ok
    redundant = V.validate_config(
        _cfg(boundary={"boundaries": {
            "in": {"type": "velocity-inlet", "magnitude": 1, "retype": True},
        }}),
        known_zone_types={"in": "velocity-inlet"})
    assert "boundary.retype_redundant" in _codes(redundant)
    monitors = _cfg(solve={"monitors": ["lift", "flow-time"]})
    monitored = V.validate_config(monitors, known_reports=["flow-time"])
    assert _codes(monitored).count("solve.unknown_monitor") == 1
    assert V.validate_config(monitors).ok


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all validation rewrite checks passed ({len(fns)})")
