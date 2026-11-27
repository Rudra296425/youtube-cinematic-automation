#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  if command -v uv >/dev/null 2>&1; then
    uv venv --python 3.11 .venv
  else
    PYTHON_BIN="${PYTHON_BIN:-python3}"
    if ! "$PYTHON_BIN" -c 'import sys; assert sys.version_info >= (3, 11)' 2>/dev/null; then
      printf 'Install Python 3.11+ (e.g. brew install python@3.11), then run PYTHON_BIN=python3.11 bash setup.sh, or install uv.\n' >&2
      exit 1
    fi
    "$PYTHON_BIN" -m venv .venv
  fi
fi
if command -v uv >/dev/null 2>&1; then
  uv pip install --python .venv/bin/python -r requirements.txt
else
  .venv/bin/python -m pip install -r requirements.txt
fi
if [ ! -e config.json ]; then cp config.example.json config.json; fi
mkdir -p runs outputs
.venv/bin/python -m unittest discover -s tests
printf '\nSetup complete. Follow README.md to enable YouTube API and connect your channel.\n'
