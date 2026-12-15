import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from collections import deque

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

API = os.environ.get("SIM_API_URL", "http://sim-orchestrator:8000/v1")
TOKEN = os.environ["SIM_API_TOKEN"]
WEBHOOK_SECRET = os.environ.get("SIM_WEBHOOK_SECRET", "")
COOKIE_SECRET = (os.environ.get("POC_SECRET") or TOKEN).encode()
ACTIVE = "pending,queued,starting,running,stopping"

PLANS = {
    "free": {"label": "Free: 30 min, no saved files",
             "limits": {"max_duration_minutes": 30, "idle_timeout_minutes": 10, "persistent_workspace": False}},
    "pro": {"label": "Pro: 2 h, saved files (5 GB)",
            "limits": {"max_duration_minutes": 120, "idle_timeout_minutes": 20,
                       "persistent_workspace": True, "workspace_quota_mb": 5120}},
    "enterprise": {"label": "Enterprise: 8 h, saved files (20 GB)",
                   "limits": {"max_duration_minutes": 480, "idle_timeout_minutes": 30,
                              "persistent_workspace": True, "workspace_quota_mb": 20480}},
}

app = FastAPI(title="Simulation platform PoC")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
api = httpx.Client(base_url=API, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=15)
events: deque[dict] = deque(maxlen=500)


DB_PATH = os.environ.get("POC_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "users.db"))
PBKDF2_ITER = 200_000


def q(sql: str, args: tuple = (), one: bool = False):
    """Ejecuta una consulta en SQLite abriendo y cerrando la conexión (suficiente para un PoC)."""
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        cur = con.execute(sql, args)
        rows = [dict(r) for r in cur.fetchall()]
        con.commit()
        return (rows[0] if rows else None) if one else rows
    finally:
        con.close()


def hash_pw(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITER)
    return f"{salt.hex()}${dk.hex()}"


def check_pw(password: str, stored: str) -> bool:
    try:
        salt_hex, _ = stored.split("$")
        return hmac.compare_digest(hash_pw(password, bytes.fromhex(salt_hex)), stored)
    except ValueError:
        return False


def new_user(username: str, email: str, password: str, role: str, plan: str) -> dict:
    uid = "u_" + secrets.token_hex(8)  # id opaco: es lo único que ve el orquestador
    q("INSERT INTO users (id, username, email, password_hash, role, plan, created_at) VALUES (?,?,?,?,?,?,?)",
      (uid, username, email, hash_pw(password), role, plan, time.strftime("%Y-%m-%d %H:%M:%S")))
    return q("SELECT * FROM users WHERE id=?", (uid,), one=True)


def init_db():
    q("""CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user',
        plan TEXT NOT NULL DEFAULT 'free', created_at TEXT NOT NULL)""")
    if not q("SELECT 1 FROM users LIMIT 1"):
        pw = os.environ.get("POC_ADMIN_PASSWORD", "admin123")
        new_user("admin", "admin@localhost", pw, "admin", "enterprise")
        print("[poc] usuario inicial creado: admin (cambia la contraseña)")


init_db()


def _sign(user: str) -> str:
    return hmac.new(COOKIE_SECRET, user.encode(), hashlib.sha256).hexdigest()[:32]


def set_session_cookie(response: Response, uid: str):
    response.set_cookie("poc_user", f"{uid}.{_sign(uid)}", httponly=True, samesite="lax", max_age=7 * 86400)


def current_row(request: Request) -> dict:
    raw = request.cookies.get("poc_user", "")
    uid, _, sig = raw.rpartition(".")
    if not uid or not hmac.compare_digest(sig, _sign(uid)):
        raise HTTPException(401, "not logged in")
    row = q("SELECT * FROM users WHERE id=?", (uid,), one=True)
    if not row:  # cookie válida pero usuario borrado
        raise HTTPException(401, "not logged in")
    return row


def current_user(request: Request) -> str:
    # Mismo contrato que antes: devuelve el user_id opaco que se pasa al orquestador.
    return current_row(request)["id"]


def require_admin(request: Request) -> dict:
    row = current_row(request)
    if row["role"] != "admin":
        raise HTTPException(403, "admin only")
    return row


def public(row: dict) -> dict:
    return {"user_id": row["id"], "username": row["username"], "email": row["email"],
            "role": row["role"], "plan": row["plan"], "created_at": row["created_at"]}


def check_new_password(pw: str):
    if len(pw) < 8:
        raise HTTPException(400, "la contraseña debe tener al menos 8 caracteres")


class Register(BaseModel):
    username: str
    email: str
    password: str
    plan: str = "free"


class Login(BaseModel):
    identifier: str
    password: str


@app.post("/api/register")
def register(body: Register, response: Response):
    username, email = body.username.strip().lower(), body.email.strip().lower()
    if not (3 <= len(username) <= 32) or not all(c.isalnum() or c in "._-" for c in username):
        raise HTTPException(400, "usuario: 3-32 caracteres (letras, números, . _ -)")
    if "@" not in email or len(email) > 120:
        raise HTTPException(400, "email no válido")
    check_new_password(body.password)
    if body.plan not in PLANS:
        raise HTTPException(400, "unknown plan")
    if q("SELECT 1 FROM users WHERE username=? OR email=?", (username, email), one=True):
        raise HTTPException(409, "usuario o email ya registrado")
    row = new_user(username, email, body.password, "user", body.plan)
    set_session_cookie(response, row["id"])
    return public(row)


@app.post("/api/login")
def login(body: Login, response: Response):
    ident = body.identifier.strip().lower()
    row = q("SELECT * FROM users WHERE username=? OR email=?", (ident, ident), one=True)
    if not row or not check_pw(body.password, row["password_hash"]):
        raise HTTPException(401, "credenciales incorrectas")
    set_session_cookie(response, row["id"])
    return public(row)


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie("poc_user")
    return {}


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


def safe_call(method: str, path: str, fallback, **kw):
    """Igual que call(), pero si el backend (p. ej. el mock) no implementa la ruta
    o no responde, devuelve el valor de respaldo en vez de propagar el error."""
    try:
        return call(method, path, **kw)
    except HTTPException as e:
        if e.status_code in (404, 405, 501, 502, 503):
            return fallback
        raise


def my_session(user: str) -> dict | None:
    items = call("GET", "/sessions", params={"user_id": user, "status": ACTIVE})["items"]
    return items[0] if items else None


@app.get("/api/me")
def me(request: Request):
    return {**public(current_row(request)), "plans": {k: v["label"] for k, v in PLANS.items()}}


class PlanBody(BaseModel):
    plan: str


class PwBody(BaseModel):
    current_password: str
    new_password: str


@app.patch("/api/me/plan")
def set_my_plan(body: PlanBody, request: Request):
    row = current_row(request)
    if body.plan not in PLANS:
        raise HTTPException(400, "unknown plan")
    q("UPDATE users SET plan=? WHERE id=?", (body.plan, row["id"]))
    return {"plan": body.plan}


@app.patch("/api/me/password")
def set_my_password(body: PwBody, request: Request):
    row = current_row(request)
    if not check_pw(body.current_password, row["password_hash"]):
        raise HTTPException(403, "la contraseña actual no es correcta")
    check_new_password(body.new_password)
    q("UPDATE users SET password_hash=? WHERE id=?", (hash_pw(body.new_password), row["id"]))
    return {}


class AdminPatch(BaseModel):
    plan: str | None = None
    role: str | None = None
    delete: bool = False


@app.get("/api/admin/users")
def admin_users(request: Request):
    require_admin(request)
    return {"users": [public(r) for r in q("SELECT * FROM users ORDER BY created_at")]}


@app.patch("/api/admin/users/{user_id}")
def admin_patch_user(user_id: str, body: AdminPatch, request: Request):
    admin = require_admin(request)
    target = q("SELECT * FROM users WHERE id=?", (user_id,), one=True)
    if not target:
        raise HTTPException(404, "user not found")
    if user_id == admin["id"] and (body.delete or (body.role and body.role != "admin")):
        raise HTTPException(400, "no puedes borrarte ni quitarte el rol admin a ti mismo")
    if body.delete:
        q("DELETE FROM users WHERE id=?", (user_id,))
        return {"deleted": user_id}
    if body.plan is not None:
        if body.plan not in PLANS:
            raise HTTPException(400, "unknown plan")
        q("UPDATE users SET plan=? WHERE id=?", (body.plan, user_id))
    if body.role is not None:
        if body.role not in ("user", "admin"):
            raise HTTPException(400, "unknown role")
        q("UPDATE users SET role=? WHERE id=?", (body.role, user_id))
    return public(q("SELECT * FROM users WHERE id=?", (user_id,), one=True))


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
        "queue_if_full": True,
    })


@app.post("/api/session/desktop")
def desktop_link(request: Request):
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


# ---- Webhook del orquestador (firma HMAC-SHA256 del cuerpo en X-Signature) ----
@app.post("/api/webhooks/sim")
async def webhook(request: Request):
    body = await request.body()
    if WEBHOOK_SECRET:
        expected = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
        got = request.headers.get("X-Signature", "").removeprefix("sha256=")
        if not hmac.compare_digest(expected, got):
            raise HTTPException(401, "bad signature")
    try:
        data = json.loads(body)
    except ValueError:
        raise HTTPException(400, "invalid json")
    data.setdefault("ts", time.time())
    events.append(data)
    return {"ok": True}


# ---- Rutas nuevas para la consola ----
@app.get("/api/nodes")
def nodes(request: Request):
    current_user(request)
    return safe_call("GET", "/nodes", {"items": []})


@app.get("/api/usage")
def usage(request: Request):
    user = current_user(request)
    return safe_call("GET", "/usage", {"items": [], "totals": {}}, params={"user_id": user})


@app.get("/api/sessions/history")
def sessions_history(request: Request):
    user = current_user(request)
    return safe_call("GET", "/sessions", {"items": []},
                     params={"user_id": user, "status": "stopped,failed,expired"})


@app.delete("/api/workspace")
def delete_workspace(request: Request):
    user = current_user(request)
    return call("DELETE", f"/users/{user}/workspace")


@app.post("/api/environments/reload")
def reload_environments(request: Request):
    current_user(request)
    return safe_call("POST", "/environments/reload", {"reloaded": False, "note": "not supported by backend"})
