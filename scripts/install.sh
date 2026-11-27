#!/usr/bin/env bash
# DualBeat Arcade installer. No sudo. Everything goes into ./.venv
# Safe to re-run: an existing working .venv is reused.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m[!] %s\033[0m\n' "$*"; }

py_ok() {  # $1 = interpreter; true if Python >= 3.10
  "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' >/dev/null 2>&1
}

if [ -x .venv/bin/python ] && py_ok .venv/bin/python; then
  # 1-3. Reuse the existing environment; the system Python doesn't matter any more.
  say "Steps 1-3/5: Reusing existing virtual environment"
  echo "$ROOT/.venv ($(.venv/bin/python --version))"
else
  # 1. Find a Python >= 3.10 that can also create virtual environments.
  #    Interpreters without venv support (e.g. Ubuntu's python3 without python3-venv)
  #    are skipped rather than treated as fatal.
  say "Step 1/5: Looking for Python 3.10+ with venv support"
  PY=""
  for cand in "${PYTHON:-}" python3.12 python3.11 python3.13 python3 \
              "$HOME/miniconda3/bin/python3" "$HOME/anaconda3/bin/python3" "$HOME/miniforge3/bin/python3"; do
    [ -z "$cand" ] && continue
    path="$(command -v "$cand" 2>/dev/null || true)"
    [ -z "$path" ] && continue
    if ! py_ok "$path"; then
      echo "  skip $path ($("$path" --version 2>&1)): older than 3.10"; continue
    fi
    if ! "$path" -c 'import venv, ensurepip' >/dev/null 2>&1; then
      echo "  skip $path ($("$path" --version 2>&1)): no venv/ensurepip module"; continue
    fi
    PY="$path"; break
  done
  if [ -z "$PY" ]; then
    warn "No usable Python 3.10+ found. Either:"
    warn "  * activate conda first (conda activate base) and re-run, or"
    warn "  * sudo apt install python3-venv   (then re-run), or"
    warn "  * PYTHON=/path/to/python3 ./scripts/install.sh"
    exit 1
  fi
  echo "Using $PY ($("$PY" --version))"

  # 2. (checked above) venv support
  say "Step 2/5: venv support OK"

  # 3. Create the virtual environment (a broken/old one is replaced)
  say "Step 3/5: Creating virtual environment in $ROOT/.venv"
  rm -rf .venv
  "$PY" -m venv .venv
fi

# 4. Install packages (pygame-ce bundles SDL2, so no system libraries needed)
say "Step 4/5: Installing Python packages (pygame-ce, numpy)"
.venv/bin/python -m pip install --upgrade pip -q
.venv/bin/python -m pip install -r requirements.txt -q
PYGAME_HIDE_SUPPORT_PROMPT=1 .venv/bin/python -c 'import pygame, numpy; print("pygame-ce", pygame.version.ver, "| numpy", numpy.__version__)'

# 5. Initialise project folders + run a quick self-test
say "Step 5/5: Initialising folders and running self-test"
mkdir -p generated/performances generated/recordings generated/cache
TESTS_OK=1
.venv/bin/python -m tests.run_tests || TESTS_OK=0

if [ "$TESTS_OK" = 1 ]; then
  echo; echo "Installed."
else
  echo; warn "Installed, but a self-test failed (see above). The app may still run; please report the output."
fi

cat <<'MSG'

Connect your DualSense:
  * USB: plug it in with a data-capable USB-C cable. Nothing else needed.
  * Check: .venv/bin/python scripts/controller_test.py --check

Launch:   ./scripts/launch.sh
Latency:  .venv/bin/python scripts/latency_test.py --quiet
MSG

[ "$TESTS_OK" = 1 ]
