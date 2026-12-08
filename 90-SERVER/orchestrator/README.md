# Orchestrator

REST service that creates, watches and destroys simulation sessions on the GPU server. It replaces `99-CODE-DEMO/run.sh`. Design and reasons: [`../README.md`](../README.md). API contract: [`../openapi.yaml`](../openapi.yaml). The running service also serves its own interactive docs at `/docs`.

Stack: Python 3.12, FastAPI, SQLAlchemy (SQLite), Docker SDK, NVML. It runs in a container, like everything else on the server: nothing is installed on the host.

## Code map

| File | What it does |
|---|---|
| `src/orchestrator/main.py` | HTTP API, service-token check, error format |
| `src/orchestrator/service.py` | Session lifecycle: admission control, launch, stop, expiry, queue, cleanup of orphan containers, watching Gazebo inside sessions |
| `src/orchestrator/catalog.py` | Loads `../environments/*.yaml` |
| `src/orchestrator/routes.py` | Writes the reverse proxy's routes (Traefik files): one per session, routed by cookie |
| `src/orchestrator/tokens.py` | Desktop access tokens (JWT) and cookies, signed with HMAC-SHA256 |
| `src/orchestrator/backends/docker_backend.py` | Real sessions: one container per session on the `sim-sessions` network, Zenoh port by slot, GPU through NVML |
| `src/orchestrator/backends/mock_backend.py` | Fake sessions, no Docker or GPU (tests, and for the web team) |
| `src/orchestrator/db.py` | Tables: `sessions` and `events` (outbox for webhooks) |
| `src/orchestrator/webhooks.py` | Sends events to the platform, signed with HMAC-SHA256, with retries |
| `src/orchestrator/config.py` | All settings (`SIM_*` environment variables) |

## Run the tests

No Python needed on the host:

```bash
cd 90-SERVER
docker run --rm -v "$PWD":/src:ro python:3.12-slim sh -c "cp -r /src /w && cd /w/orchestrator && pip install -q '.[dev]' && pytest -q"
```

## Run it for the web team (mock mode)

Fake sessions that become "running" after 2 seconds. No GPU and no session image needed. Access tokens are issued as usual, but the link leads nowhere (no desktop behind it):

```bash
cd 90-SERVER
cp .env.example .env          # set SIM_API_TOKEN, and SIM_BACKEND=mock
docker compose up -d --build orchestrator     # proxy and TURN are not needed for fake sessions
curl -H "Authorization: Bearer <token>" http://127.0.0.1:8000/v1/environments
```

Interactive docs: <http://127.0.0.1:8000/docs>.

## Run it for real

1. Build the session image (once, a few minutes, about 16 GB):

   ```bash
   docker build -t selkies-ros 99-CODE-DEMO
   docker build -t sim-desktop:0.4 90-SERVER/images/sim-desktop
   ```

2. Configure and start:

   ```bash
   cd 90-SERVER
   cp .env.example .env          # SIM_API_TOKEN, SIM_TURN_SECRET, SIM_BACKEND=docker, SIM_PUBLIC_HOST=<server IP>
   docker compose up -d --build  # orchestrator, proxy (Traefik, 443), TURN (coturn), egress firewall
   docker compose logs -f
   ```

3. Try a session:

   ```bash
   T=<token>
   curl -s -H "Authorization: Bearer $T" -H 'Content-Type: application/json' \
     -X POST http://127.0.0.1:8000/v1/sessions \
     -d '{"user_id":"test","environment_id":"gazebo-diff-drive","limits":{"max_duration_minutes":60,"idle_timeout_minutes":15}}'
   # wait until "status": "running"
   curl -s -H "Authorization: Bearer $T" http://127.0.0.1:8000/v1/sessions/<id>
   # link to open the desktop (once, within 2 minutes); the browser warns about the
   # self-signed certificate the first time
   scripts/desktop-link.sh <id>
   curl -s -H "Authorization: Bearer $T" -X DELETE http://127.0.0.1:8000/v1/sessions/<id>
   ```

   ROS 2 from another machine, with the session's `ros.zenoh_config_override`:

   ```bash
   export RMW_IMPLEMENTATION=rmw_zenoh_cpp
   export ZENOH_CONFIG_OVERRIDE='<ros.zenoh_config_override>'
   ros2 topic list
   ```

Containers created by the orchestrator are named `sim-<session id>` and carry the label `sim.managed=true`. The orchestrator removes any container with that label that no active session owns, so do not use that label for anything else.

## Ports

| Port | What | Protocol |
|---|---|---|
| 443 | Every desktop, through the proxy | TCP |
| 3478 | Shared TURN (video) | TCP and UDP |
| 49160 … 49359 | TURN relay | UDP |
| 41000 + k | Zenoh router of the session in slot `k` (0 … `SIM_SLOTS`-1), with login | TCP |
| 8000 | Orchestrator API (bound to 127.0.0.1 by default), only for the platform | TCP |

The orchestrator writes the proxy's routes to the `routes` volume (`_base.yml` plus one `ses_<id>.yml` per session) and removes them when sessions stop. Session containers join the `sim-sessions` network (172.30.0.0/16, bridge `sim-sessions0`); coturn only relays there and to the server itself.

Sessions cannot open connections to the Internet or the LAN: the `egress` service (host network, `NET_ADMIN`) puts a `SIM-EGRESS` chain in Docker's `DOCKER-USER` chain for traffic from `sim-sessions0`. Allowed: answers to connections made to the session, other containers of the network (the proxy), the server itself (TURN), DNS, and the CIDRs in `SIM_EGRESS_ALLOW`. See the rules with `docker exec sim-egress iptables -S SIM-EGRESS`. They stay when the service stops (it does not fail open); they go away when the host reboots, and the service puts them back when Docker starts it.

Each session container runs as `ubuntu` with no capabilities (`cap_drop: ALL`), `no-new-privileges`, at most `SIM_SESSION_PIDS_LIMIT` processes and threads (4096; a Gazebo session uses about 300) and no way to become root (see `images/sim-desktop/Dockerfile`).

## Monitoring

```bash
docker compose --profile monitoring up -d     # adds Prometheus and cAdvisor
```

Prometheus at <http://127.0.0.1:9090> (only from the server itself). It reads the orchestrator's `/metrics` and cAdvisor. Useful queries:

| Query | What |
|---|---|
| `sim_sessions{status="running"}` | Sessions running |
| `sim_gpu_memory_free_bytes / 2^20` | Free VRAM (MiB) |
| `sim_memory_reserved_bytes / sim_memory_budget_bytes` | Share of the RAM budget in use |
| `sim_session_desktop_connected` | Sessions with a browser on the desktop |
| `rate(container_cpu_usage_seconds_total{name=~"sim-ses_.*"}[1m])` | CPUs used by each session |
| `container_memory_working_set_bytes{name=~"sim-ses_.*"} / 2^30` | RAM of each session (GiB) |

## Verified

- 37 tests with the mock backend (lifecycle, slots, limits, queue, VRAM admission, expiry, crashes, orphan cleanup, usage, webhooks, simulator watch, database upgrade, access tokens and cookies, proxy routes, idle stop, usage ticks, metrics, workspaces, catalogue reload).
- End-to-end on the RTX 3060 server (2026-12-07), orchestrator started with `docker compose`:
  - `gazebo-diff-drive` session `running` about 17 s after `POST /sessions`. Desktop on `https://<server>:40000/` answers 401 without credentials and 200 with the returned ones.
  - The world opens by itself when the desktop starts (KDE autostart with `SIM_WORLD`), with the `ros_gz_bridge`. Gazebo renders on the GPU (real-time factor ~100 %).
  - ROS 2 from outside the session (a client container on the host network, as a user's laptop would do): local `rmw_zenohd` connected to `tcp/<server>:41000`, `ros2 topic list` shows `/clock /cmd_vel /odom`, publishing `/cmd_vel` moves the car (x from 0 to 3.4 m).
  - A second session (`unitree-go2-park`, another user) at the same time on slot 1 (ports 40001 / 41001).
  - Restarting the orchestrator with both sessions alive: they stay `running`, nothing is removed.
  - `DELETE` stops and removes both containers and the usage is recorded.
- Simulator watch on the same server (2026-12-08):
  - Gazebo seen alive (`simulator.state: ok`) as soon as the session is `running`.
  - `pkill` of `gz sim` inside the session: `down` with `cause: exited` within 15 s, the session stays `running`. Started again from inside: `ok` and `session.simulator_up`.
  - Go2 session with a 1000 MB RAM cap: the kernel kills Gazebo for memory, the container (and desktop) stays up, and the orchestrator reports `down` with `cause: out_of_memory`, `oom_kills: 1`.
  - The database from the previous run got the new columns by itself on startup.

- Phase 2 on the same server (2026-12-08), `docker compose` with orchestrator + Traefik + coturn:
  - Session `running` in about 15 s. Only its Zenoh port is published (41000); no TURN server inside the container.
  - `https://<server>/` without cookie: 404 "no desktop here". The access-token link: 303 and cookie, then `/` serves the Selkies page (200). The same link a second time: 401. A hand-made cookie with the session id: 401.
  - Selkies' `/turn` returns time-limited credentials for the shared coturn (`turn:<server>:3478?transport=tcp`).
  - coturn with `turnutils_uclient`: relay to a container on `sim-sessions` works (0 packets lost); to the default Docker network: `403 Forbidden IP`; wrong secret: allocation refused.
  - ROS 2 from outside with `ros.zenoh_config_override` (client mode, no local router): `/odom` received, `/cmd_vel` moves the car (x from 0 to 1.87 m). Wrong password: rejected. Gazebo inside the session keeps working (its nodes log in with the same credentials).
  - Desktop with Gazebo seen in Chrome through `https://<server>/` with the access-token link (browser on the server itself). coturn logged no allocation from that browser: on the same machine WebRTC reaches the container directly. From another computer on the LAN the desktop works too: the video goes through the shared coturn (the container's address, 172.30.x, is not reachable from that computer; coturn's log shows it relaying and refusing, as configured, to relay towards the client's own addresses).
  - Selkies accepts **one viewer per desktop**: while the desktop is open in one browser, a second one stays in "Connection error, retry" (Selkies log: `Invalid uid '1'`). Closing the first tab frees it.

- Phase 3 on the same server (2026-12-08):
  - Who is connected, as `connections` in the session: `ros: 2` while a ROS 2 node outside is subscribed, `0` when it leaves; `desktop: true` while a browser (a WebSocket to the signalling through the proxy, with the cookie of a real link) is connected, `false` when it closes. Found on the way: Selkies always keeps 2 connections to its own signalling, so the browser is detected by its connection to nginx from the proxy instead.
  - Session with `idle_timeout_minutes: 3` (and, for the test, `usage.tick` every minute and the warning 1 minute before): browser connected until 15:33:36, `session.idle_warning` at 15:35:36 with `stops_at` 15:36:34, stopped with `stop_reason: idle` at 15:36:48, container removed.
  - `usage.tick` of that session: 1.013 + 4 × 1.012 + 0.437 = 5.498 minutes, equal to the total in `session.stopped`.
  - Prometheus (profile `monitoring`) reads `/metrics` and cAdvisor: free VRAM, sessions by status, CPU and RAM of each session container (about 1.45 GiB each). cAdvisor 0.49 cannot read Docker 29's containers (`failed to identify the read-write layer`); 0.55.1 can.

- Phase 4 on the same server (2026-12-08):
  - User `ana@uji.es` (an id with `@`, the volume is `sim-ws-<hash>`), session in `gazebo-shapes` with `persistent_workspace`: `~/workspace` owned by `ubuntu`, writes `src/my_robot/node.py` and 20 MB of data. Stop: size measured, 21 MB.
  - Next session of the same user in another environment (`gazebo-diff-drive`): same files, same owner. `DELETE /users/…/workspace` while it runs: 409 `workspace_in_use`.
  - 40 MB more with a 50 MB quota: `workspace.over_quota` with `size_mb: 61`; the session was not affected.
  - `DELETE /users/…/workspace` after the session: 204, Docker volume gone, then 404.
  - `POST /environments/reload`: the five environments, all `available`.

- Hardening on the same server (2026-12-08), image `sim-desktop:0.4`:
  - Inside a session: `sudo-root` gone, `su` refused, no setuid/setgid program left (`sudo` is the base image's fakeroot: says uid 0, can do nothing). `CapEff: 0`, `NoNewPrivs: 1`, `pids` limit 4096 (Gazebo session: 283).
  - Egress: `https://github.com` and the LAN router (192.168.10.1) unreachable; DNS, the proxy (same network) and TURN on the server reachable.
  - Gazebo starts, ROS 2 from outside lists `/clock /cmd_vel /odom`, Selkies' gamepad files are created (the base entrypoint needed root for them; patched). Desktop seen and used (keyboard, mouse) in Chrome through the proxy.

## Measurements (RTX 3060, 16 GB RAM host)

| Session | VRAM (nvidia-smi) | RAM | CPU |
|---|---|---|---|
| `gazebo-diff-drive` | gz gui 318 MiB | ~1.7 GB | ~1.4 cores |
| `unitree-go2-park` | gz server 146 + gui 347 MiB | ~2.3 GB | ~1.8 cores |

With two sessions running, `/capacity` showed no environment available: the limit was **RAM** (the budget reserves the per-session caps, 4 + 6 GB of ~11.8 GB), not the GPU (10 GB VRAM still free). On this host, RAM is the bottleneck. The server will get 32 GB (about 4–5 sessions with the current caps; then the CPU, 16 threads, is the limit); the budget is read from the host at startup, so nothing needs changing. The caps could be lowered towards the measured values (for example 3 GB / 4 GB) to fit 3–4 sessions, at the risk of a session being killed if it goes over.
