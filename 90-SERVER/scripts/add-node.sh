#!/usr/bin/env bash
# On the main server: add an extra GPU node (set up with scripts/node-setup.sh), or list them.
#
#   scripts/add-node.sh <name> <agent-url> <token>     # add or update
#   scripts/add-node.sh                                 # list nodes and their state
#   scripts/add-node.sh --disable <name>                # no new sessions there (keeps running ones)
#   scripts/add-node.sh --enable <name>
#   scripts/add-node.sh --remove <name>                 # once it has no sessions
set -euo pipefail
cd "$(dirname "$0")/.."
API_TOKEN=$(grep '^SIM_API_TOKEN=' .env | cut -d= -f2)
API=http://127.0.0.1:$(grep '^SIM_API_PORT=' .env | cut -d= -f2 || true)
[ "$API" = "http://127.0.0.1:" ] && API=http://127.0.0.1:8000
LIST_PY=$(cat <<'PY'
import json, sys
for n in json.load(sys.stdin)["items"]:
    gpus = ", ".join("%s %s/%s MB free" % (g["name"], g["vram_free_mb"], g["vram_total_mb"]) for g in n["gpus"]) or "-"
    state = ("online" if n["online"] else "OFFLINE") + ("" if n["enabled"] else ", disabled")
    line = "%-12s %-20s sessions %s  CPU %s/%s  RAM %s/%s MB  GPU %s" % (
        n["name"], state, n["sessions"], n["cpus_free"], n["cpus_budget"], n["memory_free_mb"], n["memory_budget_mb"], gpus)
    print(line + ("  (%s)" % n["error"] if n["error"] else ""))
PY
)
call() { curl -sS -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' "$@"; }
list() {
  call "$API/v1/nodes" | python3 -c "$LIST_PY"
}

case "${1:-}" in
  "") list ;;
  --remove) call -X DELETE -o /dev/null -w "%{http_code}\n" "$API/v1/nodes/${2:?name}"; list ;;
  --disable|--enable)
    [ "$1" = --enable ] && on=true || on=false
    call -X PUT "$API/v1/nodes/${2:?name}" -d "{\"name\":\"$2\",\"enabled\":$on}" -o /dev/null -w "%{http_code}\n"; list ;;
  *)
    NAME=$1 URL=${2:?agent url} TOKEN=${3:?token}
    body=$(python3 -c 'import json,sys; print(json.dumps({"name":sys.argv[1],"url":sys.argv[2],"token":sys.argv[3]}))' "$NAME" "$URL" "$TOKEN")
    call -X PUT "$API/v1/nodes/$NAME" -d "$body" -o /dev/null -w "%{http_code}\n" | grep -q '^200$' \
      || { call -X PUT "$API/v1/nodes/$NAME" -d "$body"; echo; exit 1; }
    list ;;
esac
