# Server: design of the simulation platform backend

**Status:** phases 1 to 4 implemented (branch `develop-server`).
**Goal of this document:** agree, as a team, on what the GPU server does, what the web platform does, and how they talk to each other, so both sides can be built in parallel.

| Where | What |
|---|---|
| [`openapi.yaml`](openapi.yaml) | API contract between the web platform and the server |
| [`orchestrator/`](orchestrator/README.md) | The orchestrator: code, tests, how to run it |
| [`environments/`](environments) | Catalogue: one YAML per launchable environment |
| [`images/sim-desktop/`](images/sim-desktop) | Session image: the demo image plus auto-opening the world, a Zenoh router with login and `~/workspace` |
| [`images/geo-desktop/`](images/geo-desktop/README.md) | Session image for the geoinformatics environments (`geo-*`, tag `geo`): JupyterLab, QGIS, PyTorch, Ultralytics, TorchGeo, data and weights baked in; no ROS 2 |
| [`compose.yaml`](compose.yaml), [`.env.example`](.env.example) | Deployment on the GPU server: orchestrator, reverse proxy (Traefik), TURN (coturn) |
| [`monitoring/`](monitoring) | Prometheus and Grafana (compose profile `monitoring`); the dashboard is made by `grafana/make_dashboard.py` |
| [`node/`](node/README.md) | Deployment on an extra GPU machine: node agent, firewall, Tailscale; guide for whoever lends a PC |
| [`scripts/`](scripts) | `desktop-link.sh` (open a desktop without the platform), `cloudflare-tunnel.sh` (Internet access), `node-setup.sh` / `add-node.sh` (extra GPU machines) |

**For the web team:** start the orchestrator in mock mode (`SIM_BACKEND=mock`, see [`orchestrator/README.md`](orchestrator/README.md)) and develop against it without a GPU.

---

## 1. Starting point

The demo in [`99-CODE-DEMO/`](../99-CODE-DEMO/README.md) proves the technical core works: one Selkies container per user, Gazebo rendered on the GPU, ROS 2 over Zenoh. What it lacks to become a platform:

| Today (demo) | Needed (platform) |
|---|---|
| An admin runs `./run.sh <n>` by hand | Sessions created on demand by the web platform |
| Fixed ports per session (`8080+n`, `7447+n`, `3478+n`, 20 UDP relay ports) | One entry point (HTTPS on 443) plus a small fixed set of ports |
| Predictable passwords, Selkies' own login | Login through the platform's user accounts |
| Sessions never expire | Time limits, idle shutdown, quotas per plan |
| No record of usage | Usage reported to the platform (for subscriptions and billing) |
| VRAM shared with no control | Admission control: only start a session if it fits |
| Worlds baked into the image | Catalogue of environments described as data |
| Work is lost when the container stops | Persistent workspace per user |

## 2. Who does what

The key idea: **the server does not know about payments, plans or the UI. The web platform does not know about Docker or GPUs.** They only talk through the API.

| Concern | Web platform | Server (orchestrator) |
|---|---|---|
| User accounts, registration, login | Owns it | Receives a `user_id`, trusts the platform |
| Plans, subscriptions, payments | Owns it | Receives the limits to apply (`limits` object) |
| UI: catalogue, "launch", "my sessions" | Owns it | Exposes the data through the API |
| Starting / stopping containers | Asks for it | Owns it |
| Enforcing time, idle and resource limits | Decides the values | Enforces them |
| Measuring usage (minutes, GPU) | Stores and bills it | Measures and reports it |
| GPU capacity, queueing | Shows it to the user | Owns it |
| Desktop streaming, ROS 2 / Zenoh access | Shows the links | Owns it |

## 3. Architecture

```
                 ┌──────────────────────────────┐
  Browser ──────>│ Web platform (team web)      │
                 │ accounts, plans, UI, billing │
                 └──────────────┬───────────────┘
                                │ REST (openapi.yaml) + service token
                                ▼   ▲ events (webhooks)
┌───────────────────────────────────────────────────────────────┐
│ GPU server                                                    │
│                                                               │
│  Orchestrator (API) ──> Docker ──> session containers         │
│        │  NVML (GPU)                 (Selkies + ROS 2 + Gazebo) │
│        │  DB (sessions, usage)                                │
│                                                               │
│  Reverse proxy (443) ── checks session cookie ──> containers  │
│  coturn (shared TURN) ── WebRTC video relay (LAN)             │
│  cloudflared (optional) ── tunnel to Cloudflare (Internet)    │
│  Extra GPU machines (optional) ── node agent, Tailscale/LAN   │
│  Zenoh router per session (port 41000+slot, user/password)    │
│  Egress firewall: sessions cannot connect out                 │
│  Prometheus + GPU exporter (monitoring)                       │
└───────────────────────────────────────────────────────────────┘
  User's laptop: browser (desktop) + ROS 2 nodes over Zenoh
```

Components on the server:

- **Orchestrator**: a small REST service. Creates, inspects and destroys sessions through the Docker API, reads GPU state through NVML, keeps state in a database, runs the reaper (expiry, idle) and sends events to the web platform. It replaces `run.sh`.
- **Reverse proxy** (Traefik): single HTTPS entry point, `https://<server>/`. The platform gets a single-use link with a short-lived token (`POST /sessions/{id}/access-token`); opening it sets a signed cookie that says which session the browser may reach. The proxy asks the orchestrator to check that cookie on every new request (forward auth) and sends the desktop's own random password itself, so the user never sees one. Routes are files the orchestrator writes for each session.
- **coturn**: one shared TURN server for all sessions with time-limited credentials (Selkies makes them from a shared secret), instead of one TURN per container with 20 ports each. It may only relay to the session containers.
- **Zenoh**: each session keeps its own router, published on port 41000+slot, now with a username and password per session. Users' nodes connect to it in Zenoh `client` mode with one environment variable, given by the API (`ros.zenoh_config_override`). A single shared Zenoh port with per-user access control is left for later (see section 12).
- **Access from the Internet** (optional, compose profile `tunnel`): a Cloudflare Tunnel, an outgoing connection from the server, so no router port is opened. It publishes the desktops, the PoC web, Grafana and the Zenoh port of each slot under names of our own domain (`scripts/cloudflare-tunnel.sh`). A tunnel only carries HTTP(S) and TCP, not the WebRTC video, so the video goes through Cloudflare's TURN: the orchestrator asks Cloudflare for credentials for each session and revokes them at the end. Each session gets both TURN servers (ours for the LAN, Cloudflare's for the Internet) and WebRTC uses whichever works. ROS 2 users on the Internet run `cloudflared access tcp` on their machine (the API gives the command).
- **Extra GPU machines** (optional): other PCs with a GPU run sessions too. Each runs a node agent (the orchestrator's code in agent mode, over its own Docker); the orchestrator here places each session on the machine with most RAM left where it fits, and the proxy forwards the desktop and Zenoh there. Machines elsewhere are reached over Tailscale (only the GPU machines are in it, users never), and their sessions' video goes through Cloudflare's TURN from that machine. Users see one server.
- **Egress firewall**: host firewall rules (put in place by a small service) so session containers can only answer connections, never open their own to the Internet or the LAN.
- **Monitoring**: Prometheus (reads the orchestrator's `/metrics`, including VRAM per session), cAdvisor (each container), node-exporter (host) and Grafana with a ready-made dashboard (server, sessions, users).

Technology choice for now: **Docker on a single machine**, not Kubernetes. It matches the "do not touch the host" constraint we had with Kasm. The API is designed so that the execution backend could later be swapped for k3s if more GPU machines are added, without changing the contract with the web platform.

## 4. Concepts

- **Environment**: something a user can launch. Example: `gazebo-diff-drive`. Defines the image, the world, the bridge config, and the estimated resources (CPU, RAM, VRAM). It is a catalogue entry, read-only for users.
- **Session**: one running instance of an environment for one user. One session = one container, with its own desktop, Gazebo and Zenoh router.
- **Limits**: what a session is allowed to use. Sent by the web platform when creating the session, derived from the user's plan. The server enforces them.
- **Usage record**: how much a session consumed (wall-clock minutes, GPU minutes, peak VRAM). Reported by the server.
- **Workspace**: a persistent volume per user, mounted in their sessions at `/home/ubuntu/workspace` (`~/workspace`, also on the desktop), so their code survives between sessions. Everything else in the desktop starts clean every time.

## 5. Session lifecycle

```
          create
            │
            ▼
        ┌────────┐  no capacity   ┌────────┐
        │ queued │<───────────────│pending │
        └───┬────┘                └───┬────┘
            │ capacity free           │ capacity available
            └──────────┬──────────────┘
                       ▼
                  ┌─────────┐   container healthy   ┌─────────┐
                  │starting │──────────────────────>│ running │
                  └────┬────┘                        └────┬────┘
                       │ error                            │ user stops / expires /
                       ▼                                  │ idle / quota / admin
                  ┌─────────┐                        ┌────▼─────┐
                  │ failed  │                        │ stopping │
                  └─────────┘                        └────┬─────┘
                                                          ▼
                                                     ┌─────────┐
                                                     │ stopped │ (stop_reason set)
                                                     └─────────┘
```

`stop_reason` is one of: `user`, `expired`, `idle`, `quota_exceeded`, `admin`, `error`. The platform uses it to tell the user why their session ended.

## 6. API summary

Full contract in [`openapi.yaml`](openapi.yaml). Callers are the web platform's backend, never the browser directly.

| Method | Path | What it does |
|---|---|---|
| `GET` | `/v1/environments` | Catalogue of environments |
| `GET` | `/v1/environments/{id}` | One environment |
| `POST` | `/v1/sessions` | Create a session for a user (with limits) |
| `GET` | `/v1/sessions` | List sessions (filter by `user_id`, `status`) |
| `GET` | `/v1/sessions/{id}` | Session state and connection info |
| `DELETE` | `/v1/sessions/{id}` | Stop a session |
| `POST` | `/v1/sessions/{id}/extend` | Extend the expiry (if the plan allows) |
| `POST` | `/v1/sessions/{id}/access-token` | New short-lived token to open the desktop |
| `GET` | `/v1/sessions/{id}/usage` | Usage of one session |
| `GET` | `/v1/usage` | Usage of a user over a time range |
| `POST` | `/v1/jobs` | Start a training job: one learner and N actor sessions of a `training` environment |
| `GET` | `/v1/jobs`, `/v1/jobs/{id}` | Jobs; one job's sessions, progress, learning curve and result |
| `PATCH` | `/v1/jobs/{id}` | Change the number of actors while it trains |
| `POST` | `/v1/jobs/{id}/pause`, `/resume` | Stop its sessions keeping the checkpoint; start them again |
| `DELETE` | `/v1/jobs/{id}` | Stop a job for good |
| `GET` | `/v1/jobs/{id}/video`, `/model` | Video and policy of the final model |
| `GET` | `/v1/capacity` | Free GPU / CPU / RAM, sessions running and queued |
| `GET` | `/v1/health` | Health check |

Events sent from the server to the platform (webhook `POST` to a URL the platform configures), signed with an HMAC header:

| Event | When |
|---|---|
| `session.running` | The desktop is ready |
| `session.expiring` | 5 minutes before expiry (so the UI can warn) |
| `session.stopped` | Any stop, with `stop_reason` |
| `session.failed` | Could not start |
| `session.simulator_down` | Gazebo died inside a running session (`simulator.cause`: `exited`, `out_of_memory`, `never_started`). The session keeps running |
| `session.simulator_up` | Gazebo is running again |
| `session.idle_warning` | Nobody has used the session for a while; it stops at `stops_at` unless someone connects (so the UI can warn) |
| `usage.tick` | Usage since the previous tick, every 5 minutes for each running session and once more when it stops. The ticks of a session add up to its total (for metering) |

Training jobs ([`../93-TRAINING`](../93-TRAINING/README.md)) need the training store: set
`SIM_TRAINING_*` in `.env`, start it with `docker compose --profile training up -d` and build
the image `sim-training:0.1`. Their sessions have no desktop and no slot, are never stopped for
being idle, end as `completed` when their container exits with 0, run on this machine only and
wait in the queue behind the people waiting for a desktop.

## 7. Authentication

Three different things, kept separate:

1. **Web platform → orchestrator**: a static service token (`Authorization: Bearer <token>`), shared secret between the two backends. The orchestrator is never exposed to the Internet, only to the platform.
2. **User's browser → desktop**: the platform asks for an access token (`POST /sessions/{id}/access-token`) and redirects the user to the returned `url` (`https://<server>/_sim/enter?token=...`). The token is a JWT (HS256), valid for 2 minutes and only once. The orchestrator exchanges it for a cookie `sim_session` (signed, HttpOnly, Secure, 12 h) and redirects to `/`. From then on the proxy routes by that cookie, and forward auth checks its signature and that the session is still running: stopping a session closes its desktop at once. The user never sees a password. One browser has one desktop open at a time on the server (one cookie per host).
3. **User's ROS 2 nodes → Zenoh**: per-session username (the session id) and password, returned in the session's `ros` block and shown in the UI. Valid only while the session is running (the router goes with the container). On the user's machine:

   ```bash
   export RMW_IMPLEMENTATION=rmw_zenoh_cpp
   export ZENOH_CONFIG_OVERRIDE='<ros.zenoh_config_override from the API>'
   ros2 topic list
   ```

## 8. Resource policy

- **CPU and RAM**: hard limits per container (`--cpus`, `--memory`), taken from `limits`.
- **VRAM**: it **cannot be isolated** on a consumer GPU (no MIG on the RTX 3060). Instead, admission control: each environment declares an estimated VRAM (measured, for example about 300 MiB for the Gazebo GUI with a simple world). A session only starts if `free VRAM - safety margin >= estimate`. Otherwise it waits in the queue or is rejected, depending on what the platform asks for.
- **Time**: `max_duration_minutes` (hard expiry) and `idle_timeout_minutes`: the session is stopped when no browser has had the desktop open and no ROS 2 node has been connected from outside for that long. An open tab counts as use (`max_duration_minutes` still applies). Environments with `runtime.gpu_counts_as_activity: true` (the `geo` ones) also count a process of the session computing on the GPU (NVML, ≥ `SIM_GPU_BUSY_THRESHOLD_PCT` % in the last `SIM_GPU_BUSY_WINDOW_S` s) as use, so a training keeps running with the tab closed.
- **Concurrency**: `max_concurrent_sessions` per user, checked by the server too, as a safety net.
- **Disk**: workspace volume with a size quota.

## 9. Security baseline

The demo was for trusted people on a trusted network. The platform is not:

- No way to become root in a session: the base image's `sudo-root` (root without password) is removed, the user leaves the `sudo` group, no setuid program is left; containers run with no capabilities, `no-new-privileges` and a process limit. Done (image `sim-desktop:0.4`).
- Sessions share the Docker network `sim-sessions` with the proxy, so each desktop keeps its own random login (sent by the proxy) and each Zenoh router asks for its own password: a user cannot open another session's desktop or topics from inside theirs.
- Sessions cannot connect out, neither to the Internet nor to the LAN (host firewall rules, service `egress`). Exceptions can be listed in `SIM_EGRESS_ALLOW` (e.g. a package mirror). DNS still resolves.
- The TURN secret is in every session's environment (Selkies' fallback when it has no TURN list), so a user could make TURN credentials; coturn only relays to the sessions network and the server itself, never to the rest of the LAN.
- With Cloudflare's TURN, sessions may reach `turn.cloudflare.com` on its TURN ports (looked up every minute by the egress service), and the session's Cloudflare credentials are readable inside it. A user could relay UDP to the Internet through Cloudflare until the session ends (credentials revoked then). Cloudflare cannot limit where it relays to, unlike our coturn. Accepted for now; the alternative is opening the TURN ports of the router and not using Cloudflare's TURN.
- Through the tunnel the browser sees Cloudflare's real certificate. Grafana is published with its own login; better put it behind Cloudflare Access (Zero Trust, free up to 50 users). The orchestrator API is not published.
- Real TLS certificate on the proxy (Let's Encrypt or the university's). Today Traefik uses its own self-signed certificate: browsers warn once.
- Pinned base image (by digest) and ROS apt source version. ROS packages are whatever is current when the image is built (the ROS repository keeps only the latest build), so the built image tag is the pin: rebuild on purpose, test, then bump the tag in `environments/`.
- Orchestrator API reachable only from the platform's backend.

## 10. Decisions taken (phases 1 and 2)

| Topic | Decision |
|---|---|
| Orchestrator stack | Python 3.12 + FastAPI + SQLAlchemy + Docker SDK + NVML, running in a container (`compose.yaml`). The platform can be in any language: it only uses the REST API |
| Database | SQLite in a Docker volume. Enough for one server; the code uses SQLAlchemy, so PostgreSQL is a configuration change |
| API | Prefix `/v1`, port 8000, bound to `127.0.0.1` by default; auth `Authorization: Bearer <SIM_API_TOKEN>` |
| Ids | Sessions `ses_<12 hex>`, environments in kebab-case (`gazebo-diff-drive`), containers `sim-<session id>` with label `sim.managed=true` |
| Ports | 443/tcp desktops (proxy); 3478/tcp+udp and 49160–49359/udp TURN; 41000+k/tcp Zenoh of slot k (8 slots by default, through the proxy); 8000 API, only to the platform |
| Capacity full | The platform chooses per request: `queue_if_full=true` queues (FIFO), otherwise 503 `no_capacity` |
| Admission | Slot free, CPU and RAM budgets (host minus a reserve), and VRAM: free VRAM − 1 GB margin − estimates of sessions still starting ≥ estimate of the environment |
| Resources per environment | Gazebo examples 3 CPUs / 4 GB, Unitree 4 CPUs / 6 GB (the demo used 4 / 8 GB, which only allows one session on a 16 GB host). Measured: a session uses 0.3–0.5 GB VRAM and 1.7–2.3 GB RAM, so RAM, not the GPU, limits how many sessions fit. Target host: 32 GB RAM (about 4–5 sessions with these caps; then the 16-thread CPU is the limit). With today's 16 GB, 2 at a time |
| Simulator watch | The orchestrator checks every 15 s that `gz sim` is alive inside each running session and reads the container's OOM-kill counter. If Gazebo dies the session is **not** stopped (the user can start it again from the desktop): `simulator.state` becomes `down` and `session.simulator_down` is sent with `cause` (`exited`, `out_of_memory`, `never_started`); `session.simulator_up` when it is back. The platform decides what to do (warn, stop, not bill) |
| Desktop access | One address for every desktop, `https://<server>/`, chosen by a signed cookie, because there is no domain yet (open question 1) and Selkies' web client does not work under a path prefix (`/s/<id>/`): it builds its URLs from the first path segment. With a domain, moving to one subdomain per session only changes the proxy rule and `desktop.url` |
| Desktop token | JWT HS256, 2 min, single use; cookie `sim_session` 12 h, checked on every request against the session state |
| Zenoh | Router per session with `usrpwd` login (user = session id, random password). Users connect in `client` mode (no local router); tested: right password works, wrong or none is rejected |
| Webhooks | Outbox table, at-least-once delivery, retries with backoff, `X-Signature: sha256=<HMAC>` |
| Usage | `wall_minutes` = time running; `gpu_minutes` = same value for GPU environments (refined in phase 3) |
| Idle | Checked every 15 s inside the session: connections to the desktop (nginx, 8080) coming from the proxy, which is the browser's WebSocket while the desktop is open, and to the Zenoh router from outside the container (the session's own nodes, such as the Gazebo bridge, do not count). `session.idle_warning` 5 min before the stop, `stop_reason: idle` at `idle_timeout_minutes`. Never decided without a fresh look (if the container cannot be inspected, the session is left alone). `connections` in the session shows who is connected |
| Metering | `usage.tick` every 5 min (`SIM_USAGE_TICK_MINUTES`) with `wall_minutes` and `gpu_minutes` for the period; the last one when the session stops. Both values are sent, so the billing decision (open question 3) does not change the server |
| Monitoring | `GET /metrics` (Prometheus format, no token, not reachable through the proxy): sessions by status, slots, CPU/RAM budgets, GPU memory and use, who is connected, simulator state, undelivered webhooks. Optional compose profile `monitoring`: Prometheus (127.0.0.1:9090), cAdvisor (CPU/RAM of each session container), node-exporter (host) and Grafana (127.0.0.1:3000/grafana/) with the "GPU server" dashboard |
| Workspaces | One Docker volume per user (`sim-ws-<hash of user_id>`, labels `sim.workspace`, `sim.user_id`), created on the first session with `limits.persistent_workspace`, mounted at `~/workspace`. Only that folder persists: the rest of the desktop is the image's, so image updates never clash with old user files. New terminals source `~/workspace/install/setup.bash` if it exists (colcon). Size measured inside the session every 5 min and at stop. Quota is **soft**: `workspace.over_quota` once, nothing blocked or deleted (Docker volumes on ext4 have no hard quota). Volumes are never removed automatically, only with `DELETE /users/{id}/workspace`. Two sessions of the same user share the volume |
| Catalogue | Still YAML files in `environments/` (data, versioned in git). `POST /environments/reload` reads them again without restarting; an invalid file leaves the previous catalogue. Each environment says whether its image is on the server (`available`); creating a session of a missing one answers 503 `environment_unavailable` instead of failing later |
| Internet access | Cloudflare Tunnel (no router port open) + Cloudflare TURN for the video ($0.05/GB after 1,000 GB a month free; a desktop uses about 1–8 Mbit/s). Names `<prefix>desktop`, `<prefix>poc`, `<prefix>grafana`, `<prefix>ros-<k>` of our domain (prefix `sim-` by default, `gpu-` on our server). Verified from a phone on mobile data. TURN credentials per session, valid 48 h (Cloudflare's maximum: longer sessions would lose the video), revoked at stop. Zenoh through the tunnel as TCP: the user needs `cloudflared` (the Zenoh in ROS 2 Jazzy does support WebSocket, which would avoid it, but only unencrypted) |
| Extra GPU machines | Node agent per machine (same image as the orchestrator, `SIM_*` settings, token), added with `PUT /v1/nodes/{name}` (`scripts/add-node.sh`). Placement: free slot, then the machine with most RAM left where CPU, RAM and VRAM fit (ties: this server). Zenoh always through this server's proxy (ports 41000+k), so endpoints do not change with the machine. Machines outside the LAN over Tailscale; remote sessions need Cloudflare TURN. A machine that does not answer keeps its sessions (not failed) and gets none new. Workspaces stay on the machine they were created on (no copying between machines yet). Tested with a second agent on the same PC |
| Proof of concept | `91-WEB-POC`: a minimal web platform on this API (not the real one), to check the contract end to end |
| Not yet | Headless jobs (optional), Zenoh over TLS, single shared Zenoh port, downloading a workspace from the platform, moving workspaces between GPU machines, host metrics of the extra machines in Grafana |

## 11. Open questions (to decide as a team)

1. **Domain and certificates**: do we have a domain and a certificate? Today everything is served at `https://<server IP>/` with a self-signed certificate (one browser warning). With a domain we could have a real certificate and one subdomain per session (several desktops open in one browser).
2. **Queue or reject**: when the GPU is full, does the platform want a queue with an estimated wait, or a plain "try later"?
3. **What exactly is billed**: wall-clock minutes, GPU minutes, or both? `usage.tick` carries both, so this is the platform's choice. For now `gpu_minutes` equals `wall_minutes` in GPU environments.
4. **Persistent workspace**: is it part of every plan, and with how much disk? The server takes both per session (`limits.persistent_workspace`, `limits.workspace_quota_mb`), so it is the platform's choice. Disk on the server today: see `docker system df`.
5. **Custom environments**: can users bring their own world or image, or only pick from the catalogue (at least at first)? With the workspace a user can already keep their own worlds and run `gz sim ~/workspace/...` from the desktop; their own image is a different matter (security, size).
6. ~~Stack of the orchestrator~~: decided, see section 10.
7. **Headless jobs**: do we want, later, non-graphical runs (batch simulation, training) besides interactive desktops?

## 12. Things to validate early (technical risks)

These could change the network design, so they should be tested before building on top of them:

- ~~Token check in front of Selkies~~: done (cookie routing, see section 7). Desktop seen in a real browser through the proxy, from the server and from another computer (video through the shared TURN).
- ~~Shared coturn~~: done. The image accepts `SELKIES_TURN_SHARED_SECRET` and then does not start its own TURN.
- **Single Zenoh port** for all sessions: would need one ROS domain per session and access control per user in a shared router, reloaded as sessions come and go. Per-session ports with login (done) are the simpler working option; revisit if the number of open ports becomes a problem. Also Zenoh over TLS.
- **One viewer per desktop**: Selkies serves a desktop to one browser at a time. A second tab or device keeps retrying with no explanation. Options: tell the user in the platform ("already open elsewhere"), or have the proxy page take over the old connection.
- ~~Idle detection~~: done with the connections inside the session (section 10). Not detected: a tab left open with nobody in front of it (Selkies exposes no input activity).

## 13. Roadmap

| Phase | Content | Done when |
|---|---|---|
| 0 | Agree on this document and `openapi.yaml` with the web team. Harden the image (pinned versions, no sudo) ✅, no outbound network from sessions ✅. | Both teams sign off the contract |
| 1 ✅ | Orchestrator replacing `run.sh`: create, list, stop, extend sessions; ports by slot; random passwords; state in DB; hard expiry; queue; VRAM admission; webhooks; mock mode. | Done. Verified end to end on the RTX 3060 server (see `orchestrator/README.md`) |
| 2 ✅ | Networking: reverse proxy with token check, shared coturn, Zenoh with login. | Done. Only 443, TURN and the Zenoh ports are open. Verified on the server (see `orchestrator/README.md`) |
| 3 ✅ | Resources and metering: VRAM admission, limits per plan, idle reaper, usage events, monitoring. | Done. The platform receives `usage.tick` and `session.idle_warning`; Prometheus has the server and sessions. Verified on the server (see `orchestrator/README.md`) |
| 4 ✅ | Persistent workspaces, environment catalogue as data, (optional) headless jobs. | Done, except headless jobs (optional, not started). A user's files survive between sessions, verified on the server |
| 5 | (Optional) several GPU machines with k3s. | Sessions scheduled on more than one machine |
