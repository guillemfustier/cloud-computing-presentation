"""Proof of concept of a web platform on top of the GPU server (90-SERVER).

Not the real platform: no billing, events kept in memory. Users and sessions go through the
platform's user service (simcloud-auth-orchestrator, "simcloud-api"): it owns accounts, the login
(JWT) and which session belongs to whom, and it starts and stops sessions in the orchestrator.
This app is the web on top:
  - register / log in with a password (simcloud-api /auth), the JWT kept in an httpOnly cookie
  - start, stop and open sessions through simcloud-api (/sessions, it checks the owner)
  - read the session's full detail, the environments and the capacity from the orchestrator
    (openapi.yaml), only for sessions simcloud-api says are the user's; +15 min also goes there
    because simcloud-api has no endpoint for it
  - receive the server's events (webhooks, signed with HMAC) and show them to the user
  - for the cloud console (92-CLOUD-CONSOLE): the nodes, the user's usage and past sessions,
    and deleting their saved files
  - training jobs (93-TRAINING) through simcloud-api /trainings, which checks the owner and
    starts them in the orchestrator (/jobs): start, follow, scale, pause, resume, stop, and the
    final video and model

Tokens stay here, in the backend: the browser only talks to this app.
"""
import hashlib
import hmac
import json
import os
import time
from collections import deque
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

API = os.environ.get("SIM_API_URL", "http://sim-orchestrator:8000/v1")
TOKEN = os.environ["SIM_API_TOKEN"]
USERS_API = os.environ.get("SIMCLOUD_API_URL", "http://simcloud-api:8080")
WEBHOOK_SECRET = os.environ.get("SIM_WEBHOOK_SECRET", "")
ACTIVE = {"pending", "queued", "starting", "running", "stopping"}
COOKIE = "poc_jwt"

app = FastAPI(title="Simulation platform PoC")
api = httpx.Client(base_url=API, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=15)
users_api = httpx.Client(base_url=USERS_API, timeout=40)  # its session calls wait for the orchestrator
events: deque[dict] = deque(maxlen=500)  # received webhooks (memory only)


def _call(client: httpx.Client, name: str, method: str, path: str, **kw):
    try:
        r = client.request(method, path, **kw)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"{name} not reachable: {e}")
    if r.status_code >= 400:
        try:
            err = r.json()
        except ValueError:
            err = {}
        detail = err.get("message") or err.get("detail") or err.get("error") or r.text or f"{name}: HTTP {r.status_code}"
        raise HTTPException(r.status_code, detail if isinstance(detail, str) else json.dumps(detail))
    return r.json() if r.content else {}


def call(method: str, path: str, **kw):
    """The orchestrator, with the service token."""
    return _call(api, "GPU server", method, path, **kw)


def users(method: str, path: str, jwt: str | None = None, **kw):
    """simcloud-api, as the logged-in user (its JWT)."""
    headers = {"Authorization": f"Bearer {jwt}"} if jwt else {}
    return _call(users_api, "user service", method, path, headers=headers, **kw)


# ---------------------------------------------------------------- accounts (simcloud-api /auth)

def current_user(request: Request) -> tuple[str, str]:
    """(username, jwt) of the cookie's JWT, checked by simcloud-api; 401 if missing or expired."""
    jwt = request.cookies.get(COOKIE, "")
    if not jwt:
        raise HTTPException(401, "not logged in")
    return users("GET", "/auth/me", jwt)["username"], jwt


class Credentials(BaseModel):
    user: str
    password: str


def _clean(body: Credentials) -> dict:
    user = body.user.strip().lower()
    if not (1 <= len(user) <= 64) or not all(c.isalnum() or c in "._-@" for c in user):
        raise HTTPException(400, "use letters, numbers and . _ - @")
    if not body.password:
        raise HTTPException(400, "type a password")
    return {"username": user, "password": body.password}


def _log_in(creds: dict, response: Response) -> dict:
    try:
        jwt = users("POST", "/auth/login", json=creds)["token"]
    except HTTPException as e:
        if e.status_code == 401:
            raise HTTPException(401, "wrong name or password")
        raise
    # The JWT lasts 24 h (simcloud-api); httpOnly: the page's scripts never see it
    response.set_cookie(COOKIE, jwt, httponly=True, samesite="lax", max_age=24 * 3600)
    return {"user": creds["username"]}


@app.post("/api/register")
def register(body: Credentials, response: Response):
    creds = _clean(body)
    try:
        users("POST", "/auth/register", json=creds)
    except HTTPException as e:
        if e.status_code == 409:
            raise HTTPException(409, "that name is taken")
        raise
    return _log_in(creds, response)


@app.post("/api/login")
def login(body: Credentials, response: Response):
    return _log_in(_clean(body), response)


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE)
    return {}


# ---------------------------------------------------------------- sessions (simcloud-api + orchestrator)

def my_session(jwt: str) -> dict | None:
    """The user's active session: simcloud-api says which (and refreshes its status from the
    orchestrator on GET /sessions/{id}); the orchestrator gives the full detail for the page."""
    for s in sorted(users("GET", "/sessions", jwt), key=lambda s: s["id"], reverse=True):
        if s["status"] not in ACTIVE or not s.get("orchestratorId"):
            continue
        s = users("GET", f"/sessions/{s['id']}", jwt)
        if s["status"] in ACTIVE:
            detail = call("GET", f"/sessions/{s['orchestratorId']}")
            detail["platform_id"] = s["id"]
            return detail
    return None


@app.get("/api/me")
def me(request: Request):
    user = current_user(request)[0]
    return {"user": user, "username": user}


@app.get("/api/environments")
def environments(request: Request):
    _, jwt = current_user(request)
    allowed = set(users("GET", "/worlds", jwt))  # what simcloud-api lets users start
    items = [e for e in call("GET", "/environments")["items"] if e["id"] in allowed]
    return {"environments": items, "capacity": call("GET", "/capacity")}


@app.get("/api/session")
def get_session(request: Request):
    user, jwt = current_user(request)
    session = my_session(jwt)
    workspace = None
    try:
        workspace = call("GET", f"/users/{user}/workspace")
    except HTTPException as e:
        if e.status_code != 404:
            raise
    return {"session": session, "workspace": workspace}


class Start(BaseModel):
    environment_id: str


@app.post("/api/session")
def start(body: Start, request: Request):
    _, jwt = current_user(request)
    if my_session(jwt):
        raise HTTPException(409, "you already have a session")
    return users("POST", "/sessions", jwt, json={"world": body.environment_id})


def _own_session(request: Request) -> tuple[dict, str]:
    _, jwt = current_user(request)
    session = my_session(jwt)
    if not session:
        raise HTTPException(404, "no session")
    return session, jwt


@app.post("/api/session/desktop")
def desktop_link(request: Request):
    """Single-use link (2 minutes) that opens the desktop and leaves a cookie for it."""
    session, jwt = _own_session(request)
    return users("POST", f"/sessions/{session['platform_id']}/desktop-link", jwt)


@app.post("/api/session/extend")
def extend(request: Request):
    # simcloud-api has no extend: straight to the orchestrator, for a session it says is ours
    session, _ = _own_session(request)
    return call("POST", f"/sessions/{session['id']}/extend", json={"minutes": 15})


@app.delete("/api/session")
def stop(request: Request):
    session, jwt = _own_session(request)
    return users("DELETE", f"/sessions/{session['platform_id']}", jwt)


@app.get("/api/events")
def my_events(request: Request):
    user, _ = current_user(request)
    # Sessions of training jobs (learner, actors) are not the user's desktop: left out
    mine = [e for e in reversed(events) if e.get("user_id") == user and not (e.get("metadata") or {}).get("job_id")]
    return {"events": mine[:30]}


# ---------------------------------------------------------------- cloud console (92-CLOUD-CONSOLE)
# The orchestrator knows the user by the name simcloud-api gives it (user_id = username).

@app.get("/api/nodes")
def nodes(request: Request):
    current_user(request)
    return call("GET", "/nodes")


@app.get("/api/usage")
def usage(request: Request):
    """The user's last 30 days: hours running and hours with the GPU in use, and how many sessions."""
    user, _ = current_user(request)
    to = datetime.now(timezone.utc)
    u = call("GET", "/usage", params={"user_id": user, "from": (to - timedelta(days=30)).isoformat(),
                                      "to": to.isoformat()})
    return {"wall_hours": round(u["total"]["wall_minutes"] / 60, 1),
            "gpu_hours": round(u["total"]["gpu_minutes"] / 60, 1),
            "sessions": len(u["sessions"])}


@app.get("/api/sessions/history")
def sessions_history(request: Request):
    user, _ = current_user(request)
    items = call("GET", "/sessions", params={"user_id": user, "status": "stopped,failed,expired"})["items"]
    items = [s for s in items if not s.get("metadata", {}).get("job_id")]  # trainings have their own view
    for s in items:
        start, stop = s.get("started_at"), s.get("stopped_at")
        s["duration_minutes"] = (round((datetime.fromisoformat(stop) - datetime.fromisoformat(start))
                                       .total_seconds() / 60) if start and stop else None)
    return {"items": items}


@app.delete("/api/workspace")
def delete_workspace(request: Request):
    user, _ = current_user(request)
    if my_session(request.cookies.get(COOKIE, "")):
        raise HTTPException(409, "stop your session first")
    return call("DELETE", f"/users/{user}/workspace")


# ---------------------------------------------------------------- training jobs (simcloud-api /trainings)

def users_raw(path: str, jwt: str) -> httpx.Response:
    """A file from simcloud-api (video, model), passed through as it comes."""
    try:
        r = users_api.get(path, headers={"Authorization": f"Bearer {jwt}"}, timeout=120)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"user service not reachable: {e}")
    if r.status_code >= 400:
        raise HTTPException(r.status_code, "not available")
    return r


@app.get("/api/trainings/environments")
def training_environments(request: Request):
    """Environments of kind training, with their limits (actors, steps)."""
    current_user(request)
    items = [e for e in call("GET", "/environments")["items"] if e.get("kind") == "training"]
    return {"environments": items}


class StartTraining(BaseModel):
    environment_id: str
    actors: int | None = None
    steps: int | None = None


@app.get("/api/trainings")
def trainings(request: Request):
    _, jwt = current_user(request)
    return {"items": users("GET", "/trainings", jwt)}


@app.post("/api/trainings")
def start_training(body: StartTraining, request: Request):
    _, jwt = current_user(request)
    env = next((e for e in call("GET", "/environments")["items"] if e["id"] == body.environment_id and e.get("kind") == "training"), None)
    if env is None:
        raise HTTPException(404, "unknown training environment")
    t = env["training"]
    return users("POST", "/trainings", jwt, json={
        "algorithm": t.get("algorithm", "PPO"),
        "env": env["id"],
        "steps": body.steps or t["default_steps"],
        "actors": body.actors or t["default_actors"],
    })


@app.get("/api/trainings/{tid}")
def training(tid: int, request: Request):
    _, jwt = current_user(request)
    return users("GET", f"/trainings/{tid}", jwt)


class ScaleTraining(BaseModel):
    actors: int


@app.patch("/api/trainings/{tid}")
def scale_training(tid: int, body: ScaleTraining, request: Request):
    _, jwt = current_user(request)
    return users("PATCH", f"/trainings/{tid}", jwt, json={"actors": body.actors})


@app.post("/api/trainings/{tid}/pause")
def pause_training(tid: int, request: Request):
    _, jwt = current_user(request)
    return users("POST", f"/trainings/{tid}/pause", jwt)


@app.post("/api/trainings/{tid}/resume")
def resume_training(tid: int, request: Request):
    _, jwt = current_user(request)
    return users("POST", f"/trainings/{tid}/resume", jwt)


@app.delete("/api/trainings/{tid}")
def stop_training(tid: int, request: Request):
    _, jwt = current_user(request)
    return users("DELETE", f"/trainings/{tid}", jwt)


@app.get("/api/trainings/{tid}/video")
def training_video(tid: int, request: Request):
    _, jwt = current_user(request)
    return Response(users_raw(f"/trainings/{tid}/video", jwt).content, media_type="video/mp4")


@app.get("/api/trainings/{tid}/model")
def training_model(tid: int, request: Request):
    _, jwt = current_user(request)
    r = users_raw(f"/trainings/{tid}/model", jwt)
    return Response(r.content, media_type="application/octet-stream",
                    headers={"Content-Disposition": r.headers.get("Content-Disposition", f'attachment; filename="training-{tid}.npz"')})


# ---------------------------------------------------------------- webhooks from the server

@app.post("/webhooks")
async def webhook(request: Request):
    body = await request.body()
    expected = "sha256=" + hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    if not WEBHOOK_SECRET or not hmac.compare_digest(request.headers.get("X-Signature", ""), expected):
        return JSONResponse({"error": "bad signature"}, status_code=401)
    event = json.loads(body)
    event["received_at"] = time.time()
    events.append(event)
    return {"ok": True}


# The web: the cloud console (92-CLOUD-CONSOLE, built into the image) at /, calling the /api routes
# above; the first PoC page (static/index.html) stays at /poc/
STATIC = os.path.join(os.path.dirname(__file__), "static")
CONSOLE = os.path.join(STATIC, "console")


@app.get("/poc/", include_in_schema=False)
def poc_page():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/poc", include_in_schema=False)
def poc_redirect():
    return RedirectResponse("/poc/")


@app.get("/console", include_in_schema=False)
@app.get("/console/", include_in_schema=False)
def console_old_address():
    return RedirectResponse("/")


if os.path.isdir(CONSOLE):  # last: the routes above win over its files
    app.mount("/", StaticFiles(directory=CONSOLE, html=True), name="console")
else:  # without the built console (running app.py by hand), / is the PoC page
    app.get("/", include_in_schema=False)(poc_page)
