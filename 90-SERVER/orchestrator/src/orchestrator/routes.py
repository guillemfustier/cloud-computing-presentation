"""Routes of the reverse proxy (Traefik, file provider), written by the orchestrator.

Everything is served at https://<server>/. Which desktop a request reaches is decided by the
`sim_session` cookie, set by /_sim/enter when the user opens the link with an access token:

  /_sim/...                  -> orchestrator (enter, no-session page)            priority 1000
  cookie sim_session=<id>.*  -> container sim-<id>:8080, after forward auth       priority 100
  anything else              -> orchestrator "no session" page                     priority 1

Forward auth (/_sim/auth) checks the cookie's signature, expiry and that the session is running,
so a hand-made cookie with someone else's session id gets nowhere. The proxy also sends the
desktop's own login (random per session) so Selkies keeps its password check as a second layer:
the session containers share a network and must not be able to open each other's desktops.

Zenoh (ROS 2) also goes through the proxy, as plain TCP: entry point "zenoh-<k>" (port 41000+k,
compose.yaml) forwards to the Zenoh router of the session in slot k, on whichever GPU node it runs.

Files are written atomically (temporary file + rename) so Traefik never reads half a file.
"""
import base64
import os
import re
from pathlib import Path

import yaml

BASE_FILE = "_base.yml"
COOKIE = "sim_session"
_SESSION_FILE = re.compile(r"^(ses_[0-9a-f]+)\.yml$")


class Routes:
    def __init__(self, directory: Path | None, internal_url: str):
        self.dir = directory
        self.internal_url = internal_url.rstrip("/")

    @property
    def enabled(self) -> bool:
        return self.dir is not None

    def _write(self, name: str, config: dict) -> None:
        assert self.dir is not None
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / f".{name}.tmp"
        tmp.write_text("# Written by the orchestrator. Do not edit.\n" + yaml.safe_dump(config, sort_keys=False))
        os.replace(tmp, self.dir / name)

    def write_base(self) -> None:
        if not self.enabled:
            return
        tls = {}
        self._write(
            BASE_FILE,
            {
                "http": {
                    "routers": {
                        "sim-pages": {
                            "rule": "PathPrefix(`/_sim/`)",
                            "priority": 1000,
                            "entryPoints": ["websecure"],
                            "service": "sim-orchestrator",
                            "tls": tls,
                        },
                        "sim-no-session": {
                            "rule": "PathPrefix(`/`)",
                            "priority": 1,
                            "entryPoints": ["websecure"],
                            "middlewares": ["sim-no-session"],
                            "service": "sim-orchestrator",
                            "tls": tls,
                        },
                    },
                    "middlewares": {
                        "sim-auth": {"forwardAuth": {"address": f"{self.internal_url}/_sim/auth"}},
                        "sim-no-session": {"replacePath": {"path": "/_sim/no-session"}},
                    },
                    "services": {
                        "sim-orchestrator": {"loadBalancer": {"servers": [{"url": self.internal_url}]}},
                    },
                }
            },
        )

    def add(self, session_id: str, desktop_url: str, desktop_user: str, desktop_password: str, zenoh_address: str | None = None, slot: int | None = None) -> None:
        if not self.enabled:
            return
        basic = base64.b64encode(f"{desktop_user}:{desktop_password}".encode()).decode()
        config: dict = {
            "http": {
                "routers": {
                    session_id: {
                        "rule": f"HeaderRegexp(`Cookie`, `(^|;\\s*){COOKIE}={session_id}\\.`)",
                        "priority": 100,
                        "entryPoints": ["websecure"],
                        "middlewares": ["sim-auth@file", f"{session_id}-login"],
                        "service": session_id,
                        "tls": {},
                    }
                },
                "middlewares": {
                    f"{session_id}-login": {"headers": {"customRequestHeaders": {"Authorization": f"Basic {basic}"}}}
                },
                "services": {session_id: {"loadBalancer": {"servers": [{"url": desktop_url}]}}},
            }
        }
        if zenoh_address and slot is not None:
            config["tcp"] = {
                "routers": {session_id: {"entryPoints": [f"zenoh-{slot}"], "rule": "HostSNI(`*`)", "service": session_id}},
                "services": {session_id: {"loadBalancer": {"servers": [{"address": zenoh_address}]}}},
            }
        self._write(f"{session_id}.yml", config)

    def remove(self, session_id: str) -> None:
        if self.enabled:
            (self.dir / f"{session_id}.yml").unlink(missing_ok=True)

    def sessions(self) -> set[str]:
        if not self.enabled or not self.dir.is_dir():
            return set()
        return {m.group(1) for p in self.dir.iterdir() if (m := _SESSION_FILE.match(p.name))}
