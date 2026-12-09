"""TURN servers for the WebRTC video of a desktop, as one RTC config per session.

The orchestrator writes it into the container (/tmp/rtc.json, read by Selkies), and Selkies gives
the same list to the browser. Up to two TURN servers, ICE uses whichever works:

  * the shared coturn of this server (SIM_TURN_SECRET): users on the LAN or Tailscale.
  * Cloudflare's TURN (SIM_CF_TURN_KEY_ID + SIM_CF_TURN_KEY_TOKEN): users on the Internet when
    no port of the router is open. Both ends (browser and session) connect out to Cloudflare.

Credentials are made per session, valid for its maximum length, and Cloudflare's are revoked when
the session stops.
"""
import base64
import hashlib
import hmac
import json
import logging
import time

import httpx

from .config import Settings

log = logging.getLogger(__name__)

CF_API = "https://rtc.live.cloudflare.com/v1/turn/keys"
CF_MAX_TTL_S = 48 * 3600
# Of the URLs Cloudflare offers, the ones kept: UDP (best), TCP, and TLS on 443 for networks that
# only let HTTPS out. Fewer servers also means fewer TURN allocations per session.
CF_KEEP = (
    "turn:turn.cloudflare.com:3478?transport=udp",
    "turn:turn.cloudflare.com:3478?transport=tcp",
    "turns:turn.cloudflare.com:443?transport=tcp",
)


class IceConfig:
    def __init__(self, settings: Settings, http: httpx.Client | None = None):
        self.s = settings
        self.http = http or httpx.Client(timeout=10)

    @property
    def cloudflare(self) -> bool:
        return bool(self.s.cf_turn_key_id and self.s.cf_turn_key_token)

    def make(self, session_id: str, ttl_s: int, coturn: bool = True) -> tuple[str | None, str | None]:
        """RTC config JSON for one session (None: no TURN configured) and the Cloudflare username
        to revoke at the end (None: Cloudflare not used). coturn=False for sessions on another
        GPU node: ours only relays to this machine's sessions."""
        servers: list[dict] = []
        if self.s.turn_secret and coturn:
            servers.append(self._coturn(session_id, ttl_s))
        cf_user = None
        if self.cloudflare:
            try:
                server = self._cloudflare(ttl_s)
                servers.append(server)
                cf_user = server["username"]
            except Exception as e:  # the desktop still works on the LAN
                log.warning("Cloudflare TURN credentials for %s failed: %s", session_id, e)
        if not servers:
            return None, None
        config = {"lifetimeDuration": f"{ttl_s}s", "iceTransportPolicy": "all", "iceServers": servers}
        return json.dumps(config, indent=2), cf_user

    def revoke(self, username: str) -> None:
        if not self.cloudflare:
            return
        try:
            r = self.http.post(
                f"{CF_API}/{self.s.cf_turn_key_id}/credentials/{username}/revoke",
                headers={"Authorization": f"Bearer {self.s.cf_turn_key_token}"},
            )
            if r.status_code >= 400:
                log.warning("Cloudflare TURN revoke returned %s", r.status_code)
        except httpx.HTTPError as e:
            log.warning("Cloudflare TURN revoke failed: %s", e)

    def _coturn(self, session_id: str, ttl_s: int) -> dict:
        # coturn --use-auth-secret: user "<expiry>:<name>", password base64(HMAC-SHA1(secret, user))
        user = f"{int(time.time()) + ttl_s}:{session_id}"
        password = base64.b64encode(hmac.new(self.s.turn_secret.encode(), user.encode(), hashlib.sha1).digest()).decode()
        host, port = self.s.public_host, self.s.turn_port
        return {
            "urls": [f"turn:{host}:{port}?transport={self.s.turn_protocol}"],
            "username": user,
            "credential": password,
        }

    def _cloudflare(self, ttl_s: int) -> dict:
        r = self.http.post(
            f"{CF_API}/{self.s.cf_turn_key_id}/credentials/generate-ice-servers",
            headers={"Authorization": f"Bearer {self.s.cf_turn_key_token}"},
            json={"ttl": min(ttl_s, CF_MAX_TTL_S)},
        )
        r.raise_for_status()
        ice = r.json()["iceServers"]
        for server in ice if isinstance(ice, list) else [ice]:
            if "username" in server:
                urls = server["urls"] if isinstance(server["urls"], list) else [server["urls"]]
                kept = [u for u in urls if u in CF_KEEP] or urls
                return {"urls": kept, "username": server["username"], "credential": server["credential"]}
        raise ValueError("no TURN server in Cloudflare's answer")
