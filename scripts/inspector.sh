#!/bin/sh
set -eu
url=${1:-http://127.0.0.1:8000}
token=$(curl -fsS "$url/api/eval/token" -H 'Content-Type: application/json' -d '{"city":"Bengaluru","diet":"veg","allergens":["peanut"],"budget":500}' | python -c 'import json,sys;print(json.load(sys.stdin)["token"])')
npx --yes @modelcontextprotocol/inspector@2.21.0 --cli "$url/mcp" --transport http --header "Authorization: Bearer $token" --method tools/call --tool-name search_restaurants --tool-arg min_spice=4 max_eta_minutes=30 max_price=299 limit=1
