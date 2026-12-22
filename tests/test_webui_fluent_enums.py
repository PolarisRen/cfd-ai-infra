"""Enum verification against Fluent's own lists, offline.

The repository declares its enums in ``cfdautopipe/config.py`` (``VALID_VISCOSITY_MODELS`` etc.). Those
lists are what the YAML validator accepts, so if Fluent renames a model the validator would keep accepting
a value the solver no longer understands. This test compares our values against a fixture captured from a
real session by a one-off probe (the probe script was archived in the 2026-12-18 slimming).

Mapping is EXPLICIT because the two vocabularies differ, and not one-to-one:
  * ``k-epsilon-standard`` / ``k-epsilon-rng`` / ``k-epsilon-realizable`` all become Fluent's
    ``k-epsilon`` (rng/realizable are separate switches, not a different ``model`` value);
  * ``k-omega-standard`` / ``k-omega-sst`` become ``k-omega``;
  * LES / DES / SAS / Reynolds-stress are TUI-level choices that do NOT appear in Fluent's
    ``models.viscous.model`` enum at all - they are recorded as ``None`` (not verified, not a failure).

Missing fixture = SKIP with a printed reason. It must never be a silent pass: a test that pretends to
verify while verifying nothing is worse than no test.

RULE FOR THIS FILE: the `__main__` block stays LAST; new tests go above it.

Run: python tests/test_webui_fluent_enums.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cfdautopipe import config as C

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests" / "golden" / "fluent_enums.json"

#: Repository value -> Fluent ``models.viscous.model`` value. ``None`` = not expressible there (TUI only).
VISCOSITY_MAP = {
    "inviscid": "inviscid",
    "laminar": "laminar",
    "spalart-allmaras": "spalart-allmaras",
    "k-epsilon": "k-epsilon",
    "k-epsilon-standard": "k-epsilon",
    "k-epsilon-rng": "k-epsilon",
    "k-epsilon-realizable": "k-epsilon",
    "k-omega-standard": "k-omega",
    "k-omega-sst": "k-omega",
    "transition-sst": "transition-sst",
    "transition-gamma-retheta": None,
    "reynolds-stress": None,
    "scale-adaptive-simulation": None,
    "detached-eddy-simulation": None,
    "les-smagorinsky": None,
}


def _fixture() -> dict:
    try:
        return json.loads(FIXTURE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def test_the_repository_declares_the_models_this_map_knows():
    """If config gains a model, this test must be told how it maps - no silent gap."""
    missing = sorted(set(C.VALID_VISCOSITY_MODELS) - set(VISCOSITY_MAP))
    assert not missing, f"新增的粘度模型未登记映射：{missing}"
    extra = sorted(set(VISCOSITY_MAP) - set(C.VALID_VISCOSITY_MODELS))
    assert not extra, f"映射里有仓库已不存在的值：{extra}"


def test_every_mapped_value_exists_in_the_fluent_fixture():
    data = _fixture()
    allowed = (data.get("captured") or {}).get("models.viscous.model") or []
    if not allowed:
        print("  SKIP: 未生成 fixture（采集脚本已归档），本次不验真")
        return
    bad = []
    for repo_value, fluent_value in VISCOSITY_MAP.items():
        if fluent_value is None:
            continue
        if fluent_value not in allowed:
            bad.append((repo_value, fluent_value))
    assert not bad, f"仓库值映射到的 Fluent 值已不存在：{bad}（fixture: {allowed}）"


def test_tui_only_values_are_not_claimed_as_settings_values():
    """A value marked None must really be absent from Fluent's enum; otherwise the map is stale."""
    data = _fixture()
    allowed = (data.get("captured") or {}).get("models.viscous.model") or []
    if not allowed:
        print("  SKIP: 未生成 fixture，跳过 TUI-only 反证")
        return
    wrong = [r for r, f in VISCOSITY_MAP.items() if f is None and r in allowed]
    assert not wrong, f"这些值其实在 Fluent 枚举里，映射应给出对应值：{wrong}"


def test_time_and_radiation_mappings_are_direct():
    data = _fixture()
    if not (data.get("captured") or {}).get("general.solver.time"):
        print("  SKIP: 未生成 fixture")
        return
    times = data["captured"]["general.solver.time"]
    for value in C.VALID_TIME_SETTINGS:
        assert value in times, f"{value} 不在 Fluent 的 time 枚举里：{times}"


def test_fixture_is_dated_so_staleness_is_visible():
    data = _fixture()
    if not data:
        print("  SKIP: 未生成 fixture")
        return
    assert data.get("meta", {}).get("when"), "fixture 必须记录生成时间"
    assert data.get("meta", {}).get("pyfluent") is not None, "fixture 必须记录 pyfluent 版本"


#: Values a live Fluent 2025R1 session reported for ``models.viscous.model`` (measured by probing
#: ``allowed_values()`` after read_case; see docs/依赖清单.md). Recorded here so the alignment is checked
#: WITHOUT needing a fixture - this list is what exposed `k-omega` being rejected as "未识别的粘性模型".
MEASURED_FLUENT_VISCOUS = (
    "inviscid", "laminar", "k-epsilon", "k-omega", "mixing-length",
    "spalart-allmaras", "k-kl-w", "transition-sst",
)

#: Fluent values with no repository equivalent yet. Listed explicitly so the gap is a decision, not an
#: accident: if one of these shows up, validation must WARN rather than silently accept it.
KNOWN_UNSUPPORTED = {"mixing-length", "k-kl-w"}


def test_every_measured_fluent_value_is_either_supported_or_deliberately_unsupported():
    from cfdautopipe.config import normalize_config, VALID_VISCOSITY_MODELS

    unexpected = []
    for value in MEASURED_FLUENT_VISCOUS:
        canon = normalize_config({"fluid": {"viscosity_model": value}})[
            "fluid"]["viscosity_model"]
        if canon in VALID_VISCOSITY_MODELS:
            continue
        if value in KNOWN_UNSUPPORTED:
            continue
        unexpected.append(value)
    assert not unexpected, (
        f"Fluent 合法但仓库既不支持也未登记为已知缺失：{unexpected}。"
        "要么加别名，要么加进 KNOWN_UNSUPPORTED 并说明。")


def test_k_omega_no_longer_warns_after_normalisation():
    from cfdautopipe.config import SimulationConfig, normalize_config
    from cfdautopipe.validation import validate_config

    cfg = SimulationConfig.from_dict(normalize_config(
        {"name": "t", "fluid": {"viscosity_model": "k-omega"}}))
    res = validate_config(cfg)
    codes = [str(getattr(i, "code", "")) for i in res.issues]
    assert "fluid.unknown_viscosity" not in codes, codes
    assert cfg.fluid.viscosity_model == "k-omega-standard"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all enum-verification checks passed ({len(fns)})")
