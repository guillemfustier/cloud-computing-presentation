"""Orchestrator settings, read from environment variables with the SIM_ prefix (see .env.example)."""
import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


def _host_memory_mb() -> int:
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 16384


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SIM_", env_file=".env", extra="ignore")

    # Shared secret with the web platform's backend (Authorization: Bearer <token>)
    api_token: str

    # "docker" starts real containers; "mock" simulates them (no Docker, no GPU needed)
    backend: Literal["docker", "mock"] = "docker"

    database_url: str = "sqlite:///./data/orchestrator.db"
    environments_dir: Path = Path("./environments")

    # Address users connect to (IP or hostname of the server as seen from their network)
    public_host: str = "127.0.0.1"

    # Signs desktop access tokens and cookies. Empty: derived from api_token.
    secret_key: str = ""

    # Desktops: all behind the reverse proxy at https://<public_host>[:https_port]/
    https_port: int = 443
    # Public address of the desktops when they are reached some other way, e.g. through a
    # Cloudflare Tunnel: https://desktop.example.com. Empty: https://<public_host>[:https_port]
    desktop_url: str = ""
    access_token_ttl_s: int = 120  # the link the platform gives the user must be opened in time
    desktop_cookie_ttl_s: int = 12 * 3600  # browser login, also cut when the session stops
    # Directory the proxy (Traefik file provider) reads its routes from. None: no proxy (mock, tests).
    routes_dir: Path | None = None
    # Docker network shared by the proxy and the session containers
    sessions_network: str = "sim-sessions"
    # How the proxy reaches this service (forward auth and the /_sim/ pages)
    internal_url: str = "http://sim-orchestrator:8000"

    # Shared TURN server (coturn) for the WebRTC video, with time-limited credentials
    turn_port: int = 3478
    turn_protocol: Literal["tcp", "udp"] = "tcp"
    turn_secret: str = ""
    # Cloudflare's TURN, for users on the Internet when no router port is open (both optional).
    # Key made in the Cloudflare dashboard (Realtime > TURN): its id and its API token.
    cf_turn_key_id: str = ""
    cf_turn_key_token: str = ""
    # TURN credentials of a session are valid this long (Cloudflare allows at most 48 h)
    turn_credentials_ttl_s: int = 48 * 3600

    # Name of this machine among the GPU nodes ("local" on the main server)
    node_name: str = "local"
    # GPU node agent only (another machine): address its sessions' desktop and Zenoh are
    # published on, for the main server's proxy (e.g. its Tailscale IP). Empty on the main server:
    # the proxy reaches sessions by name on the sim-sessions network.
    publish_host: str = ""
    # Remote GPU nodes: how often the main server asks them for their state
    node_refresh_s: float = 15.0
    # ...and how often while one is not answering (unplugged, agent down): it stays listed as
    # offline and comes back by itself when it answers again
    node_offline_refresh_s: float = 60.0

    # Session slots. Slot k is reached on zenoh_port_base + k (the proxy forwards it to the
    # session's Zenoh router, on whichever node the session runs).
    slots: int = 8
    zenoh_port_base: int = 41000
    # Zenoh from the Internet through a Cloudflare Tunnel: hostname of slot k, "{slot}" replaced
    # (e.g. ros-{slot}.example.com). Users run cloudflared access tcp to it. Empty: not offered.
    ros_tunnel_host: str = ""

    # Admission control. Budgets default to the host totals minus a reserve for the host itself.
    cpu_budget: float = max(1.0, float((os.cpu_count() or 4) - 2))
    memory_budget_mb: int = max(1024, _host_memory_mb() - 4096)
    vram_margin_mb: int = 1024

    # Background loop
    reaper_enabled: bool = True
    reaper_interval_s: float = 5.0
    startup_timeout_s: float = 180.0
    expiring_warning_minutes: int = 5
    # Watched process inside sessions (Gazebo): how often to look, and how long after the
    # desktop is ready it may take to appear before it counts as down
    probe_interval_s: float = 15.0
    sim_start_grace_s: float = 120.0
    # Idle sessions (no browser on the desktop and no ROS 2 connection from outside) are stopped
    # after the session's limits.idle_timeout_minutes; session.idle_warning this long before
    idle_warning_minutes: int = 5
    # Environments with runtime.gpu_counts_as_activity: a session counts as used while one of its
    # compute processes kept the GPU at least this busy (SM %) within the last gpu_busy_window_s
    gpu_busy_threshold_pct: float = 10.0
    gpu_busy_window_s: float = 30.0
    # usage.tick event for every running session this often (0: only the final one at stop)
    usage_tick_minutes: int = 5
    # Size of persistent workspaces is measured this often while a session runs, and at stop
    workspace_measure_minutes: int = 5
    # Most processes plus threads one session may have (stops a fork bomb from taking the host)
    session_pids_limit: int = 4096

    # Training jobs (environments of kind training). Their sessions reach the S3 store at
    # training_store_url; the orchestrator reads progress and results there too. Empty: no
    # training jobs on this server.
    training_store_url: str = ""
    training_bucket: str = "training"
    training_access_key: str = ""
    training_secret_key: str = ""
    # A job's sessions are stopped after this long, whatever they are doing
    training_max_minutes: int = 240
    # Actor sessions that may fail in one job before it is marked failed
    training_max_actor_failures: int = 8

    # Webhooks to the web platform (optional)
    webhook_url: str | None = None
    webhook_secret: str = ""
    webhook_max_attempts: int = 8

    # Defaults passed to desktop sessions
    timezone: str = "Europe/Madrid"
    desktop_width: int = 1600
    desktop_height: int = 900

    # Mock backend: seconds until a fake session becomes ready
    mock_startup_s: float = 2.0

    @property
    def signing_key(self) -> bytes:
        import hashlib

        return (self.secret_key or hashlib.sha256(b"sim-signing:" + self.api_token.encode()).hexdigest()).encode()

    @property
    def public_url(self) -> str:
        if self.desktop_url:
            return self.desktop_url.rstrip("/")
        port = "" if self.https_port == 443 else f":{self.https_port}"
        return f"https://{self.public_host}{port}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
