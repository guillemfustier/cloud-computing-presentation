#!/bin/bash
# Prints a link to open a session's desktop (what the web platform does for its users).
# The link works once and for 2 minutes.
#
#   scripts/desktop-link.sh <session id>
#
# Reads SIM_API_TOKEN from .env; the API must be on 127.0.0.1:8000 (default in compose.yaml).
set -euo pipefail
cd "$(dirname "$0")/.."
[ $# -eq 1 ] || { echo "usage: $0 <session id>" >&2; exit 2; }
token=$(grep '^SIM_API_TOKEN=' .env | cut -d= -f2-)
curl -fsS -H "Authorization: Bearer $token" -X POST "http://127.0.0.1:${SIM_API_PORT:-8000}/v1/sessions/$1/access-token" |
  python3 -c 'import sys, json; print(json.load(sys.stdin)["url"])'
