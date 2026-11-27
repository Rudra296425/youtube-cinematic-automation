#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -c 'import sys; assert sys.version_info >= (3, 11), "Python 3.11 or later is required"'
if [ ! -d .venv ]; then python3 -m venv .venv; fi
.venv/bin/python -m pip install -r requirements.txt
if [ ! -e config.json ]; then cp config.example.json config.json; fi
mkdir -p runs outputs
.venv/bin/python -m unittest discover -s tests
printf '\nSetup complete. Follow README.md to enable YouTube API and connect your channel.\n'
