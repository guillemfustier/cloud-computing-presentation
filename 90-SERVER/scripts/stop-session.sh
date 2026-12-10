#!/bin/bash
# Stops a session (what the platform does when the user clicks "stop").
#   scripts/stop-session.sh <session id>
set -euo pipefail
cd "$(dirname "$0")/.."
[ $# -eq 1 ] || { echo "usage: $0 <session id>" >&2; exit 2; }
token=$(grep '^SIM_API_TOKEN=' .env | cut -d= -f2-)
curl -fsS -H "Authorization: Bearer $token" -X DELETE "http://127.0.0.1:${SIM_API_PORT:-8000}/v1/sessions/$1" |
  python3 -c 'import sys, json; s = json.load(sys.stdin); print(s["id"], s["status"], s["stop_reason"])'
