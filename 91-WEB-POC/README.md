# Web platform proof of concept

A minimal web platform on top of the GPU server (`90-SERVER`). **Not the real platform**: no
billing, events kept in memory. Accounts and sessions go through the user service
(`simcloud-auth-orchestrator`, container `simcloud-api`): it keeps the users (password, JWT) and
which session is whose, and starts and stops them in the orchestrator. This app is the web on top,
and reads the session's details, the environments and the capacity straight from the
orchestrator's API (`90-SERVER/openapi.yaml`).

What a user can do:

1. Create an account or log in (name and password).
2. See the environments simcloud-api allows, in two groups: Robotics, and Geoinformatics
   (environments tagged `geo`: JupyterLab notebooks, no ROS 2), and how much room the server has now.
3. Start one. The limits come from simcloud-api (`simcloud.orchestrator.*`: 2 h, stops after
   15 min unused). If the server is full it says so: try again later.
4. See the status, open the desktop (single-use link in a new tab), copy the ROS 2 settings
   (only environments with ROS 2), add 15 minutes, stop.
5. See the server's messages (webhooks): ready, idle warning, time almost up, stopped, usage.

What each action calls (simcloud-api with the user's JWT; the orchestrator with the service token):

| User action | Calls |
|---|---|
| Create account / log in | simcloud-api `POST /auth/register`, `POST /auth/login` (JWT kept in an httpOnly cookie, 24 h); every request checks it with `GET /auth/me` |
| List environments | simcloud-api `GET /worlds`; orchestrator `GET /v1/environments`, `GET /v1/capacity` |
| Start | simcloud-api `POST /sessions {"world": …}` (it calls the orchestrator) |
| Status (every 3 s) | simcloud-api `GET /sessions`, `GET /sessions/{id}` (it refreshes from the orchestrator); orchestrator `GET /v1/sessions/{orchestratorId}` for the details, `GET /v1/users/{id}/workspace` |
| Open desktop | simcloud-api `POST /sessions/{id}/desktop-link`, then the browser goes to the returned `url` |
| Stop | simcloud-api `DELETE /sessions/{id}` |
| +15 min | orchestrator `POST /v1/sessions/{orchestratorId}/extend` (simcloud-api has no such endpoint; only for a session it says is the user's) |
| Messages | The orchestrator `POST`s events to `/webhooks`, signed with `X-Signature: sha256=HMAC(body)` |

Neither the JWT nor the API token reaches the page's scripts: the browser only talks to this app
(`app.py`). Code: `app.py` (FastAPI) and `static/index.html` (one page, no framework).

The same app also serves the **cloud console** (`92-CLOUD-CONSOLE`, React), the main web, at `/`;
this first page moves to `/poc/`. The image
builds it (see the `Dockerfile`), and the console calls the same `/api` routes plus a few of its own:
`/api/nodes`, `/api/usage`, `/api/sessions/history` and `DELETE /api/workspace`.

## Run

Needs the server stack running (`90-SERVER`, `docker compose up -d`), because it joins its
`sim-edge` network, and the user service (`simcloud-auth-orchestrator/deploy/compose.yaml`, container
`simcloud-api` on the same network).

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

Open `http://<server>:8090/` (the console) or `http://<server>:8090/poc/` (this page). The desktop opens at `https://<server>/` (self-signed certificate
for now: the browser warns once).

From the Internet, with the server's Cloudflare Tunnel set up (`90-SERVER/orchestrator/README.md`):
`https://simcloud.<domain>/` (this page at `/poc/`). Desktops then open at `https://simcloud-desktop.<domain>/` with a real
certificate, and the ROS 2 box also shows the `cloudflared access tcp` command.
