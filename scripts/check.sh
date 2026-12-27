#!/bin/sh
# Run against a disposable database with the same locked dependencies as deployment.
set -eu
cd "$(dirname "$0")/.."
PORT=${CHECK_PORT:-8123}
URL=http://127.0.0.1:$PORT
tmp=$(mktemp -d)
export TWIGGY_DB="$tmp/demo.sqlite3" OLLAMA_MODEL="" LLM_API_KEY="" GEMINI_API_KEY="" CHAT_PACING=0
pid=
cleanup() {
  if [ -n "$pid" ]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
  rm -rf "$tmp"
}
trap cleanup EXIT
python -m unittest -v
python -m uvicorn genie.app:app --port "$PORT" --log-level warning &
pid=$!
i=0
until curl -fs "$URL/health" >/dev/null; do
  i=$((i+1))
  if [ "$i" -gt 80 ] || ! kill -0 "$pid"; then exit 1; fi
  sleep 0.25
done
kill -0 "$pid"
python -m scripts.smoke "$URL"
python -m scripts.evaluate --url "$URL" --out "${1:-local-results.json}"
