# -*- coding: utf-8 -*-
"""Offline tests for the community problem & recipe library skeleton.

No solver, Fluent, network, or public repository writes; temp dirs only.
Run: python tests/test_problem_library.py
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cfdautopipe import problem_library as PL  # noqa: E402


def _load(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _dump(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _jsonschema_check(instance, schema_path: Path) -> None:
    try:
        import jsonschema
    except ImportError:
        return
    jsonschema.validate(instance=instance, schema=json.loads(schema_path.read_text(encoding="utf-8")))


def _assert_errors(errors: list[str], needle: str) -> None:
    assert any(needle in err for err in errors), f"expected {needle!r} in errors: {errors}"


def _real_cards():
    pc = _load(ROOT / "knowledge/problems/catalog.yaml")
    rc = _load(ROOT / "knowledge/recipes/catalog.yaml")
    problems = {e["id"]: _load(ROOT / e["file"]) for e in pc["problems"]}
    recipes = {e["id"]: _load(ROOT / e["file"]) for e in rc["recipes"]}
    return pc, rc, problems, recipes


def test_real_library_and_templates_are_valid_offline_and_ci():
    report = PL.validate_library(ROOT)
    assert report["ok"], report["errors"]
    assert report["problems"] == 8, report
    assert report["recipes"] == 10, report
    assert report["verified_problems"] == [], report
    assert report["verified_recipes"] == [], report
    assert report["evidence_ids"] >= 10
    assert report["cases"] >= 2
    assert PL.validate_templates(ROOT) == []
    report_ci = PL.run_validation(ROOT, ci=True)
    assert report_ci["ok"], report_ci["errors"]
    assert report_ci["templates_ok"] and report_ci["ci_ok"] and report_ci["ci_checked"]

    pc, rc, problems, recipes = _real_cards()
    js = ROOT / "knowledge/problems/schema"
    jsr = ROOT / "knowledge/recipes/schema"
    _jsonschema_check(pc, js / "catalog.schema.json")
    _jsonschema_check(rc, jsr / "catalog.schema.json")
    for pid, card in problems.items():
        _jsonschema_check(card, js / "problem.schema.json")
    for rid, card in recipes.items():
        _jsonschema_check(card, jsr / "recipe.schema.json")
    _jsonschema_check(_load(ROOT / "templates/problem/problem.yaml"), js / "problem.schema.json")
    _jsonschema_check(_load(ROOT / "templates/recipe/recipe.yaml"), jsr / "recipe.schema.json")


def test_seed_statuses_are_truthful_and_links_are_consistent():
    pc, rc, problems, recipes = _real_cards()
    assert {p["status"] for p in problems.values()} == {"draft"}
    assert {r["status"] for r in recipes.values()} == {"draft", "proposed", "diagnostic_only"}
    assert all(p["license"] == "CC-BY-4.0" and p["reviewed_by"] == [] for p in problems.values())
    assert all(r["license"] == "CC-BY-4.0" and r["reviewed_by"] == [] for r in recipes.values())
    assert pc["default_license"] == "CC-BY-4.0" and rc["default_license"] == "CC-BY-4.0"
    assert "verified" not in {p["status"] for p in problems.values()}
    assert "verified" not in {r["status"] for r in recipes.values()}

    assert recipes["cyl-re100-2d-fluent-diagnostic"]["status"] == "diagnostic_only"
    ev = recipes["cyl-re100-2d-fluent-diagnostic"]["validation_evidence"]
    assert ev and ev[0]["kind"] == "case_record" and ev[0]["ref"] == "cylinder2d_re100"
    cases = _load(ROOT / "cases/catalog.yaml")
    case_status = {c["id"]: c["status"] for c in cases["cases"]}
    assert case_status["cylinder2d_re100"] == "diagnostic_only"
    assert problems["cylinder-re100-2d"]["related_cases"] == ["cylinder2d_re100"]
    assert "QU-2013-001" in problems["cylinder-re100-2d"]["related_evidence"]
    assert problems["suboff-added-mass-3d"]["related_cases"] == ["added_mass_3d"]
    assert problems["suboff-added-mass-3d"]["related_evidence"] == []
    assert problems["finite-wing-naca0012-3d"]["related_cases"] == []
    assert "PANDI-MITTAL-2023-005" in problems["finite-wing-naca0012-3d"]["related_evidence"]
    assert problems["simple-test-geometry-generation"]["related_evidence"] == []
    assert problems["simple-test-geometry-generation"]["related_cases"] == []
    assert recipes["test-geometry-procedural-generation"]["status"] == "draft"
    assert recipes["test-geometry-procedural-generation"]["validation_evidence"] == []
    assert recipes["test-geometry-procedural-generation"]["related_evidence"] == []
    assert "test-geometry-procedural-generation" in problems["simple-test-geometry-generation"]["related_recipes"]
    assert "simple-test-geometry-generation" in recipes["test-geometry-procedural-generation"]["problem_ids"]
    # 2D NACA 0012 internal workflow: draft problem + diagnostic_only recipe
    # backed by external NASA TMR EV references and an internal (non-validation) run.
    naca_problem = problems["naca0012-2d-re6m-rans-benchmark"]
    naca_recipe = recipes["naca0012-2d-re6m-sst-workflow"]
    assert naca_problem["status"] == "draft"
    assert naca_recipe["status"] == "diagnostic_only"
    assert naca_recipe["reviewed_by"] == [] and naca_recipe["reviewed_at"] is None
    assert naca_recipe["problem_ids"] == ["naca0012-2d-re6m-rans-benchmark"]
    assert naca_problem["related_recipes"] == ["naca0012-2d-re6m-sst-workflow"]
    assert "NASA-TMR-NACA0012-2D-001" in naca_problem["related_evidence"]
    assert "NASA-TMR-NACA0012-2D-004" in naca_recipe["related_evidence"]
    assert any(
        item.get("kind") == "literature_evidence"
        and item.get("ref") == "NASA-TMR-NACA0012-2D-002"
        for item in naca_recipe["validation_evidence"]
    )
    assert any(
        item.get("kind") == "reasoning"
        for item in naca_recipe["validation_evidence"]
    )
    # 3D thin-span cylinder mesh tuning: internal-only diagnostic recipe; the
    # polyhedral Equivolume Skewness must be recorded as N/A, never as 0/pass.
    cyl_problem = problems["cylinder3d-thin-span-mesh-quality"]
    cyl_recipe = recipes["cylinder3d-polyhexcore-watertight-workflow"]
    assert cyl_problem["status"] == "draft"
    assert cyl_recipe["status"] == "diagnostic_only"
    assert cyl_recipe["reviewed_by"] == [] and cyl_recipe["reviewed_at"] is None
    assert cyl_recipe["problem_ids"] == ["cylinder3d-thin-span-mesh-quality"]
    assert cyl_problem["related_recipes"] == ["cylinder3d-polyhexcore-watertight-workflow"]
    assert cyl_problem["related_evidence"] == [] and cyl_recipe["related_evidence"] == []
    assert cyl_recipe["validation_evidence"] and cyl_recipe["validation_evidence"][0]["kind"] == "reasoning"
    cyl_text = json.dumps(cyl_recipe, ensure_ascii=False)
    assert "Equivolume Skewness" in cyl_text and "N/A" in cyl_text
    assert "77,810" in cyl_text and "0.563112" in cyl_text
    for pid, p in problems.items():
        assert p["related_recipes"], pid
        for rid in p["related_recipes"]:
            assert pid in recipes[rid]["problem_ids"]
    for rid, r in recipes.items():
        for pid in r["problem_ids"]:
            assert rid in problems[pid]["related_recipes"]
    # Catalog <-> card parity.
    for entry in pc["problems"]:
        assert entry["status_label"] == PL.PROBLEM_STATUS_LABELS[entry["status"]]
    for entry in rc["recipes"]:
        assert entry["status_label"] == PL.RECIPE_STATUS_LABELS[entry["status"]]


def test_templates_validate_and_bad_template_fields_are_rejected():
    p = _load(ROOT / "templates/problem/problem.yaml")
    r = _load(ROOT / "templates/recipe/recipe.yaml")
    assert PL.validate_problem_card(p) == []
    assert PL.validate_recipe_card(r) == []
    bad = dict(p)
    bad["id"] = "BAD ID"
    bad["license"] = "MIT"
    errs = PL.validate_problem_card(bad)
    _assert_errors(errs, "id must match")
    _assert_errors(errs, "license must be one of")
    assert PL.validate_problem_card(dict(p, license="GPL-3.0-or-later")) == []
    bad_r = dict(r)
    bad_r["problem_ids"] = []
    bad_r["approach_type"] = "magic"
    errs = PL.validate_recipe_card(bad_r)
    _assert_errors(errs, "problem_ids must not be empty")
    _assert_errors(errs, "approach_type must be one of")


def test_unverified_contributions_cannot_be_marked_verified():
    p = _load(ROOT / "templates/problem/problem.yaml")
    r = _load(ROOT / "templates/recipe/recipe.yaml")

    # Recipe: verified requires reviewed_by/at plus qualifying evidence.
    bad = dict(r, status="verified", problem_ids=["demo-problem"],
               reviewed_by=["@reviewer"], reviewed_at="2026-12-21", validation_evidence=[])
    errs = PL.validate_recipe_card(bad)
    _assert_errors(errs, "qualifying evidence")

    lit_only = dict(bad, validation_evidence=[
        {"kind": "literature_evidence", "ref": "EV-OK-001", "note": "external only"},
        {"kind": "reasoning", "ref": "-", "note": "my inference"},
    ])
    errs = PL.validate_recipe_card(lit_only, evidence_ids={"EV-OK-001"})
    _assert_errors(errs, "qualifying evidence")

    # diagnostic_only case cannot qualify a verified recipe.
    diag = dict(bad, validation_evidence=[
        {"kind": "case_record", "ref": "diag_case", "note": "unconverged run"},
    ])
    errs = PL.validate_recipe_card(diag, case_status={"diag_case": "diagnostic_only"})
    _assert_errors(errs, "qualifying evidence")

    no_review = dict(bad, reviewed_by=[], reviewed_at=None, validation_evidence=[
        {"kind": "case_record", "ref": "good_case", "note": "verified case"},
    ])
    errs = PL.validate_recipe_card(no_review, case_status={"good_case": "verified"})
    _assert_errors(errs, "requires non-empty reviewed_by")

    ok = dict(bad, validation_evidence=[
        {"kind": "case_record", "ref": "good_case", "note": "verified case"},
    ])
    assert PL.validate_recipe_card(ok, case_status={"good_case": "verified"}) == []

    # Snapshot/result/report evidence must be a real existing public file.
    snap = dict(bad, validation_evidence=[
        {"kind": "snapshot", "ref": "cases/evidence/snap.json", "note": "frozen"},
    ])
    with tempfile.TemporaryDirectory(prefix="cfd_prob_snap_") as td:
        tmp = Path(td)
        errs = PL.validate_recipe_card(snap, root=tmp)
        _assert_errors(errs, "does not exist")
        target = tmp / "cases/evidence/snap.json"
        target.parent.mkdir(parents=True)
        target.write_text("{}", encoding="utf-8")
        assert PL.validate_recipe_card(snap, root=tmp) == []
        bad_path = dict(bad, validation_evidence=[
            {"kind": "snapshot", "ref": "data/runs/secret.json", "note": "private run"},
        ])
        errs = PL.validate_recipe_card(bad_path, root=tmp)
        _assert_errors(errs, "must live under")

    # Problem: reviewed needs reviewer/date; verified also needs a verified recipe.
    bad_p = dict(p, status="reviewed", reviewed_by=[], reviewed_at=None)
    _assert_errors(PL.validate_problem_card(bad_p), "requires non-empty reviewed_by")
    reviewed = dict(p, status="verified", reviewed_by=["@reviewer"],
                    reviewed_at="2026-12-21", related_recipes=["r1"])
    errs = PL.validate_problem_card(reviewed, recipe_status={"r1": "draft"})
    _assert_errors(errs, "requires a related recipe whose status is 'verified'")
    assert PL.validate_problem_card(reviewed, recipe_status={"r1": "verified"}) == []

    # diagnostic_only recipe must actually point at an evidence entry.
    diag_r = dict(r, status="diagnostic_only", problem_ids=["demo-problem"],
                  validation_evidence=[])
    _assert_errors(PL.validate_recipe_card(diag_r), "diagnostic_only requires at least one")


def test_dangling_references_are_rejected():
    p = _load(ROOT / "templates/problem/problem.yaml")
    r = _load(ROOT / "templates/recipe/recipe.yaml")
    errs = PL.validate_problem_card(
        dict(p, related_evidence=["EV-FAKE"], related_cases=["fake_case"],
             related_recipes=["fake_recipe"]),
        evidence_ids={"EV-OK-001"}, case_status={"real_case": "verified"},
        recipe_status={"real_recipe": "draft"},
    )
    for needle in ("EV-FAKE", "fake_case", "fake_recipe"):
        _assert_errors(errs, needle)
    errs = PL.validate_recipe_card(
        dict(r, problem_ids=["fake_problem"], related_evidence=["EV-FAKE"],
             related_cases=["fake_case"], validation_evidence=[
                 {"kind": "case_record", "ref": "fake_case", "note": "x"},
                 {"kind": "literature_evidence", "ref": "EV-FAKE", "note": "x"},
             ]),
        evidence_ids={"EV-OK-001"}, case_status={"real_case": "verified"},
        problem_ids_known={"real_problem"},
    )
    for needle in ("fake_problem", "EV-FAKE", "fake_case"):
        _assert_errors(errs, needle)


def _copy_real_repo(tmp: Path) -> None:
    for rel in ("knowledge/problems", "knowledge/recipes", "knowledge/evidence", "cases"):
        shutil.copytree(ROOT / rel, tmp / rel)


def test_temp_library_catalog_mutations_and_bidirectional_links():
    with tempfile.TemporaryDirectory(prefix="cfd_prob_lib_") as td:
        tmp = Path(td)
        _copy_real_repo(tmp)
        assert PL.validate_library(tmp)["ok"], PL.validate_library(tmp)["errors"]

        pcat = tmp / "knowledge/problems/catalog.yaml"
        data = _load(pcat)
        data["problems"][0]["summary"] += " drift"
        _dump(pcat, data)
        _assert_errors(PL.validate_library(tmp)["errors"], "catalog summary does not match card")
        data = _load(pcat)
        data["problems"][0]["status_label"] = "已验证（至少一个关联配方已验收）"
        _dump(pcat, data)
        _assert_errors(PL.validate_library(tmp)["errors"], "status_label must be")
    with tempfile.TemporaryDirectory(prefix="cfd_prob_lib2_") as td:
        tmp = Path(td)
        _copy_real_repo(tmp)
        # Remove one backlink from a seed problem card -> bidirectional error.
        pp = tmp / "knowledge/problems/cards/suboff-added-mass-3d.yaml"
        card = _load(pp)
        card["related_recipes"] = card["related_recipes"][:1]
        _dump(pp, card)
        errs = PL.validate_library(tmp)["errors"]
        assert errs and any("does not list recipe in related_recipes" in e for e in errs), errs
    with tempfile.TemporaryDirectory(prefix="cfd_prob_lib3_") as td:
        tmp = Path(td)
        _copy_real_repo(tmp)
        pcat = tmp / "knowledge/problems/catalog.yaml"
        data = _load(pcat)
        data["problems"].append(dict(data["problems"][0]))
        _dump(pcat, data)
        _assert_errors(PL.validate_library(tmp)["errors"], "duplicate id")
    with tempfile.TemporaryDirectory(prefix="cfd_prob_lib4_") as td:
        tmp = Path(td)
        _copy_real_repo(tmp)
        _write(tmp / "knowledge/problems/cards/orphan-problem.yaml", "id: orphan-problem\n")
        _write(tmp / "knowledge/recipes/cards/orphan-recipe.yaml", "id: orphan-recipe\n")
        errs = PL.validate_library(tmp)["errors"]
        _assert_errors(errs, "problem card file is not registered in catalog: knowledge/problems/cards/orphan-problem.yaml")
        _assert_errors(errs, "recipe card file is not registered in catalog: knowledge/recipes/cards/orphan-recipe.yaml")


def test_ci_public_scan_catches_private_paths_credentials_binaries_and_broken_links():
    with tempfile.TemporaryDirectory(prefix="cfd_prob_ci_") as td:
        tmp = Path(td)
        for rel in ("knowledge/problems", "knowledge/recipes", "templates/problem", "templates/recipe"):
            (tmp / rel).mkdir(parents=True)
        _write(tmp / "knowledge/problems/README.md",
               "# ok\n[good](README.md) [web](https://example.org)\n`inline code is ignored`\n")
        _write(tmp / "knowledge/recipes/README.md", "# recipes\n")
        _write(tmp / "templates/problem/README.md", "# p\n")
        _write(tmp / "templates/recipe/README.md", "# r\n")
        _write(tmp / "CONTRIBUTING.md", "# contribute\n")
        _write(tmp / "docs/贡献指南_问题与解法.md", "# guide\n")
        assert PL.scan_public_files(tmp) == []

        _write(tmp / "knowledge/problems/README.md",
               "# bad\n[missing](missing-card.yaml)\n[escape](../../../outside.md)\n"
               "path: E:\\workspace\\secret.txt\n"
               "credential: api_key = \"abcdefghijklmnopqrstuvwx\"\n"
               "token: ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789\n")
        (tmp / "knowledge/recipes/card.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8)
        (tmp / "knowledge/problems/big.yaml").write_bytes(b"a" * (600 * 1024))
        _write(tmp / "templates/recipe/note.md", "旧词：" + "军" + "软" + "\n")
        errs = PL.scan_public_files(tmp)
        for needle in ("broken local markdown link", "escapes repository", "windows absolute path",
                       "credential assignment", "github token", "binary/archive",
                       "file too large", "internal legacy term"):
            _assert_errors(errs, needle)
        # Relative links outside are not allowed; inline code is ignored by the link scanner.
        assert PL._markdown_links("`[x](missing.md)` [ok](README.md)") == ["README.md"]


def test_issue_forms_pr_template_and_ci_workflow_exist_and_parse():
    base = ROOT / ".github"
    forms = ["problem.yml", "recipe.yml", "benchmark.yml", "bug.yml", "feature.yml"]
    allowed_types = {"markdown", "input", "textarea", "dropdown", "checkboxes"}
    for name in forms:
        form = _load(base / "ISSUE_TEMPLATE" / name)
        assert isinstance(form.get("name"), str) and form["name"].strip(), name
        assert isinstance(form.get("description"), str) and form["description"].strip(), name
        assert isinstance(form.get("title"), str) and form["title"].strip(), name
        assert isinstance(form.get("labels"), list) and form["labels"], name
        body = form.get("body")
        assert isinstance(body, list) and len(body) >= 4, name
        for item in body:
            assert isinstance(item, dict) and item.get("type") in allowed_types, (name, item)
            assert isinstance(item.get("attributes"), dict), (name, item)
            if item["type"] != "markdown":
                assert isinstance(item.get("id"), str) and item["id"].strip(), (name, item)
        assert any(item["type"] == "checkboxes" for item in body), name
    cfg = _load(base / "ISSUE_TEMPLATE/config.yml")
    assert cfg["blank_issues_enabled"] is False
    pr = (base / "pull_request_template.md").read_text(encoding="utf-8")
    assert "Signed-off-by" in pr and "verified" in pr and "validate_problem_library.py" in pr
    workflow_path = base / "workflows/validate-problem-library.yml"
    assert workflow_path.is_file()
    assert not (base / "workflows/validate-problem-library.yml.draft").exists()
    workflow_text = workflow_path.read_text(encoding="utf-8")
    assert "PINNED-COMMIT-SHA" not in workflow_text
    workflow = _load(workflow_path)
    # PyYAML (YAML 1.1) parses the unquoted "on" key as boolean True.
    triggers = workflow.get("on", workflow.get(True))
    assert isinstance(triggers, dict), workflow
    for event in ("pull_request", "push"):
        paths = triggers[event]["paths"]
        for required in (
            "knowledge/problems/**",
            "knowledge/recipes/**",
            "knowledge/REVIEW_CHECKLIST.md",
            "docs/快速开始_贡献问题与配方.md",
            "docs/贡献指南_问题与解法.md",
            "CONTRIBUTING.md",
            ".github/ISSUE_TEMPLATE/**",
            "templates/**",
            "cfdautopipe/problem_library.py",
            "scripts/validate_problem_library.py",
            "tests/test_problem_library.py",
            ".github/requirements-problem-library.lock.txt",
        ):
            assert required in paths, (event, required)
    assert triggers["push"]["branches"] == ["main"]
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["offline-validate"]
    assert job["runs-on"] == "ubuntu-latest"
    steps = job["steps"]
    uses = [step["uses"] for step in steps if "uses" in step]
    assert len(uses) == 2, uses
    for use in uses:
        action, ref = use.rsplit("@", 1)
        assert action in ("actions/checkout", "actions/setup-python"), use
        assert re.fullmatch(r"[0-9a-f]{40}", ref), use
    checkout = next(step for step in steps if step.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"]["persist-credentials"] is False
    setup = next(step for step in steps if step.get("uses", "").startswith("actions/setup-python@"))
    assert setup["with"]["python-version"] == "3.11"
    run_commands = "\n".join(step.get("run", "") for step in steps)
    assert "validate_problem_library.py --ci --json" in run_commands
    assert "tests/test_problem_library.py" in run_commands
    assert ".github/requirements-problem-library.lock.txt" in run_commands
    lock_text = (base / "requirements-problem-library.lock.txt").read_text(encoding="utf-8")
    assert "PyYAML==" in lock_text and "--hash=sha256:" in lock_text
    assert not any(line.startswith("jsonschema") for line in lock_text.splitlines())
    assert (ROOT / "CONTRIBUTING.md").is_file()
    assert (ROOT / "docs/贡献指南_问题与解法.md").is_file()


def test_validator_cli_returns_zero_for_real_repo_and_two_for_bad_root():
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = PL.main(["--root", str(ROOT), "--ci", "--json"])
    assert rc == 0
    report = json.loads(out.getvalue())
    assert report["ok"] and report["ci_ok"] and report["templates_ok"]
    with tempfile.TemporaryDirectory(prefix="cfd_prob_bad_") as td:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            rc = PL.main(["--root", td])
        assert rc == 2 and "INVALID" in err.getvalue()


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"all problem library tests passed ({len(fns)})")
