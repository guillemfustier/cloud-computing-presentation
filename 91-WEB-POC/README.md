# Web platform proof of concept

A minimal web platform on top of the GPU server (`90-SERVER`). **Not the real platform**: no
accounts (any name logs in), no database, no billing, events kept in memory. It exists to show
that the server's API (`90-SERVER/openapi.yaml`) is enough to build one, and to test the whole
path (ports, links, webhooks) from a browser.

What a user can do:

1. Enter a name.
2. See the environments, in two groups: Robotics, and Geoinformatics (environments tagged
   `geo`: JupyterLab notebooks, no ROS 2), and how much room the server has now.
3. Pick a plan (`free`: 30 min, no saved files; `pro`: 2 h, 5 GB `~/workspace`) and start. If the
   server is full the session waits in the queue and starts by itself.
4. See the status, open the desktop (single-use link in a new tab), copy the ROS 2 settings
   (only environments with ROS 2), add 15 minutes, stop.
5. See the server's messages (webhooks): ready, idle warning, time almost up, stopped, usage.

How it uses the API, i.e. what the real platform's backend has to do:

| User action | Call to the orchestrator |
|---|---|
| List environments | `GET /v1/environments`, `GET /v1/capacity` |
| Start | `POST /v1/sessions` with `user_id`, `environment_id`, the plan's `limits`, `queue_if_full: true` |
| Status (every 3 s) | `GET /v1/sessions?user_id=…&status=pending,queued,starting,running,stopping`, `GET /v1/users/{id}/workspace` |
| Open desktop | `POST /v1/sessions/{id}/access-token`, then the browser goes to the returned `url` |
| +15 min / stop | `POST /v1/sessions/{id}/extend`, `DELETE /v1/sessions/{id}` |
| Messages | The orchestrator `POST`s events to `/webhooks`, signed with `X-Signature: sha256=HMAC(body)` |

The API token never reaches the browser: the browser only talks to this app (`app.py`), which
calls the orchestrator. Code: `app.py` (FastAPI, ~190 lines) and `static/index.html` (one page,
no framework).

## Run

Needs the server stack running (`90-SERVER`, `docker compose up -d`), because it joins its
`sim-edge` network.

```bash
cd 91-WEB-POC
cp .env.example .env        # SIM_API_TOKEN and SIM_WEBHOOK_SECRET as in 90-SERVER/.env
docker compose up -d --build
```

In `90-SERVER/.env`, so the server sends its events here:

```
SIM_WEBHOOK_URL=http://sim-poc-web:8090/webhooks
SIM_WEBHOOK_SECRET=<same as here>
```

and `docker compose up -d orchestrator` in `90-SERVER`.

Open `http://<server>:8090/`. The desktop opens at `https://<server>/` (self-signed certificate
for now: the browser warns once).

From the Internet, with the server's Cloudflare Tunnel set up (`90-SERVER/orchestrator/README.md`):
`https://sim-poc.<domain>/`. Desktops then open at `https://sim-desktop.<domain>/` with a real
certificate, and the ROS 2 box also shows the `cloudflared access tcp` command.
