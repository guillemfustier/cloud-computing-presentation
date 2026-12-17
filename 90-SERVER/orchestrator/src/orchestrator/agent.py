"""Node agent: runs on each extra GPU machine and lets the main server's orchestrator start and
watch sessions there. It is the same Docker backend as on the main server, behind a token.

    uvicorn orchestrator.agent:app --host <address> --port 8001

Settings (SIM_ environment variables, see 90-SERVER/node/.env.example): SIM_API_TOKEN (the token
the main server uses, made by scripts/node-setup.sh), SIM_NODE_NAME, SIM_PUBLISH_HOST (address the
main server reaches this machine on), and the budgets SIM_CPU_BUDGET / SIM_MEMORY_BUDGET_MB.
"""
import dataclasses
import logging
import secrets
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from . import __version__
from .backends.base import Backend, LaunchSpec
from .catalog import Environment
from .config import Settings, get_settings

log = logging.getLogger("agent")


class ProbeRequest(BaseModel):
    process: str | None = None


class VolumeRequest(BaseModel):
    user_id: str


class SizeRequest(BaseModel):
    path: str


def create_agent_app(settings: Settings | None = None, backend: Backend | None = None) -> FastAPI:
    settings = settings or get_settings()
    if backend is None:
        from .backends import make_backend

        backend = make_backend(settings)
    b = backend
    bearer = HTTPBearer(auto_error=False)

    def auth(creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> None:
        if creds is None or not secrets.compare_digest(creds.credentials, settings.api_token):
            raise HTTPException(401, "missing or invalid node token")

    app = FastAPI(title="GPU node agent", version=__version__, dependencies=[Depends(auth)], docs_url=None, redoc_url=None, openapi_url=None)
    p = "/agent/v1"

    @app.get(p + "/info")
    def info(images: Annotated[list[str], Query()] = []):  # noqa: B006 (FastAPI copies it)
        return {
            "node": settings.node_name,
            "version": __version__,
            "cpu_budget": settings.cpu_budget,
            "memory_budget_mb": settings.memory_budget_mb,
            "gpus": [dataclasses.asdict(g) for g in b.gpus()],
            "images": {i: b.image_available(i) for i in images},
        }

    @app.post(p + "/containers")
    def start(body: dict):
        body["environment"] = Environment.model_validate(body["environment"])
        spec = LaunchSpec(**body)
        try:
            return {"id": b.start(spec)}
        except Exception as e:  # image missing, GPU not available...
            log.exception("start of %s failed", spec.session_id)
            raise HTTPException(409, f"could not start container: {e}")

    @app.get(p + "/containers")
    def managed():
        return b.managed_containers()

    @app.get(p + "/containers/{cid}/state")
    def state(cid: str):
        return {"state": b.state(cid)}

    @app.get(p + "/containers/{cid}/exit-code")
    def exit_code(cid: str):
        return {"exit_code": b.exit_code(cid)}

    @app.post(p + "/containers/{cid}/ready")
    def ready(cid: str, environment: Environment):
        return {"ready": b.ready(cid, environment)}

    @app.post(p + "/containers/{cid}/probe")
    def probe(cid: str, body: ProbeRequest):
        r = b.probe(cid, body.process)
        return dataclasses.asdict(r) if r else None

    @app.delete(p + "/containers/{cid}")
    def stop(cid: str):
        b.stop(cid)
        return {"stopped": True}

    @app.get(p + "/containers/{cid}/endpoints")
    def endpoints(cid: str):
        e = b.endpoints(cid)
        return dataclasses.asdict(e) if e else None

    @app.post(p + "/containers/{cid}/workspace-size")
    def workspace_size(cid: str, body: SizeRequest):
        return {"size_mb": b.measure_workspace(cid, body.path)}

    @app.get(p + "/session-vram")
    def session_vram():
        return b.session_vram()

    @app.put(p + "/volumes/{name}")
    def ensure_volume(name: str, body: VolumeRequest):
        b.ensure_volume(name, body.user_id)
        return {"ok": True}

    @app.delete(p + "/volumes/{name}")
    def delete_volume(name: str):
        return {"deleted": b.delete_volume(name)}

    return app


def __getattr__(name: str):
    if name == "app":
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        return create_agent_app()
    raise AttributeError(name)
