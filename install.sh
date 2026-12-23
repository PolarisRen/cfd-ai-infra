#!/usr/bin/env bash
# CFDAutoPipe one-command installer for Linux and macOS.
# Creates (or reuses) a project-local .venv, upgrades pip, installs CFDAutoPipe
# in editable mode, then runs a version check and the offline knowledge-library
# validation. It never starts Fluent/ANSYS, approves a run or writes run data.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

CORE_ONLY=0
WITH_ANSYS=0
ALL=0
DRY_RUN=0
NO_UPGRADE_PIP=0

info() { printf '[install] %s\n' "$*"; }
warn() { printf '[warn] %s\n' "$*" >&2; }

usage() {
    cat <<'EOF'
Usage: bash install.sh [options]

Options:
  --core-only        Install only the core dependencies (pip install -e .).
  --with-ansys       Add the Ansys Python extras (ansys,prime). A separately
                     licensed local ANSYS installation is still required.
  --all              Install every optional extra
                     (ansys,prime,mechanical,mcp,report,viz).
  --dry-run, -n      Print the commands that would run; change nothing.
  --no-upgrade-pip   Skip the optional "pip install --upgrade pip" step.
  -h, --help         Show this help.

Default: core + recommended extras, i.e. pip install -e ".[mcp,report,viz]".
EOF
}

fail() {
    printf '[ERROR] %s\n' "$*" >&2
    printf 'Hint: see INSTALL.en.md (English, Troubleshooting) or INSTALL.md (简体中文).\n' >&2
    printf 'No solver was started. Nothing outside the project .venv was changed by this installer.\n' >&2
    exit 1
}

for arg in "$@"; do
    case "$arg" in
        --core-only) CORE_ONLY=1 ;;
        --with-ansys) WITH_ANSYS=1 ;;
        --all) ALL=1 ;;
        --dry-run|-n) DRY_RUN=1 ;;
        --no-upgrade-pip) NO_UPGRADE_PIP=1 ;;
        -h|--help) usage; exit 0 ;;
        *)
            printf '[ERROR] Unknown option: %s\n' "$arg" >&2
            printf "Run 'bash install.sh --help' for usage.\n" >&2
            exit 2
            ;;
    esac
done

if [ "$CORE_ONLY" -eq 1 ] && { [ "$WITH_ANSYS" -eq 1 ] || [ "$ALL" -eq 1 ]; }; then
    fail "--core-only cannot be combined with --with-ansys or --all."
fi
if [ "$WITH_ANSYS" -eq 1 ] && [ "$ALL" -eq 1 ]; then
    fail "--with-ansys and --all are mutually exclusive; use --all to install every extra (including mechanical)."
fi

if [ ! -f "$SCRIPT_DIR/pyproject.toml" ]; then
    fail "pyproject.toml was not found next to install.sh ($SCRIPT_DIR). Run the installer from a repository checkout."
fi

if [ "$ALL" -eq 1 ]; then
    SPEC='.[ansys,prime,mechanical,mcp,report,viz]'
    MODE_LABEL='All extras (ansys,prime,mechanical,mcp,report,viz)'
elif [ "$WITH_ANSYS" -eq 1 ]; then
    SPEC='.[ansys,prime,mcp,report,viz]'
    MODE_LABEL='Core + recommended extras + ANSYS (ansys,prime,mcp,report,viz)'
elif [ "$CORE_ONLY" -eq 1 ]; then
    SPEC='.'
    MODE_LABEL='Core only (.)'
else
    SPEC='.[mcp,report,viz]'
    MODE_LABEL='Default: core + recommended extras (mcp,report,viz)'
fi

info "CFDAutoPipe installer"
info "Repository: $SCRIPT_DIR"
info "Mode: $MODE_LABEL"

if [ "$WITH_ANSYS" -eq 1 ] || [ "$ALL" -eq 1 ]; then
    warn "ANSYS mode installs Python client packages only. A separately licensed local ANSYS installation and working licence configuration are still required; this installer does not install ANSYS, configure a licence server or check out a licence."
fi

# --- Python discovery (read-only) -------------------------------------------
BASE_PY=''
BASE_VER=''
OLD_NOTE=''
for cand in python3 python; do
    if command -v "$cand" >/dev/null 2>&1; then
        ver="$("$cand" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null | head -n 1 || true)"
        if [ -n "$ver" ]; then
            if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)' >/dev/null 2>&1; then
                BASE_PY="$cand"
                BASE_VER="$ver"
                break
            fi
            OLD_NOTE="found $cand $ver at $(command -v "$cand")"
        fi
    fi
done

if [ -n "$BASE_PY" ]; then
    info "Python $BASE_VER detected ($BASE_PY)."
else
    if [ -n "$OLD_NOTE" ]; then
        warn "Found older Python: $OLD_NOTE."
    fi
    if [ "$DRY_RUN" -eq 1 ]; then
        warn "Python 3.10+ was not detected. A real run would stop here. Install Python 3.10 or newer and re-run."
        BASE_PY='python3'
        BASE_VER='not detected'
    else
        fail "Python 3.10 or newer was not found.${OLD_NOTE:+ Found older Python: $OLD_NOTE.} Install Python 3.10+ (https://www.python.org/downloads/) and re-run."
    fi
fi

# --- existing .venv handling (never delete or overwrite) --------------------
VENV_DIR="$SCRIPT_DIR/.venv"
VENV_PY="$VENV_DIR/bin/python"
VENV_DISPLAY='./.venv/bin/python'
REUSE=0
if [ -d "$VENV_DIR" ]; then
    if [ -x "$VENV_PY" ]; then
        if "$VENV_PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)' >/dev/null 2>&1; then
            REUSE=1
            VENV_VER="$("$VENV_PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null | head -n 1 || true)"
            info "Reusing existing virtual environment: .venv (Python ${VENV_VER:-unknown})."
        else
            if [ "$DRY_RUN" -eq 1 ]; then
                warn "Existing .venv does not report Python 3.10+; a real run would stop without modifying it. Rename or remove .venv manually, then re-run."
                REUSE=1
            else
                fail "Existing .venv does not report Python 3.10+. To avoid overwriting your environment, this installer will not recreate it. Rename or remove .venv manually, then re-run."
            fi
        fi
    else
        if [ "$DRY_RUN" -eq 1 ]; then
            warn "A .venv directory exists without .venv/bin/python; a real run would stop without modifying it. Rename or remove .venv manually, then re-run."
        else
            fail "A .venv directory exists but .venv/bin/python is missing or not executable. To avoid overwriting your environment, this installer will not recreate it. Rename or remove .venv manually, then re-run."
        fi
    fi
fi

VALIDATOR='scripts/validate_problem_library.py'
HAS_VALIDATOR=0
if [ -f "$SCRIPT_DIR/$VALIDATOR" ]; then
    HAS_VALIDATOR=1
fi

if [ "$DRY_RUN" -eq 1 ]; then
    printf '\n'
    info "[DRY-RUN] No files, environments or packages will be modified."
    info "Commands that would run:"
    if [ "$REUSE" -eq 1 ]; then
        printf '  # reuse existing .venv\n'
    else
        printf '  %s -m venv .venv\n' "$BASE_PY"
    fi
    if [ "$NO_UPGRADE_PIP" -eq 1 ]; then
        printf '  # pip upgrade skipped (--no-upgrade-pip)\n'
    else
        printf '  %s -m pip install --upgrade pip\n' "$VENV_DISPLAY"
    fi
    printf '  %s -m pip install -e "%s"\n' "$VENV_DISPLAY" "$SPEC"
    printf '  %s -m cfdautopipe --version\n' "$VENV_DISPLAY"
    if [ "$HAS_VALIDATOR" -eq 1 ]; then
        printf '  %s %s --ci\n' "$VENV_DISPLAY" "$VALIDATOR"
    else
        printf '  # offline knowledge-library validator not found: %s\n' "$VALIDATOR"
    fi
    printf '\n'
    info "Next steps after installation:"
    printf '  %s -m cfdautopipe detect\n' "$VENV_DISPLAY"
    printf '  %s -m cfdautopipe dry-run examples/pipe_flow.yaml\n' "$VENV_DISPLAY"
    printf '  %s -m cfdautopipe --help\n' "$VENV_DISPLAY"
    printf '  %s -m webui.app\n' "$VENV_DISPLAY"
    printf '  (MCP server entry point: .venv/bin/cfdautopipe-mcp, installed with the mcp extra)\n'
    info "Dry run complete. Nothing was changed."
    exit 0
fi

run_step() {
    desc="$1"
    hint="$2"
    shift 2
    info "$desc"
    rc=0
    "$@" || rc=$?
    if [ "$rc" -ne 0 ]; then
        fail "$desc failed (exit code $rc). $hint"
    fi
}

if [ "$REUSE" -eq 0 ]; then
    run_step "Creating virtual environment .venv" "Check your Python installation and retry." "$BASE_PY" -m venv .venv
fi
if [ ! -x "$VENV_PY" ]; then
    fail ".venv/bin/python was not created. Remove the incomplete .venv manually, check your Python installation, and re-run."
fi

if [ "$NO_UPGRADE_PIP" -eq 1 ]; then
    info "Skipping pip upgrade (--no-upgrade-pip)."
else
    run_step "Upgrading pip inside .venv" "Check network/proxy/PyPI access, or re-run with --no-upgrade-pip. See INSTALL.en.md (Troubleshooting)." "$VENV_PY" -m pip install --upgrade pip
fi

if [ "$WITH_ANSYS" -eq 1 ] || [ "$ALL" -eq 1 ]; then
    run_step "Installing CFDAutoPipe: $SPEC" "Check network/proxy/PyPI mirror settings. ANSYS extras also need a compatible Python version; if they fail, retry with --core-only or without --with-ansys. See INSTALL.en.md (Troubleshooting)." "$VENV_PY" -m pip install -e "$SPEC"
else
    run_step "Installing CFDAutoPipe: $SPEC" "Check network/proxy/PyPI mirror settings (see INSTALL.en.md, Troubleshooting)." "$VENV_PY" -m pip install -e "$SPEC"
fi

run_step "Checking installed version" "Inspect the output above and see INSTALL.en.md." "$VENV_PY" -m cfdautopipe --version

if [ "$HAS_VALIDATOR" -eq 1 ]; then
    run_step "Validating the offline knowledge library (no solver is started)" "Run '.venv/bin/python scripts/validate_problem_library.py --ci' to inspect." "$VENV_PY" "$VALIDATOR" --ci
    info "Offline knowledge-library validation passed."
else
    warn "Offline knowledge-library validator not found: $VALIDATOR (skipped)."
fi

printf '\n'
info "Installation complete."
printf 'Next steps (read-only/offline by default):\n'
printf '  %s -m cfdautopipe detect\n' "$VENV_DISPLAY"
printf '  %s -m cfdautopipe dry-run examples/pipe_flow.yaml\n' "$VENV_DISPLAY"
printf '  %s -m cfdautopipe --help\n' "$VENV_DISPLAY"
printf '  %s -m webui.app\n' "$VENV_DISPLAY"
printf '  MCP server entry point: .venv/bin/cfdautopipe-mcp (mcp extra installed by default)\n'
printf '  Optional offline test suite: %s -u scripts/run_all_tests.py\n' "$VENV_DISPLAY"
printf '\n'
printf 'No solver was started and no run was approved. Real meshing/solving still requires\n'
printf 'explicit user approval and a separately licensed local ANSYS installation.\n'
printf 'The optional DSH host adapter under integrations/ is not installed or configured by this script.\n'
printf 'Docs: INSTALL.md (简体中文) / INSTALL.en.md (English)\n'
