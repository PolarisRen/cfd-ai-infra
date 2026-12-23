"""Offline, standard-library-only parser for STAR-CCM+ output/log text.

This module parses *text supplied by the caller* (for example a saved log or a
synthetic fixture).  It never launches STAR-CCM+, imports a solver package,
reads ``.sim`` binaries, or contacts a licence server.  All parsed numbers come
from the input text; absent or unrecognised fields stay ``None``/empty.

The default patterns target a small, practical subset of STAR-CCM+ 2306 log
shapes:

* version banner and out-of-baseline detection (``2306`` is the baseline);
* residual tables with an ``Iteration ...`` header and numeric rows;
* monitor/probe/report lines such as ``Monitor: name = value unit (iteration N)``;
* total force/moment lines and drag/lift coefficient lines;
* explicit convergence/non-convergence, timeout, licence and fatal errors.

Real log wording can differ by patch/build.  Pass ``patterns=...`` to override
individual named regexes (see :data:`DEFAULT_PATTERNS`).  Unknown non-empty
text returns ``status="unknown_format"`` with empty values (or raises when
``strict=True``); malformed declared data (bad numbers, wrong residual column
count, conflicting units) raises :class:`StarCCMParseError` instead of
inventing a value.
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Mapping, Optional, Pattern, Sequence, Tuple

SCHEMA_OUTPUT = "starccm.output.v1"
BASELINE_VERSION = "2306"

# Strict decimal/scientific number (also accepts Fortran-style D exponents).
_NUMBER_PATTERN = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][+-]?\d+)?"
_NUMBER_RE = re.compile(_NUMBER_PATTERN)
_INTEGER_RE = re.compile(r"[+-]?\d+")


DEFAULT_PATTERNS: Dict[str, Tuple[str, ...]] = {
    "version": (
        r"(?im)^\s*(?:Simcenter\s+)?STAR-CCM\+\s*"
        r"(?:version\s*[:=]?\s*)?v?"
        r"(?P<version>\d{2}\.?\d{2}(?:\.\d+)*)\b",
    ),
    "residual_header": (
        r"(?im)^\s*Iter(?:ation)?\s*(?:[,;]\s*|\s+)"
        r"(?P<columns>[^\r\n]*\b(?:Continuity|Residual|Momentum|Energy|"
        r"Tke|Sdr|Tdr|Temperature|Pressure)\b[^\r\n]*)$",
    ),
    "monitor": (
        rf"(?im)^\s*(?:\[\s*(?:Monitor|Probe|Report)\s*\]|"
        rf"(?:Monitor|Probe|Report))\s*[:=\-]?\s*"
        rf"(?P<name>[^\s:=][^:=]*?)\s*(?:=|:)\s*"
        rf"(?P<value>{_NUMBER_PATTERN})"
        rf"\s*(?P<unit>[^\s()]+)?"
        rf"(?:\s*\(?\s*iter(?:ation)?\s*[=:]?\s*"
        rf"(?P<iteration>\d+)\s*\)?)?\s*$",
    ),
    "total_force": (
        rf"(?i)^\s*(?:Total\s+)?Force(?:\s*\((?P<unit>[^)]+)\))?\s*[:=]\s*"
        rf"F_?x\s*=\s*(?P<fx>{_NUMBER_PATTERN})\s*[,;]?\s*"
        rf"F_?y\s*=\s*(?P<fy>{_NUMBER_PATTERN})\s*[,;]?\s*"
        rf"F_?z\s*=\s*(?P<fz>{_NUMBER_PATTERN})\s*$",
        rf"(?i)^\s*(?:Total\s+)?Force(?:\s*\((?P<unit>[^)]+)\))?\s*[:=]\s*"
        rf"\[\s*(?P<fx>{_NUMBER_PATTERN})\s*,\s*"
        rf"(?P<fy>{_NUMBER_PATTERN})\s*,\s*"
        rf"(?P<fz>{_NUMBER_PATTERN})\s*\]\s*$",
    ),
    "total_moment": (
        rf"(?i)^\s*(?:Total\s+)?Moment(?:\s*\((?P<unit>[^)]+)\))?\s*[:=]\s*"
        rf"M_?x\s*=\s*(?P<mx>{_NUMBER_PATTERN})\s*[,;]?\s*"
        rf"M_?y\s*=\s*(?P<my>{_NUMBER_PATTERN})\s*[,;]?\s*"
        rf"M_?z\s*=\s*(?P<mz>{_NUMBER_PATTERN})\s*$",
        rf"(?i)^\s*(?:Total\s+)?Moment(?:\s*\((?P<unit>[^)]+)\))?\s*[:=]\s*"
        rf"\[\s*(?P<mx>{_NUMBER_PATTERN})\s*,\s*"
        rf"(?P<my>{_NUMBER_PATTERN})\s*,\s*"
        rf"(?P<mz>{_NUMBER_PATTERN})\s*\]\s*$",
    ),
    "drag_coefficient": (
        rf"(?i)^\s*(?:Drag\s+(?:Force\s+)?Coefficient|Cd|C_d)\s*[:=]\s*"
        rf"(?P<value>{_NUMBER_PATTERN})\s*$",
    ),
    "lift_coefficient": (
        rf"(?i)^\s*(?:Lift\s+(?:Force\s+)?Coefficient|Cl|C_l)\s*[:=]\s*"
        rf"(?P<value>{_NUMBER_PATTERN})\s*$",
    ),
    "timeout": (
        r"(?i)\b(?:timed?\s*out|timeout)\b|"
        r"\b(?:wall[- ]?(?:clock|time)|elapsed\s+time|maximum\s+runtime)\b"
        r".{0,40}\b(?:exceeded|reached|expired|limit)\b|"
        r"\b(?:exceeded|reached|expired)\b.{0,20}\b(?:wall[- ]?time|elapsed\s+time)\b",
    ),
    "licence_error": (
        r"(?i)\blicen[cs]e\b.{0,120}\b(?:fail(?:ed|ure)?|error|denied|unable|"
        r"cannot|could\s+not|not\s+available|unavailable|expired|refused|"
        r"not\s+found|no\s+such\s+feature|checkout\s+failed|exceeded)\b",
        r"(?i)\b(?:fail(?:ed|ure)?|error|unable|cannot|could\s+not|denied)\b"
        r".{0,120}\blicen[cs]e\b",
        r"(?i)\bflex(?:lm|net)\b.{0,120}\b(?:error|fail(?:ed|ure)?|denied|"
        r"expired|not\s+available)\b",
    ),
    "fatal_error": (
        r"(?i)^\s*(?:FATAL(?:\s+ERROR)?|ABORT(?:ED)?|ERROR)\b[^\r\n]*$",
    ),
    "not_converged": (
        r"(?i)\b(?:not|did\s+not|failed\s+to|unable\s+to)\s+converge\b|"
        r"\bnon[- ]?converged\b|\bdiverged\b|"
        r"\bmaximum\s+(?:number\s+of\s+)?iterations?\s+"
        r"(?:reached|exceeded)\b|\biteration\s+limit\s+(?:reached|exceeded)\b",
    ),
    "converged": (
        r"(?i)\b(?:solution\s+)?converged\b|"
        r"\bconvergence\s+criteria\s+(?:are|were|has\s+been)\s+met\b|"
        r"\bconvergence\s+(?:reached|achieved)\b",
    ),
}

_REQUIRED_GROUPS: Dict[str, Tuple[str, ...]] = {
    "version": ("version",),
    "monitor": ("name", "value"),
    "total_force": ("fx", "fy", "fz"),
    "total_moment": ("mx", "my", "mz"),
    "drag_coefficient": ("value",),
    "lift_coefficient": ("value",),
}

_RECOGNIZED_KEYS = (
    "version",
    "residuals",
    "monitors",
    "total_force",
    "total_moment",
    "coefficients",
    "convergence",
    "timeout",
    "errors",
)


class StarCCMParseError(ValueError):
    """Malformed STAR-CCM+ output or invalid parser configuration."""


class UnknownStarCCMFormatError(StarCCMParseError):
    """Non-empty text matched no configured STAR-CCM+ output pattern."""


def _empty_result(*, status: str, format_name: str, line_count: int) -> Dict[str, Any]:
    return {
        "schema": SCHEMA_OUTPUT,
        "status": status,
        "format": format_name,
        "version": None,
        "residuals": {"columns": [], "history": [], "latest": None},
        "monitors": {},
        "total_force": None,
        "total_moment": None,
        "coefficients": {"drag": None, "lift": None},
        "convergence": {
            "status": "unknown",
            "converged": None,
            "reason": None,
            "line": None,
        },
        "timeout": False,
        "errors": [],
        "warnings": [],
        "recognized": {key: False for key in _RECOGNIZED_KEYS},
        "stats": {
            "lines": line_count,
            "residual_rows": 0,
            "monitor_series": 0,
            "errors": 0,
            "warnings": 0,
        },
    }


def _compile_patterns(
    overrides: Optional[Mapping[str, Any]],
) -> Dict[str, Tuple[Pattern[str], ...]]:
    if overrides is None:
        raw_patterns: Mapping[str, Any] = {}
    elif isinstance(overrides, Mapping):
        raw_patterns = overrides
    else:
        raise StarCCMParseError("patterns must be a mapping of name -> regex")

    unknown = sorted(set(raw_patterns) - set(DEFAULT_PATTERNS))
    if unknown:
        raise StarCCMParseError(
            "unknown pattern key(s): " + ", ".join(map(str, unknown))
            + "; expected: " + ", ".join(DEFAULT_PATTERNS)
        )

    compiled: Dict[str, Tuple[Pattern[str], ...]] = {}
    for key, defaults in DEFAULT_PATTERNS.items():
        value: Any = raw_patterns.get(key, defaults)
        if isinstance(value, str):
            candidates: Sequence[Any] = (value,)
        else:
            try:
                candidates = tuple(value)
            except TypeError as exc:
                raise StarCCMParseError(
                    f"pattern {key!r} must be a regex string or sequence of strings"
                ) from exc
        if not candidates or any(not isinstance(item, str) or not item for item in candidates):
            raise StarCCMParseError(
                f"pattern {key!r} must contain one or more non-empty regex strings"
            )
        compiled_list: List[Pattern[str]] = []
        for item in candidates:
            try:
                regex = re.compile(item)
            except re.error as exc:
                raise StarCCMParseError(
                    f"invalid regex for pattern {key!r}: {exc}"
                ) from exc
            missing = [name for name in _REQUIRED_GROUPS.get(key, ())
                       if name not in regex.groupindex]
            if missing:
                raise StarCCMParseError(
                    f"pattern {key!r} is missing named group(s): "
                    + ", ".join(missing)
                )
            compiled_list.append(regex)
        compiled[key] = tuple(compiled_list)
    return compiled


def _first_match(
    compiled: Mapping[str, Tuple[Pattern[str], ...]], key: str, line: str
) -> Optional[re.Match[str]]:
    for regex in compiled[key]:
        match = regex.search(line)
        if match is not None:
            return match
    return None


def _parse_number(token: Any, *, line_no: int, label: str) -> float:
    text = "" if token is None else str(token).strip()
    if not _NUMBER_RE.fullmatch(text):
        raise StarCCMParseError(
            f"malformed {label} at line {line_no}: {text!r}"
        )
    value = float(text.replace("D", "E").replace("d", "e"))
    if not math.isfinite(value):
        raise StarCCMParseError(
            f"non-finite {label} at line {line_no}: {text!r}"
        )
    return value


def _split_columns(match: re.Match[str], line: str) -> List[str]:
    groups = match.groupdict()
    raw = groups.get("columns")
    if raw is None:
        raw = re.sub(r"(?i)^\s*Iter(?:ation)?\b", "", line, count=1)
    raw = raw.strip()
    raw = re.sub(r"^[|:\-=\s]+|[|:\-=\s]+$", "", raw)
    if not raw:
        return []
    if re.search(r"[,;|\t]", raw):
        parts = re.split(r"\s*[,;|\t]\s*", raw)
    else:
        parts = raw.split()
    columns = [part.strip() for part in parts
               if part.strip() and not re.fullmatch(r"[-=]+", part.strip())]
    if columns and columns[0].lower() in ("iter", "iteration"):
        columns = columns[1:]
    if any(_NUMBER_RE.fullmatch(column) for column in columns):
        columns = []
    return columns


def _split_row(line: str) -> List[str]:
    text = line.strip().rstrip(",;").strip()
    if "," in text or ";" in text:
        return [part.strip() for part in re.split(r"[,;]", text) if part.strip()]
    return text.split()


def _unit_from(match: re.Match[str]) -> Optional[str]:
    value = match.groupdict().get("unit")
    if value is None:
        return None
    text = str(value).strip()
    return text or None


class StarCCMOutputParser:
    """Configurable offline parser for STAR-CCM+ log text."""

    def __init__(self, *, patterns: Optional[Mapping[str, Any]] = None) -> None:
        self._compiled = _compile_patterns(patterns)
        self.format_name = "custom" if patterns else "default"

    def parse(self, text: str, *, strict: bool = False) -> Dict[str, Any]:
        """Parse log text; never runs a solver and never fabricates values."""
        if not isinstance(text, str):
            raise TypeError("text must be a str")
        lines = text.splitlines()
        if not text.strip():
            return _empty_result(
                status="empty", format_name=self.format_name, line_count=len(lines)
            )

        errors: List[Dict[str, Any]] = []
        warnings: List[Dict[str, str]] = []
        version: Optional[Dict[str, Any]] = None
        residual_columns: List[str] = []
        active_columns: Optional[List[str]] = None
        residual_history: List[Dict[str, Any]] = []
        monitors: Dict[str, Dict[str, Any]] = {}
        total_force: Optional[Dict[str, Any]] = None
        total_moment: Optional[Dict[str, Any]] = None
        coefficients: Dict[str, Optional[float]] = {"drag": None, "lift": None}
        convergence: Dict[str, Any] = {
            "status": "unknown",
            "converged": None,
            "reason": None,
            "line": None,
        }
        timeout = False

        for line_no, raw_line in enumerate(lines, 1):
            line = raw_line.rstrip("\r")
            stripped = line.strip()
            if not stripped:
                active_columns = None
                continue

            version_match = _first_match(self._compiled, "version", line)
            if version_match is not None:
                raw_version = str(version_match.group("version"))
                digits = re.sub(r"\D", "", raw_version)
                normalized = digits[:4] if len(digits) >= 4 else raw_version
                if version is None:
                    version = {
                        "raw": raw_version,
                        "normalized": normalized,
                        "baseline": BASELINE_VERSION,
                        "baseline_match": normalized == BASELINE_VERSION,
                        "line": line_no,
                    }
                elif normalized != version["normalized"]:
                    warnings.append({
                        "code": "conflicting_version",
                        "message": (
                            f"line {line_no}: conflicting STAR-CCM+ version "
                            f"{raw_version}; keeping {version['raw']}"
                        ),
                    })

            header_match = _first_match(self._compiled, "residual_header", line)
            if active_columns is not None:
                if header_match is not None:
                    active_columns = _split_columns(header_match, line)
                    if not active_columns:
                        raise StarCCMParseError(
                            f"malformed residual header at line {line_no}: "
                            f"{stripped!r}"
                        )
                    residual_columns = list(active_columns)
                    continue
                tokens = _split_row(line)
                if tokens and _INTEGER_RE.fullmatch(tokens[0]):
                    expected = len(active_columns) + 1
                    if len(tokens) != expected:
                        raise StarCCMParseError(
                            f"residual row at line {line_no} has {len(tokens)} "
                            f"columns; expected {expected}"
                        )
                    values = {
                        column: _parse_number(
                            tokens[index + 1],
                            line_no=line_no,
                            label=f"residual {column}",
                        )
                        for index, column in enumerate(active_columns)
                    }
                    residual_history.append({
                        "iteration": int(tokens[0]),
                        "values": values,
                        "line": line_no,
                    })
                    continue
                active_columns = None
            if header_match is not None:
                columns = _split_columns(header_match, line)
                if not columns:
                    raise StarCCMParseError(
                        f"malformed residual header at line {line_no}: "
                        f"{stripped!r}"
                    )
                if len(set(columns)) != len(columns):
                    raise StarCCMParseError(
                        f"duplicate residual column names at line {line_no}"
                    )
                active_columns = columns
                residual_columns = list(columns)
                continue

            monitor_match = _first_match(self._compiled, "monitor", line)
            if monitor_match is not None:
                groups = monitor_match.groupdict()
                name = str(groups.get("name") or "").strip()
                if not name:
                    raise StarCCMParseError(
                        f"monitor line at line {line_no} has an empty name"
                    )
                value = _parse_number(
                    groups.get("value"), line_no=line_no, label="monitor value"
                )
                unit = _unit_from(monitor_match)
                raw_iteration = groups.get("iteration")
                iteration: Optional[int] = None
                if raw_iteration not in (None, ""):
                    if not _INTEGER_RE.fullmatch(str(raw_iteration)):
                        raise StarCCMParseError(
                            f"malformed monitor iteration at line {line_no}: "
                            f"{raw_iteration!r}"
                        )
                    iteration = int(raw_iteration)
                entry = monitors.get(name)
                if entry is None:
                    entry = {
                        "value": value,
                        "unit": unit,
                        "line": line_no,
                        "history": [],
                    }
                    monitors[name] = entry
                else:
                    previous_unit = entry["unit"]
                    if (previous_unit is not None and unit is not None
                            and previous_unit != unit):
                        raise StarCCMParseError(
                            f"unit conflict for monitor {name!r} at line "
                            f"{line_no}: {previous_unit!r} vs {unit!r}"
                        )
                    if previous_unit is None and unit is not None:
                        entry["unit"] = unit
                    entry["value"] = value
                    entry["line"] = line_no
                entry["history"].append({
                    "iteration": iteration,
                    "value": value,
                    "line": line_no,
                })
                continue
            if re.match(
                r"(?i)^\s*(?:\[\s*(?:Monitor|Probe|Report)\s*\]|"
                r"(?:Monitor|Probe|Report)\s*[:=])",
                stripped,
            ):
                raise StarCCMParseError(
                    f"malformed monitor line at line {line_no}: {stripped!r}"
                )

            force_match = _first_match(self._compiled, "total_force", line)
            if force_match is not None:
                groups = force_match.groupdict()
                values = {
                    label: _parse_number(
                        groups.get(group), line_no=line_no, label=f"force {group}"
                    )
                    for group, label in (("fx", "Fx"), ("fy", "Fy"), ("fz", "Fz"))
                }
                unit = _unit_from(force_match)
                if (total_force is not None
                        and total_force["unit"] is not None and unit is not None
                        and total_force["unit"] != unit):
                    raise StarCCMParseError(
                        f"unit conflict for total force at line {line_no}: "
                        f"{total_force['unit']!r} vs {unit!r}"
                    )
                total_force = {
                    **values,
                    "unit": (total_force or {}).get("unit") or unit,
                    "line": line_no,
                }
                continue
            if re.match(
                r"(?i)^\s*(?:total\s+)?force\s*(?:\(|[:=])", stripped
            ):
                raise StarCCMParseError(
                    f"malformed total force line at line {line_no}: {stripped!r}"
                )

            moment_match = _first_match(self._compiled, "total_moment", line)
            if moment_match is not None:
                groups = moment_match.groupdict()
                values = {
                    label: _parse_number(
                        groups.get(group), line_no=line_no, label=f"moment {group}"
                    )
                    for group, label in (("mx", "Mx"), ("my", "My"), ("mz", "Mz"))
                }
                unit = _unit_from(moment_match)
                if (total_moment is not None
                        and total_moment["unit"] is not None and unit is not None
                        and total_moment["unit"] != unit):
                    raise StarCCMParseError(
                        f"unit conflict for total moment at line {line_no}: "
                        f"{total_moment['unit']!r} vs {unit!r}"
                    )
                total_moment = {
                    **values,
                    "unit": (total_moment or {}).get("unit") or unit,
                    "line": line_no,
                }
                continue
            if re.match(
                r"(?i)^\s*(?:total\s+)?moment\s*(?:\(|[:=])", stripped
            ):
                raise StarCCMParseError(
                    f"malformed total moment line at line {line_no}: {stripped!r}"
                )

            drag_match = _first_match(self._compiled, "drag_coefficient", line)
            if drag_match is not None:
                coefficients["drag"] = _parse_number(
                    drag_match.group("value"),
                    line_no=line_no,
                    label="drag coefficient",
                )
                continue
            if re.match(
                r"(?i)^\s*(?:drag\s+(?:force\s+)?coefficient|cd|c_d)\s*[:=]",
                stripped,
            ):
                raise StarCCMParseError(
                    f"malformed drag coefficient line at line {line_no}: "
                    f"{stripped!r}"
                )

            lift_match = _first_match(self._compiled, "lift_coefficient", line)
            if lift_match is not None:
                coefficients["lift"] = _parse_number(
                    lift_match.group("value"),
                    line_no=line_no,
                    label="lift coefficient",
                )
                continue
            if re.match(
                r"(?i)^\s*(?:lift\s+(?:force\s+)?coefficient|cl|c_l)\s*[:=]",
                stripped,
            ):
                raise StarCCMParseError(
                    f"malformed lift coefficient line at line {line_no}: "
                    f"{stripped!r}"
                )

            timeout_hit = _first_match(self._compiled, "timeout", line) is not None
            licence_hit = _first_match(self._compiled, "licence_error", line) is not None
            fatal_hit = _first_match(self._compiled, "fatal_error", line) is not None
            if timeout_hit:
                timeout = True
            if licence_hit:
                errors.append({
                    "kind": "licence",
                    "category": "error",
                    "message": stripped[:500],
                    "line": line_no,
                })
            elif timeout_hit:
                errors.append({
                    "kind": "timeout",
                    "category": "error",
                    "message": stripped[:500],
                    "line": line_no,
                })
            elif fatal_hit:
                errors.append({
                    "kind": "fatal",
                    "category": "error",
                    "message": stripped[:500],
                    "line": line_no,
                })

            reason = stripped[:500]
            if _first_match(self._compiled, "not_converged", line) is not None:
                convergence = {
                    "status": "not_converged",
                    "converged": False,
                    "reason": reason,
                    "line": line_no,
                }
            elif _first_match(self._compiled, "converged", line) is not None:
                convergence = {
                    "status": "converged",
                    "converged": True,
                    "reason": reason,
                    "line": line_no,
                }

        if version is not None and not version["baseline_match"]:
            errors.append({
                "kind": "version_out_of_baseline",
                "category": "error",
                "message": (
                    f"STAR-CCM+ version {version['raw']} "
                    f"(normalized {version['normalized']}) is outside the "
                    f"{BASELINE_VERSION} baseline"
                ),
                "line": version["line"],
            })
        if residual_columns and not residual_history:
            warnings.append({
                "code": "residual_header_without_rows",
                "message": "residual header was found but no data rows were parsed",
            })

        recognized = {
            "version": version is not None,
            "residuals": bool(residual_history),
            "monitors": bool(monitors),
            "total_force": total_force is not None,
            "total_moment": total_moment is not None,
            "coefficients": any(value is not None for value in coefficients.values()),
            "convergence": convergence["converged"] is not None,
            "timeout": timeout,
            "errors": bool(errors),
        }
        if not any(recognized.values()):
            if strict:
                raise UnknownStarCCMFormatError(
                    "input text did not match any configured STAR-CCM+ output pattern"
                )
            result = _empty_result(
                status="unknown_format",
                format_name=self.format_name,
                line_count=len(lines),
            )
            result["warnings"] = list(warnings)
            result["stats"]["warnings"] = len(warnings)
            return result

        result = _empty_result(
            status="parsed",
            format_name=self.format_name,
            line_count=len(lines),
        )
        result.update({
            "version": version,
            "residuals": {
                "columns": list(residual_columns),
                "history": residual_history,
                "latest": residual_history[-1] if residual_history else None,
            },
            "monitors": monitors,
            "total_force": total_force,
            "total_moment": total_moment,
            "coefficients": coefficients,
            "convergence": convergence,
            "timeout": timeout,
            "errors": errors,
            "warnings": warnings,
            "recognized": recognized,
        })
        result["stats"] = {
            "lines": len(lines),
            "residual_rows": len(residual_history),
            "monitor_series": len(monitors),
            "errors": len(errors),
            "warnings": len(warnings),
        }
        return result


def parse_starccm_output(
    text: str,
    *,
    patterns: Optional[Mapping[str, Any]] = None,
    strict: bool = False,
) -> Dict[str, Any]:
    """Parse STAR-CCM+ log text into a structured dict; offline, no I/O."""
    return StarCCMOutputParser(patterns=patterns).parse(text, strict=strict)


__all__ = [
    "BASELINE_VERSION",
    "DEFAULT_PATTERNS",
    "SCHEMA_OUTPUT",
    "StarCCMOutputParser",
    "StarCCMParseError",
    "UnknownStarCCMFormatError",
    "parse_starccm_output",
]
