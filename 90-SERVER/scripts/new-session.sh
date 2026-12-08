#!/bin/bash
# Starts a session the way the web platform would, waits until it runs, and prints what a user
# needs: the desktop link and the ROS 2 settings. For testing without the platform.
#
#   scripts/new-session.sh [environment] [user]      default: gazebo-diff-drive test-user
#
# The session has a persistent workspace (~/workspace), 60 min max, stops after 15 min idle.
# Stop it with:  scripts/stop-session.sh <session id>
set -euo pipefail
cd "$(dirname "$0")/.."
env_id=${1:-gazebo-diff-drive}
user=${2:-test-user}
token=$(grep '^SIM_API_TOKEN=' .env | cut -d= -f2-)
api="http://127.0.0.1:${SIM_API_PORT:-8000}/v1"
auth=(-H "Authorization: Bearer $token" -H 'Content-Type: application/json')

body=$(printf '{"user_id":"%s","environment_id":"%s","limits":{"max_duration_minutes":60,"idle_timeout_minutes":15,"persistent_workspace":true,"workspace_quota_mb":5120}}' "$user" "$env_id")
resp=$(curl -sS "${auth[@]}" -X POST "$api/sessions" -d "$body")
id=$(echo "$resp" | python3 -c 'import sys, json; print(json.load(sys.stdin).get("id", ""))')
if [ -z "$id" ] && echo "$resp" | grep -q concurrent_limit; then
  # The user already has a session (one at a time): give a fresh link to that one instead
  id=$(curl -sS "${auth[@]}" "$api/sessions?user_id=$user&status=pending,queued,starting,running" |
    python3 -c 'import sys, json; i = json.load(sys.stdin)["items"]; print(i[0]["id"] if i else "")')
  [ -n "$id" ] && echo "User $user already has session $id: using it (stop it with scripts/stop-session.sh $id)"
fi
[ -n "$id" ] || { echo "Could not create the session: $resp" >&2; exit 1; }
echo "Session $id (user $user): waiting until it runs..."

for _ in $(seq 1 60); do
  status=$(curl -sS "${auth[@]}" "$api/sessions/$id" | python3 -c 'import sys, json; print(json.load(sys.stdin)["status"])')
  [ "$status" = running ] && break
  [ "$status" = failed ] && { curl -sS "${auth[@]}" "$api/sessions/$id"; echo; exit 1; }
  sleep 3
done
[ "$status" = running ] || { echo "Not running after 3 minutes (status: $status)" >&2; exit 1; }

curl -sS "${auth[@]}" "$api/sessions/$id" | python3 -c '
import sys, json
s = json.load(sys.stdin)
print()
print("ROS 2 on your computer (Jazzy with rmw_zenoh_cpp installed):")
print("  export RMW_IMPLEMENTATION=rmw_zenoh_cpp")
print("  export ZENOH_CONFIG_OVERRIDE=" + chr(39) + s["ros"]["zenoh_config_override"] + chr(39))
print("  ros2 topic list")
'
echo
echo "Desktop (open within 2 minutes; for a new link: scripts/desktop-link.sh $id):"
echo "  $(scripts/desktop-link.sh "$id")"
