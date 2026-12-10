#!/usr/bin/env bash
# One-time setup of the Cloudflare Tunnel: access from the Internet without opening router ports.
#
#   scripts/cloudflare-tunnel.sh example.com          # domain whose DNS is on Cloudflare
#
# 1. Logs in to Cloudflare (prints a link: open it, pick the domain, authorize).
# 2. Creates the tunnel "sim-server" (once) and writes cloudflared/config.yml.
# 3. Adds the DNS names below to the domain, pointing at the tunnel. Existing records with the
#    same name are left alone (the script says so).
# 4. Prints the lines to add to .env. Then: docker compose --profile tunnel up -d
#
# Names (prefix SIM_TUNNEL_PREFIX, default "sim-"):
#   sim-desktop.<domain>   desktops (reverse proxy)
#   sim-poc.<domain>       proof-of-concept web (91-WEB-POC)
#   sim-grafana.<domain>   Grafana (has its own login; better also behind Cloudflare Access)
#   sim-ros-<k>.<domain>   Zenoh of session slot k (users run: cloudflared access tcp ...)
# The orchestrator API is not published: only the platform's backend talks to it.
#
# Everything runs in the cloudflared image; files stay in cloudflared/ (not in git).
set -euo pipefail
cd "$(dirname "$0")/.."

DOMAIN=${1:?usage: $0 <domain>}
PREFIX=${SIM_TUNNEL_PREFIX:-sim-}
NAME=sim-server
IMAGE=cloudflare/cloudflared:2026.12.0
SLOTS=$(grep -E '^SIM_SLOTS=' .env 2>/dev/null | cut -d= -f2 || true)
SLOTS=${SLOTS:-8}
DIR=$PWD/cloudflared
mkdir -p "$DIR"

cf() {
  docker run --rm -i --user "$(id -u):$(id -g)" -e HOME=/work -e TUNNEL_ORIGIN_CERT=/work/.cloudflared/cert.pem \
    -v "$DIR":/work/.cloudflared "$IMAGE" "$@"
}

if [ ! -f "$DIR/cert.pem" ]; then
  echo "== Cloudflare login: open the link, choose $DOMAIN and authorize"
  cf tunnel login
fi

if [ ! -f "$DIR/$NAME.json" ]; then
  echo "== Creating tunnel $NAME"
  cf tunnel create --credentials-file "/work/.cloudflared/$NAME.json" "$NAME"
fi
TUNNEL_ID=$(sed -E 's/.*"TunnelID":"([^"]+)".*/\1/' "$DIR/$NAME.json")

hosts=("${PREFIX}desktop" "${PREFIX}poc" "${PREFIX}grafana")
{
  echo "# Written by scripts/cloudflare-tunnel.sh. Hostname -> service inside the stack."
  echo "tunnel: $TUNNEL_ID"
  echo "credentials-file: /etc/cloudflared/$NAME.json"
  echo "ingress:"
  echo "  - hostname: ${PREFIX}desktop.$DOMAIN"
  echo "    service: https://sim-proxy:443"
  echo "    originRequest: {noTLSVerify: true}   # the proxy's own certificate is self-signed"
  echo "  - hostname: ${PREFIX}poc.$DOMAIN"
  echo "    service: http://sim-poc-web:8090"
  echo "  - hostname: ${PREFIX}grafana.$DOMAIN"
  echo "    service: http://sim-grafana:3000"
  for ((k = 0; k < SLOTS; k++)); do
    # Zenoh port of slot k, published on the host; 172.31.0.1 is the host on the sim-edge network
    echo "  - hostname: ${PREFIX}ros-$k.$DOMAIN"
    echo "    service: tcp://172.31.0.1:$((41000 + k))"
    hosts+=("${PREFIX}ros-$k")
  done
  echo "  - service: http_status:404"
} >"$DIR/config.yml"
chmod 600 "$DIR"/*.json "$DIR"/cert.pem
chmod 644 "$DIR/config.yml"
echo "== Wrote cloudflared/config.yml (tunnel $TUNNEL_ID)"

for h in "${hosts[@]}"; do
  if out=$(cf tunnel route dns "$NAME" "$h.$DOMAIN" 2>&1); then
    echo "   DNS $h.$DOMAIN -> tunnel"
  else
    echo "   DNS $h.$DOMAIN NOT changed: $(echo "$out" | tail -1)"
  fi
done

cat <<EOF

== Done. Add to .env:
SIM_DESKTOP_URL=https://${PREFIX}desktop.$DOMAIN
SIM_ROS_TUNNEL_HOST=${PREFIX}ros-{slot}.$DOMAIN
SIM_TUNNEL_UID=$(id -u)
# and, for the video without open ports, the Cloudflare TURN key (see README):
# SIM_CF_TURN_KEY_ID=...
# SIM_CF_TURN_KEY_TOKEN=...

Then: docker compose --profile monitoring --profile tunnel up -d
PoC web: https://${PREFIX}poc.$DOMAIN    Grafana: https://${PREFIX}grafana.$DOMAIN
EOF
