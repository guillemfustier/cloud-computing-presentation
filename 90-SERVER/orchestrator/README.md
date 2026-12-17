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
| `src/orchestrator/ice.py` | TURN servers of each session (`/tmp/rtc.json` in the container): our coturn and, if configured, Cloudflare's, with credentials per session |
| `src/orchestrator/tokens.py` | Desktop access tokens (JWT) and cookies, signed with HMAC-SHA256 |
| `src/orchestrator/backends/docker_backend.py` | Real sessions: one container per session on the `sim-sessions` network, Zenoh port by slot, GPU through NVML |
| `src/orchestrator/nodes.py` | GPU machines: this one (`local`) and the extra ones, with their state |
| `src/orchestrator/backends/remote_backend.py` | Sessions on an extra GPU machine, through its node agent (HTTP) |
| `src/orchestrator/agent.py` | Node agent: runs on each extra machine, the same Docker backend behind a token |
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

1. Build the session image (once, a few minutes, about 18 GB; it compiles Stonefish):

   ```bash
   docker build -t selkies-ros 99-CODE-DEMO
   docker build -t sim-desktop:0.5 90-SERVER/images/sim-desktop
   ```

   For the geoinformatics environments (`geo-*`), also (about 15 GB, needs Internet at build time; sessions have none):

   ```bash
   docker build -t geo-desktop:0.1 90-SERVER/images/geo-desktop
   ```

   Environments whose image is missing show `available: false`. Extra GPU machines need the image too, and their node agent updated together with the server (the probe now reports `gpu_busy`).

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
| 41000 + k | Zenoh router of the session in slot `k` (0 … `SIM_SLOTS`-1), with login. The proxy listens and forwards to the session, on whichever GPU machine it runs | TCP |
| 8000 | Orchestrator API (bound to 127.0.0.1 by default), only for the platform | TCP |

The orchestrator writes the proxy's routes to the `routes` volume (`_base.yml` plus one `ses_<id>.yml` per session) and removes them when sessions stop. Session containers join the `sim-sessions` network (172.30.0.0/16, bridge `sim-sessions0`); coturn only relays there and to the server itself.

Sessions cannot open connections to the Internet or the LAN: the `egress` service (host network, `NET_ADMIN`) puts a `SIM-EGRESS` chain in Docker's `DOCKER-USER` chain for traffic from `sim-sessions0`. Allowed: answers to connections made to the session, other containers of the network (the proxy), the server itself (TURN), DNS, and the CIDRs in `SIM_EGRESS_ALLOW`. See the rules with `docker exec sim-egress iptables -S SIM-EGRESS`. They stay when the service stops (it does not fail open); they go away when the host reboots, and the service puts them back when Docker starts it.

Each session container runs as `ubuntu` with no capabilities (`cap_drop: ALL`), `no-new-privileges`, at most `SIM_SESSION_PIDS_LIMIT` processes and threads (4096; a Gazebo session uses about 300) and no way to become root (see `images/sim-desktop/Dockerfile`).

## Access from the Internet (Cloudflare)

Optional: lets users outside the LAN in without opening router ports. Needs a domain whose DNS is on Cloudflare.

1. Tunnel (once): `scripts/cloudflare-tunnel.sh example.com`. It logs in to Cloudflare (open the link it prints), creates the tunnel `sim-server`, writes `cloudflared/config.yml` (not in git) and adds the DNS names `simcloud` (the web, with Grafana at `/grafana/`), `simcloud-desktop`, `simcloud-api` and `simcloud-ros-0` … `simcloud-ros-7` (`SIM_TUNNEL_APP` changes the `simcloud` part). It prints the lines for `.env` (`SIM_DESKTOP_URL`, `SIM_ROS_TUNNEL_HOST`, `SIM_GRAFANA_URL`, `SIM_TUNNEL_UID`).
2. Video: in the Cloudflare dashboard, Realtime → TURN Server → create a key. Put its id and API token in `.env` as `SIM_CF_TURN_KEY_ID` and `SIM_CF_TURN_KEY_TOKEN`.
3. `docker compose --profile monitoring --profile tunnel up -d`.

What changes:

- Desktop links and `desktop.url` use `SIM_DESKTOP_URL` (`https://simcloud-desktop.example.com/`, real certificate from Cloudflare). Opening them from the LAN also goes through Cloudflare; the old `https://<server>/` keeps working on the LAN.
- Each session's TURN list has our coturn (LAN) and Cloudflare's (Internet); WebRTC picks one that works. Without the key, outside users get the page but no video.
- `ros.tunnel` in the session (API) has the command for the user's machine (`cloudflared access tcp --hostname sim-ros-<slot>.example.com --url 127.0.0.1:7447`) and the `ZENOH_CONFIG_OVERRIDE` to use with it.
- The egress service lets sessions reach `turn.cloudflare.com` on ports 3478 (UDP/TCP) and 443 (TCP) only, and looks its addresses up again every minute.
- Grafana: protect `simcloud.<domain>/grafana/` with Cloudflare Access (Zero Trust → Access → Applications) if it should not be open to anyone who has the password.

## Extra GPU machines

More PCs with a GPU can run sessions for this server. Users notice nothing: they still use this server's addresses (web, desktops, Zenoh ports), and the orchestrator puts each new session on the machine with the most RAM left among those where it fits. They can be on the same LAN or anywhere on the Internet.

How it works:

- Each extra machine runs the **node agent** (`node/compose.yaml`): the orchestrator's code in agent mode, driving that machine's Docker behind a token, plus the same egress firewall. The main server keeps the database, the queue, the routes and the events.
- The **proxy** of this server forwards the desktop (HTTP) and Zenoh (TCP, port 41000+slot) to the session's container on its machine, where both are published only on the address the main server reaches it on.
- **Video** of sessions on other machines goes through Cloudflare's TURN, straight from that machine (our coturn only relays inside this one). So extra machines need `SIM_CF_TURN_KEY_ID` set here, and their own upload carries their sessions' video.
- **Reaching them**: same LAN, its LAN IP. Elsewhere, **Tailscale** between the GPU machines only (users never need it): the main server and each machine join your tailnet with the `tailscale` compose profile (tags `tag:gpu-main` and `tag:gpu-node`), and the agent listens on its Tailscale IP. Works behind NAT and CGNAT, no router ports.
- A machine that stops answering keeps its sessions as they are (not taken for crashed) and gets no new ones; Grafana and `scripts/add-node.sh` show it as offline. When it is back, everything continues. A session whose time ends meanwhile is closed; its container is removed when the machine answers again.
- A user's persistent workspace lives on the machine of their first session with it: their next sessions go to that machine.

### Add one

Step by step, for the PC's owner and for this server's owner: [`../node/README.md`](../node/README.md) (it can be sent as is). In short: the PC installs the NVIDIA driver, Docker and the NVIDIA Container Toolkit, runs `scripts/node-setup.sh <name>` (with a Tailscale key tagged `tag:gpu-node` if it is not on this network), and this server runs the `scripts/add-node.sh` line it prints.

Lower `SIM_CPU_BUDGET` / `SIM_MEMORY_BUDGET_MB` in the machine's `node/.env` to leave room for its owner (defaults: all CPUs but 2, all RAM but 4 GB). After changing the session image, build it on every machine (`scripts/node-setup.sh` again).

Tailscale access rules: [`../node/tailscale-policy.hujson`](../node/tailscale-policy.hujson). This server (`tag:gpu-main`) reaches only the agents (8001) and session ports (32768–60999) of the extra machines (`tag:gpu-node`), and they reach nothing: not this server, not each other, not your devices. No machine shares its LAN (no subnet routes) and Tailscale does not touch the hosts' DNS. Users' devices are not in the tailnet.

Trust: whoever has root on an extra machine can see the sessions running there (screens, files of the workspaces stored there). Only add machines of people you trust with your users' sessions.

Not covered yet: per-session CPU, RAM and network graphs only for sessions on the main server (cAdvisor runs here); the extra machines' own CPU/RAM/disk are not in Grafana (only what the orchestrator reports: budgets, sessions, GPU).

## Monitoring

```bash
docker compose --profile monitoring up -d     # Prometheus, cAdvisor, node-exporter and Grafana
```

**Grafana** at <http://127.0.0.1:3000/grafana/>, and through the tunnel at `https://simcloud.<domain>/grafana/` (user `admin`, password `SIM_GRAFANA_PASSWORD` in `.env`; `SIM_GRAFANA_BIND=0.0.0.0` opens it to the LAN). It opens on the **GPU server** dashboard:

- **Server**: sessions running and queued, slots, GPU memory / temperature / power / use and video encoder, host CPU, RAM, disk and network.
- **Sessions**: a table of running sessions (user, environment, desktop open, ROS clients, CPU, RAM, GPU memory, network), and each one's CPU, RAM, GPU memory and network over time.
- **Users**: minutes used in the selected time range by user and by environment, total minutes by user, and CPU / RAM by user right now.

The dashboard is generated by `monitoring/grafana/make_dashboard.py` (edit there, run it, Grafana reloads the JSON). Changes made in Grafana's UI are kept in its database but lost if the JSON is regenerated.

Where the data comes from:

| Source | What |
|---|---|
| Orchestrator `/metrics` | Sessions, slots, budgets, GPU (NVML: memory, use, temperature, power, encoder), GPU memory per session (NVML process list mapped to containers, hence `pid: host` on the orchestrator), minutes used per user and environment (`sim_usage_minutes_total`), who is connected |
| cAdvisor | CPU, RAM and network of each container, with the session's labels (`container_label_sim_user_id`, `container_label_sim_session_id`) |
| node-exporter | Host CPU, RAM, disk and network. On the host network but listening only on 172.31.0.1 (gateway of `sim-edge`), not on the LAN |

Prometheus itself at <http://127.0.0.1:9090> (only from the server), keeps 30 days. Useful queries:

| Query | What |
|---|---|
| `sim_sessions{status="running"}` | Sessions running |
| `sim_gpu_memory_free_bytes / 2^20` | Free VRAM (MiB) |
| `sim_session_vram_bytes / 2^20` | VRAM of each session (MiB) |
| `sum by (user_id) (increase(sim_usage_minutes_total[30d]))` | Minutes per user in the last 30 days |
| `rate(container_cpu_usage_seconds_total{name=~"sim-ses_.*"}[1m])` | CPUs used by each session |
| `container_memory_working_set_bytes{name=~"sim-ses_.*"} / 2^30` | RAM of each session (GiB) |

## Verified

- 44 tests with the mock backend (lifecycle, slots, limits, queue, VRAM admission, expiry, crashes, orphan cleanup, usage, webhooks, simulator watch, database upgrade, access tokens and cookies, proxy routes, idle stop, usage ticks, metrics, workspaces, catalogue reload, TURN lists with Cloudflare mocked, tunnel info, extra GPU machines through a real node agent).
- `tests/test_geo.py`: geoinformatics environments (no ROS 2: no Zenoh route or credentials; JupyterLab watched; GPU training counts as activity only where `gpu_counts_as_activity` is set; through a node agent too), the catalogue matches `images/geo-desktop`, the notebooks parse, and the NVML "GPU busy" check with a fake NVML. The image itself is not built by the tests.

### Environment fields for non-ROS images

| Field | Meaning |
|---|---|
| `ros: null` | No ROS 2: no Zenoh port, route or credentials; the session has no `ros` |
| `runtime.watch_process` | Process watched as "simulator" (`jupyter-lab` in the `geo` images) |
| `runtime.gpu_counts_as_activity` | `true`: a session process computing on the GPU counts as use for the idle stop. Default `false` |

Settings: `SIM_GPU_BUSY_THRESHOLD_PCT` (10) and `SIM_GPU_BUSY_WINDOW_S` (30), the GPU use per process (NVML) that counts as busy. Needs `pid: host` on the orchestrator/node agent (already there for VRAM per session). If NVML cannot tell per process, any compute process of the session counts.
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

- Monitoring and PoC web on the same server (2026-12-08):
  - Grafana dashboard with two sessions (users `guillem` and `ana`): every query returns data; GPU memory per session 380 MiB (diff_drive) and 536 MiB (Go2), GPU at 54 °C / 48 W.
  - PoC web (`91-WEB-POC`): login, environments and free resources, a `pro` session queued (16 GB host, not enough RAM) and started by itself when another one stopped, ROS settings, desktop link (303 then 401 on reuse), +15 min, stop. Webhooks received with a valid signature (`session.running`, `usage.tick`, `session.stopped`).

- Extra GPU machines (2026-12-09), with a second node agent on this same PC (name `prueba`, published on the LAN IP, 8 CPUs / 8 GB budget):
  - Added with `scripts/add-node.sh`; listed with its GPU. Two sessions: the first went to `local`, the second to `prueba` (more RAM left). The remote one only had Cloudflare's TURN.
  - ROS 2 (`ros2 topic list` with the API's `ZENOH_CONFIG_OVERRIDE`) worked to both through the proxy's Zenoh ports 41000 and 41001. Desktop of the remote one opened through `gpu-desktop.<domain>` with video.
  - Agent stopped: `prueba` OFFLINE with the reason, its session still `running`; agent started again: back online, nothing else to do. Grafana's queries show both machines and which session runs where.
  - First try left the remote container behind at stop (the HTTP call gave up after 5 s while Docker takes up to 10 s): fixed with longer timeouts for start and stop, checked again.
  - 44 tests, including a real agent driven over HTTP (placement, workspace pinned to its machine, machine down and back, disabling).
- Access from the Internet (2026-12-09), tunnel `sim-server` with prefix `gpu-` on our domain:
  - Tunnel up with 4 connections (Madrid). The PoC, desktop and Grafana names answer with Cloudflare's certificate; the PoC shows the `cloudflared access tcp` command for ROS 2.
  - Desktop opened through `gpu-desktop.<domain>` from the LAN: signalling through Cloudflare, video through our coturn (1600×900).
  - From a phone on mobile data (not the LAN): PoC → session → desktop with video. The session's side of the video went to Cloudflare's TURN (`turn.cloudflare.com:3478`); the egress rules let it through and still block other ports of that address and the rest of the Internet.
  - ROS 2 from another computer outside the LAN through the tunnel (`cloudflared access tcp` + the API's `ZENOH_CONFIG_OVERRIDE`), after Zenoh moved behind the proxy: topics listed and the robot driven with `/cmd_vel`.
  - TURN credentials made per session and revoked at stop. A session created before the key was set has only our coturn (no video from outside): sessions take the TURN list when they start.

## Measurements (RTX 3060, 16 GB RAM host)

| Session | VRAM (nvidia-smi) | RAM | CPU |
|---|---|---|---|
| `gazebo-diff-drive` | gz gui 318 MiB | ~1.7 GB | ~1.4 cores |
| `unitree-go2-park` | gz server 146 + gui 347 MiB | ~2.3 GB | ~1.8 cores |

With two sessions running, `/capacity` showed no environment available: the limit was **RAM** (the budget reserves the per-session caps, 4 + 6 GB of ~11.8 GB), not the GPU (10 GB VRAM still free). On this host, RAM is the bottleneck. The server will get 32 GB (about 4–5 sessions with the current caps; then the CPU, 16 threads, is the limit); the budget is read from the host at startup, so nothing needs changing. The caps could be lowered towards the measured values (for example 3 GB / 4 GB) to fit 3–4 sessions, at the risk of a session being killed if it goes over.
