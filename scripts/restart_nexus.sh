#!/usr/bin/env bash
# NEXUS V3 - RESTART (Linux/macOS)
cd "$(dirname "$0")/.."
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
exec $PY -m nexus.cli restart "$@"
