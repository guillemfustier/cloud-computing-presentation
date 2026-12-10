# Firewall for the sessions network: see egress.sh
FROM alpine:3.20
RUN apk add --no-cache iptables
COPY egress.sh /usr/local/bin/egress
ENTRYPOINT ["/bin/sh", "/usr/local/bin/egress"]
