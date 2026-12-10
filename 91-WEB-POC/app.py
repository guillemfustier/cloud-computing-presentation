"""Proof of concept of a web platform on top of the GPU server (90-SERVER).

Not the real platform: no accounts (anyone types a name), no database, no billing. It shows that
everything a platform needs is in the orchestrator's API (openapi.yaml):
  - list environments and capacity, start a session with a plan's limits, follow its status
  - open the desktop with a single-use link, give the ROS 2 settings, stop or extend it
  - receive the server's events (webhooks, signed with HMAC) and show them to the user

The API token stays here, in the backend: the browser only talks to this app.
"""
import hashlib
import hmac
import json
import os
import time
from collections import deque

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

API = os.environ.get("SIM_API_URL", "http://sim-orchestrator:8000/v1")
TOKEN = os.environ["SIM_API_TOKEN"]
WEBHOOK_SECRET = os.environ.get("SIM_WEBHOOK_SECRET", "")
COOKIE_SECRET = (os.environ.get("POC_SECRET") or TOKEN).encode()
ACTIVE = "pending,queued,starting,running,stopping"

# Plans the platform would sell; the server only receives the resulting limits
PLANS = {
    "free": {"label": "Free: 30 min, no saved files",
             "limits": {"max_duration_minutes": 30, "idle_timeout_minutes": 10, "persistent_workspace": False}},
    "pro": {"label": "Pro: 2 h, saved files (5 GB)",
            "limits": {"max_duration_minutes": 120, "idle_timeout_minutes": 20,
                       "persistent_workspace": True, "workspace_quota_mb": 5120}},
}

app = FastAPI(title="Simulation platform PoC")
api = httpx.Client(base_url=API, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=15)
events: deque[dict] = deque(maxlen=500)  # received webhooks (memory only)


# ---------------------------------------------------------------- "login" (a signed name, no password)

def _sign(user: str) -> str:
    return hmac.new(COOKIE_SECRET, user.encode(), hashlib.sha256).hexdigest()[:32]


def current_user(request: Request) -> str:
    raw = request.cookies.get("poc_user", "")
    user, _, sig = raw.rpartition(".")
    if not user or not hmac.compare_digest(sig, _sign(user)):
        raise HTTPException(401, "not logged in")
    return user


class Login(BaseModel):
    user: str


@app.post("/api/login")
def login(body: Login, response: Response):
    user = body.user.strip().lower()
    if not (1 <= len(user) <= 64) or not all(c.isalnum() or c in "._-@" for c in user):
        raise HTTPException(400, "use letters, numbers and . _ - @")
    response.set_cookie("poc_user", f"{user}.{_sign(user)}", httponly=True, samesite="lax", max_age=7 * 86400)
    return {"user": user}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie("poc_user")
    return {}


# ---------------------------------------------------------------- calls to the orchestrator

def call(method: str, path: str, **kw):
    try:
        r = api.request(method, path, **kw)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"GPU server not reachable: {e}")
    if r.status_code >= 400:
        try:
            err = r.json()
        except ValueError:
            err = {"message": r.text}
        detail = err.get("message") or err.get("detail") or r.text
        raise HTTPException(r.status_code, detail if isinstance(detail, str) else json.dumps(detail))
    return r.json() if r.content else {}


def my_session(user: str) -> dict | None:
    items = call("GET", "/sessions", params={"user_id": user, "status": ACTIVE})["items"]
    return items[0] if items else None


@app.get("/api/me")
def me(request: Request):
    user = current_user(request)
    return {"user": user, "plans": {k: v["label"] for k, v in PLANS.items()}}


@app.get("/api/environments")
def environments(request: Request):
    current_user(request)
    return {"environments": call("GET", "/environments")["items"], "capacity": call("GET", "/capacity")}


@app.get("/api/session")
def get_session(request: Request):
    user = current_user(request)
    session = my_session(user)
    workspace = None
    try:
        workspace = call("GET", f"/users/{user}/workspace")
    except HTTPException as e:
        if e.status_code != 404:
            raise
    return {"session": session, "workspace": workspace}


class Start(BaseModel):
    environment_id: str
    plan: str = "free"


@app.post("/api/session")
def start(body: Start, request: Request):
    user = current_user(request)
    plan = PLANS.get(body.plan)
    if not plan:
        raise HTTPException(400, "unknown plan")
    return call("POST", "/sessions", json={
        "user_id": user, "environment_id": body.environment_id,
        "limits": plan["limits"], "metadata": {"plan": body.plan, "source": "poc-web"},
        "queue_if_full": True,  # wait for a free place instead of "try later"
    })


@app.post("/api/session/desktop")
def desktop_link(request: Request):
    """Single-use link (2 minutes) that opens the desktop and leaves a cookie for it."""
    session = my_session(current_user(request))
    if not session:
        raise HTTPException(404, "no session")
    return call("POST", f"/sessions/{session['id']}/access-token")


@app.post("/api/session/extend")
def extend(request: Request):
    session = my_session(current_user(request))
    if not session:
        raise HTTPException(404, "no session")
    return call("POST", f"/sessions/{session['id']}/extend", json={"minutes": 15})


@app.delete("/api/session")
def stop(request: Request):
    session = my_session(current_user(request))
    if not session:
        raise HTTPException(404, "no session")
    return call("DELETE", f"/sessions/{session['id']}")


@app.get("/api/events")
def my_events(request: Request):
    user = current_user(request)
    return {"events": [e for e in reversed(events) if e.get("user_id") == user][:30]}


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


@app.get("/")
def index():
    return FileResponse(os.path.join(os.path.dirname(__file__), "static", "index.html"))
