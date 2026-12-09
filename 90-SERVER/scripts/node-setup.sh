#!/usr/bin/env bash
# Turns this machine into an extra GPU node of the main server. Run from 90-SERVER:
#
#   scripts/node-setup.sh <name>                 # outside the main server's network (Tailscale)
#   scripts/node-setup.sh <name> 192.168.1.50    # same LAN as the main server: this machine's IP
#
# Needs: Docker, the NVIDIA driver and the NVIDIA Container Toolkit (step by step in node/README.md).
# With Tailscale, put SIM_TAILSCALE_AUTHKEY=tskey-auth-... in node/.env first: a key tagged
# tag:gpu-node, given by the main server's owner.
#
# It builds the session images here (a few minutes the first time), starts the agent and the
# firewall, and prints the command to run on the main server. Running it again keeps the token.
set -euo pipefail
cd "$(dirname "$0")/.."

NAME=${1:?usage: $0 <name> [lan-ip]}
LAN_IP=${2:-}
[[ $NAME =~ ^[a-z0-9][a-z0-9-]{0,31}$ ]] || { echo "name: lowercase letters, digits and dashes"; exit 1; }
ENV=node/.env
compose() { docker compose -f node/compose.yaml "$@"; }
setenv() {  # setenv KEY VALUE: replace or add a line of node/.env
  touch "$ENV"; chmod 600 "$ENV"
  if grep -q "^$1=" "$ENV"; then sed -i "s#^$1=.*#$1=$2#" "$ENV"; else echo "$1=$2" >>"$ENV"; fi
}

echo "== Checking Docker and the GPU"
docker info >/dev/null
nvidia-smi -L || { echo "NVIDIA driver missing"; exit 1; }
docker info 2>/dev/null | grep -qi nvidia || { echo "NVIDIA Container Toolkit missing (Docker has no nvidia runtime)"; exit 1; }

setenv SIM_NODE_NAME "$NAME"
grep -q "^SIM_API_TOKEN=." "$ENV" || setenv SIM_API_TOKEN "$(openssl rand -hex 24)"

PROFILES=()
if [ -n "$LAN_IP" ]; then
  HOST=$LAN_IP
else
  grep -q "^SIM_TAILSCALE_AUTHKEY=tskey" "$ENV" || { echo "Put SIM_TAILSCALE_AUTHKEY=tskey-auth-... in $ENV (or give the LAN IP)"; exit 1; }
  PROFILES=(--profile tailscale)
  echo "== Joining the Tailscale network"
  SIM_PUBLISH_HOST=0.0.0.0 compose --profile tailscale up -d tailscale
  HOST=""
  for _ in $(seq 30); do
    HOST=$(docker exec sim-tailscale tailscale ip -4 2>/dev/null || true)
    [ -n "$HOST" ] && break
    sleep 2
  done
  [ -n "$HOST" ] || { echo "Tailscale did not connect: docker logs sim-tailscale"; exit 1; }
fi
setenv SIM_PUBLISH_HOST "$HOST"

echo "== Building the session images (same versions as the main server)"
docker build -t selkies-ros ../99-CODE-DEMO
for tag in $(grep -h '^ *image:' environments/*.yaml | awk '{print $2}' | sort -u); do
  docker build -t "$tag" images/sim-desktop
done

echo "== Starting the agent and the firewall"
compose "${PROFILES[@]}" up -d --build
TOKEN=$(grep '^SIM_API_TOKEN=' "$ENV" | cut -d= -f2)
for _ in $(seq 30); do
  curl -sf -H "Authorization: Bearer $TOKEN" "http://$HOST:8001/agent/v1/info" >/dev/null && break
  sleep 2
done
curl -sf -H "Authorization: Bearer $TOKEN" "http://$HOST:8001/agent/v1/info" >/dev/null || { echo "Agent not answering: docker logs sim-agent"; exit 1; }

cat <<MSG

== Node "$NAME" ready at http://$HOST:8001
On the main server (from 90-SERVER), add it with:

  scripts/add-node.sh $NAME http://$HOST:8001 $TOKEN

(the token is secret: send it privately)
MSG
