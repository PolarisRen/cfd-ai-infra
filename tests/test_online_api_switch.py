"""Offline tests for the repo-local online API switch helper.

No network access and no real credentials are used. Run:
    python tests/test_online_api_switch.py
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "switch_online_api.py"

spec = importlib.util.spec_from_file_location("switch_online_api", SCRIPT)
switch = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(switch)

SECRETS = (
    "sk-env-secret-9f8e7d6c5b4a",
    "sk-old-config-secret-111",
    "sk-qwen-env-secret-222",
    "sk-literal-target-secret-333",
    "sk-subprocess-secret-444",
)


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith("CFDAUTOPIPE_ONLINE_")
        and k.upper() not in {"LHZ_API_KEY", "DEEPSEEK_API_KEY", "QWEN_TEST_KEY", "QWEN_KEY"}
    }
    env.update(extra or {})
    return env


def _run_cli(argv: list[str], env: dict[str, str] | None = None):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, _clean_env(env), clear=True):
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = switch.main(argv)
    return rc, out.getvalue(), err.getvalue()


def _assert_no_secret(text: str):
    for secret in SECRETS:
        assert secret not in text, "secret value leaked into output"


def test_env_only_resolution_is_masked():
    with tempfile.TemporaryDirectory() as td:
        cfg = Path(td) / "online_api.json"
        env = {
            "CFDAUTOPIPE_ONLINE_PROVIDER": "lhz",
            "CFDAUTOPIPE_ONLINE_MODEL": "qwen4-max",
            "CFDAUTOPIPE_ONLINE_BASE_URL": "https://gateway.example.invalid/v1",
            "CFDAUTOPIPE_ONLINE_API_KEY": SECRETS[0],
        }
        rc, out, err = _run_cli(["status", "--config", str(cfg), "--json"], env)
        assert rc == 0, err
        status = json.loads(out)
        assert status["provider"] == "lhz"
        assert status["model"] == "qwen4-max"
        assert status["base_url"] == "https://gateway.example.invalid/v1"
        assert status["api_key_configured"] is True
        assert status["api_key_source"] == "env:CFDAUTOPIPE_ONLINE_API_KEY"
        assert "api_key" not in status
        assert status["network_tested"] is False
        _assert_no_secret(out + err)
        assert not cfg.exists(), "status must not create a config file"

        rc, out, err = _run_cli(["status", "--config", str(cfg)], env)
        assert rc == 0
        assert "configured" in out and "lhz" in out and "qwen4-max" in out
        _assert_no_secret(out + err)


def test_named_target_switches_to_qwen4_and_env_key_resolves():
    with tempfile.TemporaryDirectory() as td:
        cfg = Path(td) / "online_api.json"
        cfg.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "provider": "deepseek",
                    "model": "deepseek-chat",
                    "base_url": "https://api.deepseek.com/v1",
                    "api_key_env": "DEEPSEEK_API_KEY",
                    "api_key": SECRETS[1],
                    "targets": {
                        "deepseek": {
                            "provider": "deepseek",
                            "model": "deepseek-chat",
                            "base_url": "https://api.deepseek.com/v1",
                            "api_key_env": "DEEPSEEK_API_KEY",
                        },
                        "qwen4": {
                            "provider": "lhz",
                            "model": "qwen4-max",
                            "base_url": "https://gateway.example.invalid/v1",
                            "api_key_env": "QWEN_TEST_KEY",
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        rc, out, err = _run_cli(["use", "qwen4", "--config", str(cfg)])
        assert rc == 0, err
        saved = json.loads(cfg.read_text(encoding="utf-8"))
        assert saved["provider"] == "lhz"
        assert saved["model"] == "qwen4-max"
        assert saved["base_url"] == "https://gateway.example.invalid/v1"
        assert saved["api_key_env"] == "QWEN_TEST_KEY"
        assert "api_key" not in saved, "target switch must not carry a stale literal key"
        _assert_no_secret(out + err)

        rc, out, err = _run_cli(["check", "--config", str(cfg), "--json"])
        assert rc == 2
        result = json.loads(out)
        assert result["ok"] is False and result["missing"] == ["api_key"]
        assert result["network_tested"] is False
        _assert_no_secret(out + err)

        rc, out, err = _run_cli(
            ["status", "--config", str(cfg), "--json"],
            {"QWEN_TEST_KEY": SECRETS[2]},
        )
        assert rc == 0
        status = json.loads(out)
        assert status["api_key_configured"] is True
        assert status["api_key_source"] == "env:QWEN_TEST_KEY"
        _assert_no_secret(out + err)

        rc, out, err = _run_cli(
            ["check", "--config", str(cfg), "--json"],
            {"QWEN_TEST_KEY": SECRETS[2]},
        )
        assert rc == 0
        assert json.loads(out)["ok"] is True
        _assert_no_secret(out + err)


def test_set_cli_updates_routing_clears_stale_key_and_warns_on_env_shadow():
    with tempfile.TemporaryDirectory() as td:
        cfg = Path(td) / "online_api.json"
        cfg.write_text(
            json.dumps(
                {
                    "provider": "deepseek",
                    "model": "deepseek-chat",
                    "base_url": "https://api.deepseek.com/v1",
                    "api_key": SECRETS[1],
                }
            ),
            encoding="utf-8",
        )
        rc, out, err = _run_cli(
            [
                "set",
                "--provider",
                "lhz",
                "--model",
                "qwen4-max",
                "--base-url",
                "https://gateway.example.invalid/v1",
                "--api-key-env",
                "LHZ_API_KEY",
                "--config",
                str(cfg),
            ]
        )
        assert rc == 0, err
        saved = json.loads(cfg.read_text(encoding="utf-8"))
        assert saved["provider"] == "lhz"
        assert saved["model"] == "qwen4-max"
        assert saved["api_key_env"] == "LHZ_API_KEY"
        assert "api_key" not in saved
        _assert_no_secret(out + err)

        rc, out, err = _run_cli(["set", "--config", str(cfg)])
        assert rc == 2
        assert "requires at least one" in err

        rc, out, err = _run_cli(
            ["set", "--model", "other-model", "--config", str(cfg)],
            {"CFDAUTOPIPE_ONLINE_MODEL": "qwen4-max"},
        )
        assert rc == 0
        assert "CFDAUTOPIPE_ONLINE_MODEL is set and overrides" in err
        saved = json.loads(cfg.read_text(encoding="utf-8"))
        assert saved["model"] == "other-model"

        rc, out, err = _run_cli(
            ["status", "--config", str(cfg), "--json"],
            {"CFDAUTOPIPE_ONLINE_MODEL": "qwen4-max"},
        )
        assert rc == 0
        status = json.loads(out)
        assert status["model"] == "qwen4-max"
        assert status["sources"]["model"] == "env:CFDAUTOPIPE_ONLINE_MODEL"
        _assert_no_secret(out + err)


def test_targets_listing_and_errors_do_not_echo_keys_or_bad_values():
    with tempfile.TemporaryDirectory() as td:
        cfg = Path(td) / "online_api.json"
        rc, out, err = _run_cli(
            [
                "target-set",
                "qwen4",
                "--provider",
                "lhz",
                "--model",
                "qwen4-max",
                "--base-url",
                "https://gateway.example.invalid/v1",
                "--api-key-env",
                "QWEN_KEY",
                "--config",
                str(cfg),
            ]
        )
        assert rc == 0, err
        data = json.loads(cfg.read_text(encoding="utf-8"))
        data["targets"]["qwen4"]["api_key"] = SECRETS[3]
        cfg.write_text(json.dumps(data), encoding="utf-8")

        rc, out, err = _run_cli(["targets", "--json", "--config", str(cfg)])
        assert rc == 0
        listed = json.loads(out)
        assert listed["qwen4"]["model"] == "qwen4-max"
        assert listed["qwen4"]["api_key_configured"] is True
        _assert_no_secret(out + err)

        rc, out, err = _run_cli(["status", "--config", str(cfg)])
        assert rc == 0
        _assert_no_secret(out + err)

        rc, out, err = _run_cli(["use", "unknown", "--config", str(cfg)])
        assert rc == 2 and "unknown target" in err

        rc, out, err = _run_cli(
            ["set", "--provider", "bad provider!", "--config", str(cfg)]
        )
        assert rc == 2
        assert "provider must match" in err
        _assert_no_secret(out + err)


def test_refuses_legacy_settings_and_literal_keys_in_tracked_paths():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        legacy = root / "projects" / "settings.json"
        with mock.patch.object(switch, "ROOT", root), mock.patch.object(
            switch, "LEGACY_SETTINGS", legacy
        ):
            try:
                switch.save_config(legacy, {"provider": "lhz", "model": "qwen4-max"})
            except switch.ConfigError as exc:
                assert "legacy" in str(exc)
            else:
                raise AssertionError("legacy settings.json must not be overwritten")

            tracked = root / "online_api.json"
            try:
                switch.save_config(
                    tracked, {"provider": "lhz", "model": "qwen4-max", "api_key": SECRETS[1]}
                )
            except switch.ConfigError as exc:
                assert "gitignored" in str(exc)
            else:
                raise AssertionError("literal key outside ignored tree must be refused")

            private = root / "projects" / "online_api.json"
            switch.save_config(
                private, {"provider": "lhz", "model": "qwen4-max", "api_key_env": "QWEN_TEST_KEY"}
            )
            assert json.loads(private.read_text(encoding="utf-8"))["provider"] == "lhz"


def test_safe_url_redacts_userinfo_and_secret_query():
    url = switch.safe_url(
        "https://user:pass@example.invalid/v1?api_key=SECRET&x=1#access_token=SECRET2"
    )
    assert url is not None
    for bad in ("user:pass", "SECRET", "access_token"):
        assert bad not in url
    assert "example.invalid/v1" in url and "x=1" in url


def test_subprocess_cli_is_masked_and_exits_cleanly():
    with tempfile.TemporaryDirectory() as td:
        cfg = Path(td) / "online_api.json"
        env = _clean_env(
            {
                "PYTHONIOENCODING": "utf-8",
                "CFDAUTOPIPE_ONLINE_PROVIDER": "lhz",
                "CFDAUTOPIPE_ONLINE_MODEL": "qwen4-max",
                "CFDAUTOPIPE_ONLINE_BASE_URL": "https://gateway.example.invalid/v1",
                "CFDAUTOPIPE_ONLINE_API_KEY": SECRETS[4],
            }
        )
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "status", "--config", str(cfg), "--json"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        assert proc.returncode == 0, proc.stderr
        status = json.loads(proc.stdout)
        assert status["model"] == "qwen4-max"
        assert status["api_key_configured"] is True
        _assert_no_secret(proc.stdout + proc.stderr)


if __name__ == "__main__":
    tests = [
        test_env_only_resolution_is_masked,
        test_named_target_switches_to_qwen4_and_env_key_resolves,
        test_set_cli_updates_routing_clears_stale_key_and_warns_on_env_shadow,
        test_targets_listing_and_errors_do_not_echo_keys_or_bad_values,
        test_refuses_legacy_settings_and_literal_keys_in_tracked_paths,
        test_safe_url_redacts_userinfo_and_secret_query,
        test_subprocess_cli_is_masked_and_exits_cleanly,
    ]
    for test in tests:
        test()
        print("ok ", test.__name__)
    print(f"all {len(tests)} online-api switch tests passed")
