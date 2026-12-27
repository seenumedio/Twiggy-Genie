#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  if command -v python3.12 >/dev/null 2>&1; then
    python3.12 -m venv .venv
  elif command -v uv >/dev/null 2>&1; then
    uv venv --python 3.12 --seed .venv
  else
    python3 -c 'import sys; assert sys.version_info[:2] == (3,12), "Install Python 3.12 or uv first"'
    python3 -m venv .venv
  fi
fi
if ! cmp -s requirements.lock .venv/installed.lock; then
  .venv/bin/python -m pip install -r requirements.lock
  cp requirements.lock .venv/installed.lock
fi
exec .venv/bin/python -m uvicorn genie.app:app --host 127.0.0.1 --port "${PORT:-8000}"
