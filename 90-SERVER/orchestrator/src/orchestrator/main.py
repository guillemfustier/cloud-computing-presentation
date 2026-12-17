"""HTTP API. Run with:  uvicorn orchestrator.main:app --host 0.0.0.0 --port 8000"""
import logging
import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from . import __version__, schemas
from .backends import make_backend
from .backends.base import Backend
from .catalog import Catalog
from .config import Settings, get_settings
from .db import make_sessionmaker
from .routes import COOKIE
from .service import ApiError, Orchestrator, Reaper

log = logging.getLogger("orchestrator")

ERRORS = {
    401: {"model": schemas.Error},
    404: {"model": schemas.Error},
    409: {"model": schemas.Error},
}


def create_app(settings: Settings | None = None, backend: Backend | None = None, clock=None, training_store=None) -> FastAPI:
    settings = settings or get_settings()
    catalog = Catalog(settings.environments_dir)
    orch = Orchestrator(
        settings,
        catalog,
        backend or make_backend(settings),
        make_sessionmaker(settings.database_url),
        **({"clock": clock} if clock else {}),
        training_store=training_store,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        reaper = None
        if settings.reaper_enabled:
            orch.tick()  # reconcile with Docker before serving
            reaper = Reaper(orch, settings.reaper_interval_s)
            reaper.start()
        log.info("orchestrator up: backend=%s, %d environments", settings.backend, len(catalog.all()))
        yield
        if reaper:
            reaper.stopped.set()

    app = FastAPI(
        title="Simulation Server Orchestrator API",
        version=__version__,
        lifespan=lifespan,
        root_path="",
        docs_url="/docs",
    )
    app.state.orch = orch

    bearer = HTTPBearer(auto_error=False)

    def auth(creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> None:
        if creds is None or not secrets.compare_digest(creds.credentials, settings.api_token):
            raise ApiError(401, "unauthorized", "missing or invalid service token")

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, e: ApiError):
        return JSONResponse({"code": e.code, "message": e.message}, status_code=e.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, e: RequestValidationError):
        return JSONResponse({"code": "invalid_request", "message": str(e.errors())[:2000]}, status_code=400)

    @app.exception_handler(HTTPException)
    async def _http(_: Request, e: HTTPException):
        return JSONResponse({"code": "http_error", "message": str(e.detail)}, status_code=e.status_code)

    v1 = "/v1"
    secured = [Depends(auth)]

    @app.get(v1 + "/health", response_model=schemas.Health, tags=["system"])
    def health():
        return schemas.Health(status="ok", version=__version__, backend=settings.backend)

    @app.get(v1 + "/environments", response_model=schemas.EnvironmentList, tags=["environments"], dependencies=secured, responses=ERRORS)
    def list_environments():
        return {"items": [orch.environment_out(e) for e in catalog.all()]}

    @app.post(v1 + "/environments/reload", response_model=schemas.EnvironmentList, tags=["environments"], dependencies=secured, responses={**ERRORS, 400: {"model": schemas.Error}})
    def reload_environments():
        """Read the environment YAML files again (after adding or editing one). Running sessions are not affected."""
        return {"items": orch.reload_catalog()}

    @app.get(v1 + "/environments/{environment_id}", response_model=schemas.EnvironmentOut, tags=["environments"], dependencies=secured, responses=ERRORS)
    def get_environment(environment_id: str):
        env = catalog.get(environment_id)
        if env is None:
            raise ApiError(404, "not_found", f"environment {environment_id} not found")
        return orch.environment_out(env)

    @app.post(
        v1 + "/sessions",
        response_model=schemas.SessionOut,
        status_code=201,
        tags=["sessions"],
        dependencies=secured,
        responses={**ERRORS, 202: {"model": schemas.SessionOut}, 503: {"model": schemas.Error}},
    )
    def create_session(
        body: schemas.CreateSessionRequest,
        idempotency_key: Annotated[str | None, Header(max_length=128)] = None,
    ):
        out, status = orch.create(body, idempotency_key)
        return JSONResponse(out.model_dump(mode="json"), status_code=status)

    @app.get(v1 + "/sessions", response_model=schemas.SessionList, tags=["sessions"], dependencies=secured, responses=ERRORS)
    def list_sessions(
        user_id: str | None = None,
        status: Annotated[str | None, Query(description="Comma-separated statuses")] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        cursor: str | None = None,
    ):
        statuses = [s.strip() for s in status.split(",") if s.strip()] if status else None
        return orch.list(user_id, statuses, limit, cursor)

    @app.get(v1 + "/sessions/{session_id}", response_model=schemas.SessionOut, tags=["sessions"], dependencies=secured, responses=ERRORS)
    def get_session(session_id: str):
        return orch.get(session_id)

    @app.delete(v1 + "/sessions/{session_id}", response_model=schemas.SessionOut, status_code=202, tags=["sessions"], dependencies=secured, responses=ERRORS)
    def stop_session(session_id: str, reason: Literal["user", "admin", "quota_exceeded"] = "user"):
        return orch.stop(session_id, reason)

    @app.post(v1 + "/sessions/{session_id}/extend", response_model=schemas.SessionOut, tags=["sessions"], dependencies=secured, responses=ERRORS)
    def extend_session(session_id: str, body: schemas.ExtendRequest):
        return orch.extend(session_id, body.minutes)

    @app.post(v1 + "/sessions/{session_id}/access-token", response_model=schemas.AccessToken, tags=["sessions"], dependencies=secured, responses=ERRORS)
    def access_token(session_id: str):
        return orch.access_token(session_id)

    @app.get(v1 + "/users/{user_id}/workspace", response_model=schemas.Workspace, tags=["workspaces"], dependencies=secured, responses=ERRORS)
    def get_workspace(user_id: str):
        return orch.get_workspace(user_id)

    @app.delete(v1 + "/users/{user_id}/workspace", status_code=204, tags=["workspaces"], dependencies=secured, responses=ERRORS)
    def delete_workspace(user_id: str):
        orch.delete_workspace(user_id)
        return Response(status_code=204)

    @app.get(v1 + "/sessions/{session_id}/usage", response_model=schemas.Usage, tags=["usage"], dependencies=secured, responses=ERRORS)
    def session_usage(session_id: str):
        return orch.session_usage(session_id)

    @app.get(v1 + "/usage", response_model=schemas.UserUsage, response_model_by_alias=True, tags=["usage"], dependencies=secured, responses=ERRORS)
    def user_usage(user_id: str, from_: Annotated[datetime, Query(alias="from")], to: datetime):
        return orch.user_usage(user_id, from_, to)

    # ------------------------------------------------------------------ training jobs

    @app.post(v1 + "/jobs", response_model=schemas.JobOut, status_code=201, tags=["jobs"], dependencies=secured, responses={**ERRORS, 400: {"model": schemas.Error}, 503: {"model": schemas.Error}})
    def create_job(body: schemas.CreateJobRequest):
        """Start a training job: one learner and N actor sessions of an environment of kind
        training. They start now if they fit, else they wait in the queue after the desktops."""
        return orch.create_job(body)

    @app.get(v1 + "/jobs", response_model=schemas.JobList, tags=["jobs"], dependencies=secured, responses=ERRORS)
    def list_jobs(user_id: str | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 50):
        return orch.list_jobs(user_id, limit)

    @app.get(v1 + "/jobs/{job_id}", response_model=schemas.JobDetail, tags=["jobs"], dependencies=secured, responses=ERRORS)
    def get_job(job_id: str):
        """State, sessions, last progress, learning curve and, once evaluated, the result."""
        return orch.get_job(job_id)

    @app.delete(v1 + "/jobs/{job_id}", response_model=schemas.JobOut, status_code=202, tags=["jobs"], dependencies=secured, responses=ERRORS)
    def stop_job(job_id: str):
        return orch.stop_job(job_id)

    @app.post(v1 + "/jobs/{job_id}/pause", response_model=schemas.JobOut, tags=["jobs"], dependencies=secured, responses=ERRORS)
    def pause_job(job_id: str):
        """Stop its sessions, keeping the checkpoint. Frees the CPUs for other users."""
        return orch.pause_job(job_id)

    @app.post(v1 + "/jobs/{job_id}/resume", response_model=schemas.JobOut, tags=["jobs"], dependencies=secured, responses=ERRORS)
    def resume_job(job_id: str):
        return orch.resume_job(job_id)

    @app.patch(v1 + "/jobs/{job_id}", response_model=schemas.JobOut, tags=["jobs"], dependencies=secured, responses={**ERRORS, 400: {"model": schemas.Error}})
    def scale_job(job_id: str, body: schemas.ScaleJobRequest):
        """Change the number of actors while it trains. New ones join at the next version."""
        return orch.scale_job(job_id, body.actors)

    @app.get(v1 + "/jobs/{job_id}/video", tags=["jobs"], dependencies=secured, responses={**ERRORS, 200: {"content": {"video/mp4": {}}}})
    def job_video(job_id: str):
        return Response(orch.job_video(job_id), media_type="video/mp4")

    @app.get(v1 + "/jobs/{job_id}/model", tags=["jobs"], dependencies=secured, responses={**ERRORS, 200: {"content": {"application/octet-stream": {}}}})
    def job_model(job_id: str):
        """The last published policy (NumPy .npz: weights and observation normalisation)."""
        version, blob = orch.job_model(job_id)
        return Response(blob, media_type="application/octet-stream", headers={
            "Content-Disposition": f'attachment; filename="{job_id}-v{version}.npz"',
            "X-Policy-Version": str(version),
        })

    @app.get(v1 + "/capacity", response_model=schemas.Capacity, tags=["system"], dependencies=secured, responses=ERRORS)
    def capacity():
        return orch.capacity()

    @app.get(v1 + "/nodes", response_model=schemas.NodeList, tags=["nodes"], dependencies=secured, responses=ERRORS)
    def list_nodes():
        """GPU machines: this one ("local") and the extra ones, with whether they answer and what is free."""
        return {"items": orch.list_nodes()}

    @app.put(v1 + "/nodes/{name}", response_model=schemas.NodeOut, tags=["nodes"], dependencies=secured, responses={**ERRORS, 400: {"model": schemas.Error}, 502: {"model": schemas.Error}})
    def put_node(name: str, body: schemas.AddNodeRequest):
        """Add (or update) an extra GPU machine running the node agent. It must answer now.
        enabled=false: keeps its sessions, gets no new ones (to take it out gently)."""
        if body.name != name:
            raise ApiError(400, "invalid_request", "name in the path and in the body differ")
        return orch.add_node(body)

    @app.delete(v1 + "/nodes/{name}", status_code=204, tags=["nodes"], dependencies=secured, responses=ERRORS)
    def delete_node(name: str):
        orch.remove_node(name)
        return Response(status_code=204)

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        # No token, for Prometheus. Not reachable through the proxy (it only forwards /_sim/).
        return Response(orch.metrics(), media_type="text/plain; version=0.0.4")

    # ---------------------------------------------------------------- pages for the proxy
    # Reached through https://<server>/_sim/... (the proxy), not part of the platform's API.

    @app.get("/_sim/enter", include_in_schema=False)
    def enter(token: str = ""):
        try:
            cookie, max_age = orch.enter(token)
        except ApiError as e:
            return _page(e.status, "Cannot open the desktop", e.message + ". Open it again from the platform.")
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(COOKIE, cookie, max_age=max_age, path="/", secure=True, httponly=True, samesite="lax")
        return resp

    @app.get("/_sim/auth", include_in_schema=False)
    def forward_auth(request: Request):
        ok = orch.check_cookie(request.cookies.get(COOKIE))
        return Response(status_code=200 if ok else 401)

    @app.api_route("/_sim/no-session", methods=["GET", "POST", "HEAD"], include_in_schema=False)
    def no_session():
        return _page(404, "No desktop here", "Open your session from the platform to get to its desktop.")

    return app


def _page(status: int, title: str, text: str) -> HTMLResponse:
    html = (
        "<!doctype html><meta charset=utf-8><title>{t}</title>"
        "<body style='font-family:sans-serif;max-width:32em;margin:4em auto'><h1>{t}</h1><p>{x}</p>"
    ).format(t=title, x=text)
    return HTMLResponse(html, status_code=status)


def _app_from_env() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return create_app()


def __getattr__(name: str):
    # `uvicorn orchestrator.main:app` builds the app lazily, so importing this module in tests
    # does not require SIM_API_TOKEN or Docker.
    if name == "app":
        return _app_from_env()
    raise AttributeError(name)
