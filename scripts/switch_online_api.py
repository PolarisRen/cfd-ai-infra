#!/usr/bin/env python3
"""Switch the repo-local online API target without touching core or DSH.

This is a stdlib-only configuration helper for an *external* assistant host.
It never calls the network, never imports an LLM SDK, and never prints a key.

Resolution precedence:
  provider/model/base_url/api_key_env:
      CFDAUTOPIPE_ONLINE_* environment variable > private JSON config
  api_key:
      CFDAUTOPIPE_ONLINE_API_KEY > env var named by api_key_env >
      literal "api_key" in the private JSON config (discouraged fallback)

The default private config is ``projects/online_api.json`` (gitignored).
Literal keys may only be stored there or under the gitignored ``data/`` tree.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "projects" / "online_api.json"
LEGACY_SETTINGS = ROOT / "projects" / "settings.json"
ENV_PREFIX = "CFDAUTOPIPE_ONLINE_"
ENV_CONFIG = ENV_PREFIX + "CONFIG"
SCHEMA_VERSION = 1
ENV_TO_FIELD = {
    "provider": ENV_PREFIX + "PROVIDER",
    "model": ENV_PREFIX + "MODEL",
    "base_url": ENV_PREFIX + "BASE_URL",
    "api_key": ENV_PREFIX + "API_KEY",
    "api_key_env": ENV_PREFIX + "API_KEY_ENV",
}
ROUTING_FIELDS = ("provider", "model", "base_url", "api_key_env")
TARGET_FIELDS = ("provider", "model", "base_url", "api_key_env", "api_key")
TARGET_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$")
ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
PROVIDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}$")
SECRET_QUERY_RE = re.compile(
    r"(?i)(key|token|secret|password|passwd|auth|signature|sig|credential)"
)


class ConfigError(ValueError):
    """User-facing configuration error; never includes secret values."""


def _validate_field(field: str, value: object) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{field} must be a string")
    text = value.strip()
    if not text:
        raise ConfigError(f"{field} must not be empty")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ConfigError(f"{field} must not contain control characters")
    if len(text) > 4096:
        raise ConfigError(f"{field} is too long")
    if field == "provider" and not PROVIDER_RE.fullmatch(text):
        raise ConfigError("provider must match [A-Za-z0-9][A-Za-z0-9_.-]*")
    if field == "model" and len(text) > 256:
        raise ConfigError("model is too long")
    if field == "base_url":
        try:
            parts = urlsplit(text)
        except ValueError:
            raise ConfigError("base_url is not a valid URL") from None
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ConfigError("base_url must be an http(s) URL with a host")
    if field == "api_key_env" and not ENV_NAME_RE.fullmatch(text):
        raise ConfigError("api_key_env must be an environment variable name")
    if field == "api_key" and len(text) > 8192:
        raise ConfigError("api_key is too long")
    return text


def safe_url(url: str | None) -> str | None:
    """Return a display-safe URL: no userinfo, fragments, or secret queries."""
    if not url:
        return None
    try:
        parts = urlsplit(url)
        netloc = parts.netloc.rsplit("@", 1)[-1]
        query = urlencode(
            [
                (k, "<REDACTED>" if SECRET_QUERY_RE.search(k) else v)
                for k, v in parse_qsl(parts.query, keep_blank_values=True)
            ]
        )
        return urlunsplit((parts.scheme, netloc, parts.path, query, ""))
    except ValueError:
        return "<invalid-url>"


def config_path(args: argparse.Namespace | None = None) -> Path:
    explicit = getattr(args, "config", None) if args is not None else None
    if explicit:
        return Path(explicit).expanduser()
    env_value = os.environ.get(ENV_CONFIG, "").strip()
    if env_value:
        return Path(env_value).expanduser()
    return DEFAULT_CONFIG


def _normalize_targets(raw: object, *, where: str) -> dict:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}.targets must be an object")
    out: dict[str, dict] = {}
    for name, target in raw.items():
        if not isinstance(name, str) or not TARGET_NAME_RE.fullmatch(name):
            raise ConfigError(f"{where}.targets has an invalid target name")
        if not isinstance(target, dict):
            raise ConfigError(f"target {name!r} must be an object")
        clean: dict[str, str] = {}
        for field in TARGET_FIELDS:
            if field in target and target[field] not in (None, ""):
                clean[field] = _validate_field(field, target[field])
        out[name] = clean
    return out


def load_config(path: Path) -> dict:
    if not path.exists():
        return {"schema_version": SCHEMA_VERSION, "targets": {}}
    if not path.is_file():
        raise ConfigError("private config path is not a file")
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"private config is not valid JSON (line {exc.lineno}, column {exc.colno})"
        ) from None
    except OSError as exc:
        raise ConfigError(
            f"cannot read private config ({exc.strerror or 'I/O error'})"
        ) from None
    if not isinstance(data, dict):
        raise ConfigError("private config must be a JSON object")
    data.setdefault("schema_version", SCHEMA_VERSION)
    data["targets"] = _normalize_targets(data.get("targets"), where="config")
    for field in ROUTING_FIELDS:
        if data.get(field) not in (None, ""):
            data[field] = _validate_field(field, data[field])
    if data.get("api_key") not in (None, ""):
        data["api_key"] = _validate_field("api_key", data["api_key"])
    return data


def _is_ignored_private_location(path: Path) -> bool:
    try:
        rel = path.resolve().relative_to(ROOT)
    except ValueError:
        return True  # outside the repo (e.g. a user's home/temp dir)
    return bool(rel.parts) and rel.parts[0] in ("projects", "data")


def save_config(path: Path, data: dict) -> None:
    if path.resolve() == LEGACY_SETTINGS.resolve():
        raise ConfigError(
            "refusing to modify legacy projects/settings.json; use projects/online_api.json"
        )
    payload: dict = {"schema_version": SCHEMA_VERSION}
    for field in ("provider", "model", "base_url", "api_key_env", "api_key"):
        value = data.get(field)
        if value not in (None, ""):
            payload[field] = _validate_field(field, value)
    payload["targets"] = _normalize_targets(data.get("targets"), where="config")
    has_literal_key = "api_key" in payload or any(
        "api_key" in target for target in payload["targets"].values()
    )
    if has_literal_key and not _is_ignored_private_location(path):
        raise ConfigError(
            "refusing to store literal api_key outside gitignored projects/ or data/"
        )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
        )
    except OSError as exc:
        raise ConfigError(
            f"cannot prepare private config directory ({exc.strerror or 'I/O error'})"
        ) from None
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        try:
            os.chmod(tmp_name, 0o600)
        except OSError:
            pass
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def resolve_effective(data: dict) -> dict:
    fields: dict[str, str | None] = {}
    sources: dict[str, str] = {}
    for field in ROUTING_FIELDS:
        env_value = os.environ.get(ENV_TO_FIELD[field], "").strip()
        if env_value:
            value = _validate_field(field, env_value)
            fields[field] = value
            sources[field] = "env:" + ENV_TO_FIELD[field]
        else:
            raw = data.get(field)
            if isinstance(raw, str) and raw.strip():
                fields[field] = raw.strip()
                sources[field] = "config"
            else:
                fields[field] = None
                sources[field] = "missing"

    direct_key = os.environ.get(ENV_TO_FIELD["api_key"], "").strip()
    key_env_name = fields.get("api_key_env") or ""
    key_value: str | None = None
    key_source = "missing"
    if direct_key:
        key_value = direct_key
        key_source = "env:" + ENV_TO_FIELD["api_key"]
    elif (
        key_env_name
        and ENV_NAME_RE.fullmatch(key_env_name)
        and os.environ.get(key_env_name, "").strip()
    ):
        key_value = os.environ[key_env_name].strip()
        key_source = "env:" + key_env_name
    else:
        literal = data.get("api_key")
        if isinstance(literal, str) and literal.strip():
            key_value = literal.strip()
            key_source = "config_file"
    return {
        "fields": fields,
        "sources": sources,
        "api_key": key_value,
        "api_key_present": bool(key_value),
        "api_key_source": key_source,
        "api_key_env": key_env_name or None,
    }


def public_status(path: Path, data: dict) -> dict:
    eff = resolve_effective(data)
    fields = eff["fields"]
    return {
        "config_path": str(path),
        "config_exists": path.exists(),
        "provider": fields.get("provider"),
        "model": fields.get("model"),
        "base_url": safe_url(fields.get("base_url")),
        "api_key_env": eff["api_key_env"],
        "api_key_configured": eff["api_key_present"],
        "api_key_source": eff["api_key_source"],
        "sources": eff["sources"],
        "targets": sorted((data.get("targets") or {}).keys()),
        "network_tested": False,
    }


def _status_text(status: dict) -> str:
    key_text = (
        f"configured (source: {status['api_key_source']})"
        if status["api_key_configured"]
        else "missing (set CFDAUTOPIPE_ONLINE_API_KEY, the key env var, or a literal key in the ignored private config)"
    )
    lines = [
        f"Config    : {status['config_path']} ({'exists' if status['config_exists'] else 'not found'})",
        f"Provider  : {status['provider'] or '<missing>'} [{status['sources'].get('provider', 'missing')}]",
        f"Model     : {status['model'] or '<missing>'} [{status['sources'].get('model', 'missing')}]",
        f"Base URL  : {status['base_url'] or '<missing>'} [{status['sources'].get('base_url', 'missing')}]",
        f"API key   : {key_text}",
        f"Key env   : {status['api_key_env'] or '<none>'}",
        f"Targets   : {', '.join(status['targets']) or '<none>'}",
        "Network   : not tested by this helper",
    ]
    return "\n".join(lines)


def _target_text(name: str, target: dict) -> str:
    return (
        f"{name}: provider={target.get('provider', '<missing>')} "
        f"model={target.get('model', '<missing>')} "
        f"base_url={safe_url(target.get('base_url')) or '<missing>'} "
        f"api_key_env={target.get('api_key_env') or '<none>'} "
        f"api_key={'set' if target.get('api_key') else 'not set'}"
    )


def cmd_status(args: argparse.Namespace) -> int:
    path = config_path(args)
    status = public_status(path, load_config(path))
    if args.as_json:
        print(json.dumps(status, ensure_ascii=False, indent=2))
    else:
        print(_status_text(status))
    return 0


def cmd_set(args: argparse.Namespace) -> int:
    updates = {}
    for field in ROUTING_FIELDS:
        value = getattr(args, field)
        if value is not None:
            updates[field] = _validate_field(field, value)
    if not updates:
        raise ConfigError(
            "set requires at least one of --provider, --model, --base-url, --api-key-env"
        )
    path = config_path(args)
    data = load_config(path)
    target_changed = (
        ("provider" in updates and updates["provider"] != data.get("provider"))
        or ("base_url" in updates and updates["base_url"] != data.get("base_url"))
    )
    warnings: list[str] = []
    if target_changed and data.pop("api_key", None) is not None:
        warnings.append(
            "literal api_key removed because provider/base_url changed; "
            "provide it via env or re-add it to the ignored private config"
        )
    data.update(updates)
    save_config(path, data)
    for field in updates:
        if os.environ.get(ENV_TO_FIELD[field], "").strip():
            warnings.append(
                f"{ENV_TO_FIELD[field]} is set and overrides config field {field}"
            )
    for warning in warnings:
        print("warning: " + warning, file=sys.stderr)
    print(_status_text(public_status(path, load_config(path))))
    return 0


def cmd_use(args: argparse.Namespace) -> int:
    path = config_path(args)
    data = load_config(path)
    targets = data.get("targets") or {}
    if args.name not in targets:
        available = ", ".join(sorted(targets)) or "(none)"
        raise ConfigError(
            f"unknown target {args.name!r}; available targets: {available}"
        )
    target = targets[args.name]
    for required in ("provider", "model"):
        if not target.get(required):
            raise ConfigError(f"target {args.name!r} is missing {required}")
    new_data: dict = {"schema_version": SCHEMA_VERSION, "targets": targets}
    for field in TARGET_FIELDS:
        if target.get(field) not in (None, ""):
            new_data[field] = _validate_field(field, target[field])
    save_config(path, new_data)
    print(_status_text(public_status(path, load_config(path))))
    return 0


def cmd_target_set(args: argparse.Namespace) -> int:
    if not TARGET_NAME_RE.fullmatch(args.name):
        raise ConfigError("target name must match [A-Za-z0-9][A-Za-z0-9_.-]*")
    updates = {}
    for field in ROUTING_FIELDS:
        value = getattr(args, field)
        if value is not None:
            updates[field] = _validate_field(field, value)
    path = config_path(args)
    data = load_config(path)
    targets = data.get("targets") or {}
    current = dict(targets.get(args.name) or {})
    if not updates:
        raise ConfigError("target-set requires at least one field update")
    if not current and not all(updates.get(f) for f in ("provider", "model")):
        raise ConfigError("new target requires --provider and --model")
    target_changed = (
        ("provider" in updates and updates["provider"] != current.get("provider"))
        or ("base_url" in updates and updates["base_url"] != current.get("base_url"))
    )
    if target_changed:
        current.pop("api_key", None)
    current.update(updates)
    targets[args.name] = current
    data["targets"] = targets
    save_config(path, data)
    print(_target_text(args.name, current))
    return 0


def cmd_targets(args: argparse.Namespace) -> int:
    path = config_path(args)
    data = load_config(path)
    targets = data.get("targets") or {}
    if args.as_json:
        safe = {}
        for name, target in sorted(targets.items()):
            safe[name] = {
                "provider": target.get("provider"),
                "model": target.get("model"),
                "base_url": safe_url(target.get("base_url")),
                "api_key_env": target.get("api_key_env"),
                "api_key_configured": bool(target.get("api_key")),
            }
        print(json.dumps(safe, ensure_ascii=False, indent=2))
    elif not targets:
        print("No targets configured.")
    else:
        for name, target in sorted(targets.items()):
            print(_target_text(name, target))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    path = config_path(args)
    data = load_config(path)
    status = public_status(path, data)
    effective = resolve_effective(data)
    missing = [
        field
        for field in ("provider", "model", "base_url")
        if not effective["fields"].get(field)
    ]
    if not effective["api_key_present"]:
        missing.append("api_key")
    result = {
        "ok": not missing,
        "missing": missing,
        "network_tested": False,
    }
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif missing:
        print("MISSING (local config check only; no network): " + ", ".join(missing))
    else:
        print(
            "OK (local config check only; no network): "
            f"{status['provider']} / {status['model']} @ {status['base_url']} "
            f"[api_key source: {status['api_key_source']}]"
        )
    return 0 if not missing else 2


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--config",
        metavar="PATH",
        help=(
            "private config path (default: CFDAUTOPIPE_ONLINE_CONFIG or "
            "projects/online_api.json)"
        ),
    )
    parser = argparse.ArgumentParser(
        description=(
            "Inspect or switch the repo-local online API target. "
            "No network calls; keys are never printed."
        )
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("status", parents=[common], help="show masked effective config")
    p.add_argument("--json", action="store_true", dest="as_json")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("check", parents=[common], help="check local completeness; no network")
    p.add_argument("--json", action="store_true", dest="as_json")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("set", parents=[common], help="update active routing fields")
    p.add_argument("--provider")
    p.add_argument("--model")
    p.add_argument("--base-url", dest="base_url")
    p.add_argument("--api-key-env", dest="api_key_env")
    p.set_defaults(func=cmd_set)

    p = sub.add_parser("use", parents=[common], help="switch active fields to a saved target")
    p.add_argument("name")
    p.set_defaults(func=cmd_use)

    p = sub.add_parser("targets", parents=[common], help="list saved targets (masked)")
    p.add_argument("--json", action="store_true", dest="as_json")
    p.set_defaults(func=cmd_targets)

    p = sub.add_parser("target-set", parents=[common], help="create/update a named target")
    p.add_argument("name")
    p.add_argument("--provider")
    p.add_argument("--model")
    p.add_argument("--base-url", dest="base_url")
    p.add_argument("--api-key-env", dest="api_key_env")
    p.set_defaults(func=cmd_target_set)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: {exc.strerror or 'I/O error'}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
