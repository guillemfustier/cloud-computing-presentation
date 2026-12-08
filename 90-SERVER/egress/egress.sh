#!/bin/sh
# Sessions may not open connections to the Internet or the local network: only answer the
# connections made to them (proxy, Zenoh, TURN) and reach the server itself (TURN). A user's code
# cannot download anything, attack other machines, or send data out.
#
# Rules go in Docker's DOCKER-USER chain (host firewall, iptables-nft) for traffic coming from the
# sessions bridge. Traffic to the server's own addresses (TURN at SIM_PUBLIC_HOST) does not go
# through the FORWARD chain, so it is not affected. DNS still works (Docker answers it).
#
#   SIM_SESSIONS_BRIDGE   bridge interface of the sessions network (compose.yaml)
#   SIM_EGRESS_ALLOW      optional, comma-separated destinations sessions may reach
#                         (e.g. a package mirror: 10.0.0.5/32,10.0.1.0/24)
#
# Rules are checked again every minute (and put back if Docker or someone removed them). They are
# left in place when this container stops: stopping it does not open the network.
set -eu
BRIDGE=${SIM_SESSIONS_BRIDGE:-sim-sessions0}
CHAIN=SIM-EGRESS

apply() {
  iptables -N "$CHAIN" 2>/dev/null || true
  iptables -F "$CHAIN"
  iptables -A "$CHAIN" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
  iptables -A "$CHAIN" -o "$BRIDGE" -j RETURN    # between containers of the same network
  for net in $(echo "${SIM_EGRESS_ALLOW:-}" | tr ',' ' '); do
    iptables -A "$CHAIN" -d "$net" -j RETURN
  done
  iptables -A "$CHAIN" -j REJECT --reject-with icmp-admin-prohibited
  iptables -C DOCKER-USER -i "$BRIDGE" -j "$CHAIN" 2>/dev/null ||
    iptables -I DOCKER-USER 1 -i "$BRIDGE" -j "$CHAIN"
  echo "$(date -u +%FT%TZ) egress rules applied to $BRIDGE (allowed: ${SIM_EGRESS_ALLOW:-none})"
}

until iptables -nL DOCKER-USER >/dev/null 2>&1; do echo "waiting for Docker's DOCKER-USER chain"; sleep 5; done
apply
trap 'exit 0' TERM INT
while sleep 60 & wait $!; do
  if ! iptables -C DOCKER-USER -i "$BRIDGE" -j "$CHAIN" 2>/dev/null ||
     ! iptables -S "$CHAIN" | grep -q REJECT; then
    apply
  fi
done
