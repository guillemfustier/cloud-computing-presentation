"""Sessions on another GPU machine, through its node agent (agent.py) over HTTP.

The agent runs the same Docker backend there. Calls that only read are forgiving (a node that does
not answer looks like "nothing known right now"); `state` and `managed_containers` raise
NodeUnavailable instead, so the orchestrator leaves that node's sessions alone until it is back
rather than taking them for crashed.
"""
import dataclasses
import logging
import time

import httpx

from ..catalog import Environment
from .base import ContainerState, Endpoints, GpuInfo, LaunchSpec, Probe

log = logging.getLogger(__name__)


class NodeUnavailable(Exception):
    pass


@dataclasses.dataclass
class NodeInfo:
    node: str
    version: str
    cpu_budget: float
    memory_budget_mb: int
    gpus: list[GpuInfo]
    images: dict[str, bool]


class RemoteBackend:
    def __init__(self, name: str, url: str, token: str, http: httpx.Client | None = None, timeout_s: float = 5.0):
        self.name = name
        self.url = url.rstrip("/") + "/agent/v1"
        self.http = http or httpx.Client(timeout=timeout_s)
        self.headers = {"Authorization": f"Bearer {token}"}
        self.info_cache: NodeInfo | None = None
        self.info_at = 0.0

    def _call(self, method: str, path: str, **kw):
        try:
            r = self.http.request(method, self.url + path, headers=self.headers, **kw)
        except httpx.HTTPError as e:
            raise NodeUnavailable(f"{self.name}: {e}") from e
        if r.status_code >= 500 or r.status_code in (401, 403):
            raise NodeUnavailable(f"{self.name}: HTTP {r.status_code} {r.text[:200]}")
        r.raise_for_status()
        return r.json() if r.content else None

    # ------------------------------------------------------------- node state

    def refresh(self, images: list[str]) -> NodeInfo:
        """Ask the node for its budgets, GPUs and which of these images it has. Raises NodeUnavailable."""
        d = self._call("GET", "/info", params={"images": images})
        self.info_cache = NodeInfo(
            node=d["node"],
            version=d["version"],
            cpu_budget=d["cpu_budget"],
            memory_budget_mb=d["memory_budget_mb"],
            gpus=[GpuInfo(**g) for g in d["gpus"]],
            images=d["images"],
        )
        self.info_at = time.monotonic()
        return self.info_cache

    # ------------------------------------------------------------- Backend protocol

    def start(self, spec: LaunchSpec) -> str:
        body = dataclasses.asdict(spec) | {"environment": spec.environment.model_dump(mode="json")}
        try:
            return self._call("POST", "/containers", json=body, timeout=60)["id"]  # create + start
        except httpx.HTTPStatusError as e:
            raise RuntimeError(f"node {self.name}: {e.response.text[:300]}") from e

    def state(self, container_id: str) -> ContainerState:
        return self._call("GET", f"/containers/{container_id}/state")["state"]

    def ready(self, container_id: str, environment: Environment) -> bool:
        try:
            return bool(self._call("POST", f"/containers/{container_id}/ready", json=environment.model_dump(mode="json"))["ready"])
        except (NodeUnavailable, httpx.HTTPStatusError):
            return False

    def probe(self, container_id: str, process: str | None) -> Probe | None:
        try:
            d = self._call("POST", f"/containers/{container_id}/probe", json={"process": process})
        except (NodeUnavailable, httpx.HTTPStatusError):
            return None
        return Probe(**d) if d else None

    def exit_code(self, container_id: str) -> int | None:
        try:
            return self._call("GET", f"/containers/{container_id}/exit-code")["exit_code"]
        except (NodeUnavailable, httpx.HTTPStatusError):  # agents older than training jobs: unknown
            return None

    def stop(self, container_id: str) -> None:
        try:
            self._call("DELETE", f"/containers/{container_id}", timeout=30)  # Docker waits up to 10 s
        except (NodeUnavailable, httpx.HTTPStatusError) as e:
            # Removed as an orphan when the node answers again
            log.warning("stop %s on %s: %s", container_id[:12], self.name, e)

    def managed_containers(self) -> dict[str, str]:
        return self._call("GET", "/containers")

    def gpus(self) -> list[GpuInfo]:
        return self.info_cache.gpus if self.info_cache else []

    def session_vram(self) -> dict[str, int]:
        try:
            return self._call("GET", "/session-vram")
        except (NodeUnavailable, httpx.HTTPStatusError):
            return {}

    def image_available(self, image: str) -> bool:
        return bool(self.info_cache and self.info_cache.images.get(image))

    def ensure_volume(self, name: str, user_id: str) -> None:
        self._call("PUT", f"/volumes/{name}", json={"user_id": user_id})

    def delete_volume(self, name: str) -> bool:
        return bool(self._call("DELETE", f"/volumes/{name}")["deleted"])

    def measure_workspace(self, container_id: str, path: str) -> int | None:
        try:
            return self._call("POST", f"/containers/{container_id}/workspace-size", json={"path": path}, timeout=40)["size_mb"]  # du, 30 s max
        except (NodeUnavailable, httpx.HTTPStatusError):
            return None

    def endpoints(self, container_id: str) -> Endpoints | None:
        try:
            d = self._call("GET", f"/containers/{container_id}/endpoints")
        except (NodeUnavailable, httpx.HTTPStatusError):
            return None
        return Endpoints(**d) if d else None
