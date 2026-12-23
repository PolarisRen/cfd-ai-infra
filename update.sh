#!/usr/bin/env bash
# CFDAutoPipe safe updater entry point for Linux and macOS.
# Without options: read-only check, then ask for confirmation if an update is
# available. It never updates without confirmation or an explicit --apply.
# It never starts ANSYS/Fluent and never touches user data or existing reports.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

CHECK=0
APPLY=0
DRY_RUN=0
CORE_ONLY=0
WITH_ANSYS=0
ALL=0

info() { printf '[update] %s\n' "$*"; }
fail() { printf '[ERROR] %s\n' "$1" >&2; exit "${2:-1}"; }

usage() {
    cat <<'EOF'
Usage: bash update.sh [options]

Checks the latest published CFDAutoPipe release/tag and safely updates this git
clone only when asked. No update is applied without confirmation or --apply.

Options:
  --check            Only check the current version against the latest release/tag.
  --apply            Apply the safe update without a prompt (requires a clean git clone).
  --dry-run, -n      Print the planned fetch/checkout/reinstall commands; change nothing.
  --core-only        Reinstall core only (pip install -e .).
  --with-ansys       Reinstall core + recommended extras + ANSYS extras
                     (ansys,prime,mcp,report,viz).
  --all              Reinstall every optional extra
                     (ansys,prime,mechanical,mcp,report,viz).
  -h, --help         Show this help.

Without options: runs --check; if an update is available and stdin is a
terminal, asks "Apply update now? [y/N]" before applying anything.

Exit codes follow scripts/update_cfdautopipe.py:
  0 ok, 2 configuration error, 3 check/network error, 4 refused
  (non-git/dirty/diverged/missing .venv), 5 update failed during reinstall or
  verification (manual rollback steps are printed; nothing is reset).
See docs/UPDATING.en.md (English) or docs/UPDATING.md (简体中文).
EOF
}

for arg in "$@"; do
    case "$arg" in
        --check|-Check) CHECK=1 ;;
        --apply|-Apply) APPLY=1 ;;
        --dry-run|-n|-DryRun) DRY_RUN=1 ;;
        --core-only|-CoreOnly) CORE_ONLY=1 ;;
        --with-ansys|-WithAnsys) WITH_ANSYS=1 ;;
        --all|-All) ALL=1 ;;
        -h|--help) usage; exit 0 ;;
        *)
            printf '[ERROR] Unknown option: %s\n' "$arg" >&2
            printf "Run 'bash update.sh --help' for usage.\n" >&2
            exit 2
            ;;
    esac
done

if [ "$CHECK" -eq 1 ] && [ "$APPLY" -eq 1 ]; then
    fail "--check and --apply cannot be combined." 2
fi
if [ "$CHECK" -eq 1 ] && [ "$DRY_RUN" -eq 1 ]; then
    fail "--check and --dry-run cannot be combined." 2
fi
if [ "$CORE_ONLY" -eq 1 ] && { [ "$WITH_ANSYS" -eq 1 ] || [ "$ALL" -eq 1 ]; }; then
    fail "--core-only cannot be combined with --with-ansys or --all." 2
fi
if [ "$WITH_ANSYS" -eq 1 ] && [ "$ALL" -eq 1 ]; then
    fail "--with-ansys and --all are mutually exclusive." 2
fi

SCRIPT="$SCRIPT_DIR/scripts/update_cfdautopipe.py"
if [ ! -f "$SCRIPT" ]; then
    fail "Updater script not found: $SCRIPT. Run update.sh from the repository root." 2
fi
if [ ! -f "$SCRIPT_DIR/pyproject.toml" ]; then
    fail "pyproject.toml was not found next to update.sh ($SCRIPT_DIR)." 2
fi

# Scalar variables keep this portable to bash 3.2 (macOS) under set -u.
PY=""
if [ -x "$SCRIPT_DIR/.venv/bin/python" ] && \
   "$SCRIPT_DIR/.venv/bin/python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
    PY="$SCRIPT_DIR/.venv/bin/python"
fi
if [ -z "$PY" ]; then
    for cand in python3 python; do
        if command -v "$cand" >/dev/null 2>&1 && \
           "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
            PY="$cand"
            break
        fi
    done
fi
if [ -z "$PY" ]; then
    fail "Python 3.10 or newer was not found. Run install.sh first or install Python 3.10+." 2
fi
info "Using Python: $PY"

MODE_ARG=""
if [ "$CORE_ONLY" -eq 1 ]; then MODE_ARG="--core-only"
elif [ "$WITH_ANSYS" -eq 1 ]; then MODE_ARG="--with-ansys"
elif [ "$ALL" -eq 1 ]; then MODE_ARG="--all"
fi

# Run the updater script with the optional single mode flag appended.
run_script() {
    if [ -n "$MODE_ARG" ]; then
        "$PY" "$SCRIPT" "$@" "$MODE_ARG"
    else
        "$PY" "$SCRIPT" "$@"
    fi
}

if [ "$CHECK" -eq 1 ]; then
    run_script --check
    exit $?
fi

if [ "$DRY_RUN" -eq 1 ]; then
    run_script --apply --dry-run
    exit $?
fi

if [ "$APPLY" -eq 1 ]; then
    run_script --apply
    exit $?
fi

# Default: read-only check first, then ask for explicit confirmation.
CHECK_OUT="$(mktemp "${TMPDIR:-/tmp}/cfdautopipe-update-check.XXXXXX")"
cleanup() { rm -f "$CHECK_OUT"; }
trap cleanup EXIT

set +e
run_script --check 2>&1 | tee "$CHECK_OUT"
CHECK_CODE=${PIPESTATUS[0]}
set -e
if [ "$CHECK_CODE" -ne 0 ]; then
    info "Update check did not succeed; no update was applied."
    exit "$CHECK_CODE"
fi
if ! grep -q 'Update available:' "$CHECK_OUT"; then
    exit 0
fi
if [ ! -t 0 ]; then
    info "An update is available, but input is not interactive. Re-run with --apply to update."
    exit 0
fi
printf 'Apply update now? [y/N] '
read -r answer || answer=""
case "$answer" in
    y|Y|yes|YES|Yes)
        info "Applying update..."
        set +e
        run_script --apply
        CODE=$?
        set -e
        if [ "$CODE" -ne 0 ]; then
            info "Update failed. Follow the rollback steps printed above; no reset was run automatically."
        fi
        exit "$CODE"
        ;;
    *)
        info "Update not applied."
        exit 0
        ;;
esac
