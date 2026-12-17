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
# Names (app name SIM_TUNNEL_APP, default "simcloud"):
#   simcloud.<domain>            the web: cloud console (91-WEB-POC serves it), the first PoC page
#                                at /poc/, and Grafana at /grafana/ (its own login)
#   simcloud-desktop.<domain>    desktops (reverse proxy). A name of its own, not a path of the web:
#                                what runs in a session must not share the web's origin, and Selkies
#                                expects to be at the root
#   simcloud-api.<domain>        user service (simcloud-auth-orchestrator)
#   simcloud-ros-<k>.<domain>    Zenoh of session slot k (users run: cloudflared access tcp ...)
# One level below the domain, joined with "-": Cloudflare's free certificate covers *.<domain> only.
# The orchestrator API is not published: only the platform's backend talks to it.
#
# Everything runs in the cloudflared image; files stay in cloudflared/ (not in git).
set -euo pipefail
cd "$(dirname "$0")/.."

DOMAIN=${1:?usage: $0 <domain>}
APP=${SIM_TUNNEL_APP:-simcloud}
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

hosts=("$APP" "$APP-desktop" "$APP-api")
{
  echo "# Written by scripts/cloudflare-tunnel.sh. Hostname -> service inside the stack."
  echo "tunnel: $TUNNEL_ID"
  echo "credentials-file: /etc/cloudflared/$NAME.json"
  echo "ingress:"
  echo "  - hostname: $APP.$DOMAIN"
  echo "    path: ^/grafana(/|\$)"
  echo "    service: http://sim-grafana:3000"
  echo "  - hostname: $APP.$DOMAIN"
  echo "    service: http://sim-poc-web:8090"
  echo "  - hostname: $APP-desktop.$DOMAIN"
  echo "    service: https://sim-proxy:443"
  echo "    originRequest: {noTLSVerify: true}   # the proxy's own certificate is self-signed"
  echo "  - hostname: $APP-api.$DOMAIN"
  echo "    service: http://simcloud-api:8080"
  for ((k = 0; k < SLOTS; k++)); do
    # Zenoh port of slot k, published on the host; 172.31.0.1 is the host on the sim-edge network
    echo "  - hostname: $APP-ros-$k.$DOMAIN"
    echo "    service: tcp://172.31.0.1:$((41000 + k))"
    hosts+=("$APP-ros-$k")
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
SIM_DESKTOP_URL=https://$APP-desktop.$DOMAIN
SIM_ROS_TUNNEL_HOST=$APP-ros-{slot}.$DOMAIN
SIM_GRAFANA_URL=https://$APP.$DOMAIN/grafana/
SIM_TUNNEL_UID=$(id -u)
# and, for the video without open ports, the Cloudflare TURN key (see README):
# SIM_CF_TURN_KEY_ID=...
# SIM_CF_TURN_KEY_TOKEN=...

Then: docker compose --profile monitoring --profile tunnel up -d
Web: https://$APP.$DOMAIN    Grafana: https://$APP.$DOMAIN/grafana/
EOF
