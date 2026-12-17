"""Fake backend: no Docker and no GPU. For tests and for the web team to develop against the API.

A session becomes ready `startup_s` seconds after it starts. An environment whose image is
"fail" exits right away, to try the failure path.
"""
import threading
import time
import uuid

from ..catalog import Environment
from .base import ContainerState, Endpoints, GpuInfo, LaunchSpec, Probe


class MockBackend:
    def __init__(self, startup_s: float = 2.0, vram_total_mb: int = 12288, host: str = ""):
        self.startup_s = startup_s
        self.host = host  # "": reached by container name (main server), else like a remote node
        self.vram_total_mb = vram_total_mb
        self._lock = threading.Lock()
        # container_id -> (session_id, started monotonic, vram estimate, state)
        self.containers: dict[str, dict] = {}
        self.volumes: dict[str, dict] = {}  # name -> {"user_id", "size_mb"}
        self.missing_images: set[str] = set()

    def start(self, spec: LaunchSpec) -> str:
        cid = uuid.uuid4().hex
        with self._lock:
            self.containers[cid] = {
                "session_id": spec.session_id,
                "t0": time.monotonic(),
                "vram": spec.environment.resources.vram_mb if spec.environment.runtime.gpu else 0,
                "state": "exited" if spec.environment.runtime.image == "fail" else "running",
                "process_alive": True,
                "oom_kills": 0,
                # someone is using it, so tests that are not about idleness are not stopped for it
                "desktop": True,
                "ros": 0,
                "gpu_busy": False,
                "volume": spec.workspace_volume,
                "rtc_config": spec.rtc_config,
                "command": spec.command,
                "env": dict(spec.extra_env),
                "exit_code": 1 if spec.environment.runtime.image == "fail" else None,
            }
        return cid

    def state(self, container_id: str) -> ContainerState:
        with self._lock:
            c = self.containers.get(container_id)
            return c["state"] if c else "missing"

    def ready(self, container_id: str, environment: Environment) -> bool:
        with self._lock:
            c = self.containers.get(container_id)
            return bool(c) and c["state"] == "running" and time.monotonic() - c["t0"] >= self.startup_s

    def probe(self, container_id: str, process: str | None) -> Probe | None:
        with self._lock:
            c = self.containers.get(container_id)
            if not c or c["state"] != "running":
                return None
            return Probe(
                process_alive=c["process_alive"] if process else None,
                oom_kills=c["oom_kills"],
                desktop_connected=c["desktop"],
                ros_connections=c["ros"],
                gpu_busy=c["gpu_busy"],
            )

    def set_users(self, container_id: str, desktop: bool, ros: int = 0) -> None:
        """Test helper: who is connected to the session."""
        with self._lock:
            self.containers[container_id]["desktop"] = desktop
            self.containers[container_id]["ros"] = ros

    def set_gpu_busy(self, container_id: str, busy: bool) -> None:
        """Test helper: a process of the session computes on the GPU (e.g. training)."""
        with self._lock:
            self.containers[container_id]["gpu_busy"] = busy

    def kill_process(self, container_id: str, oom: bool = False) -> None:
        """Test helper: the watched process dies (killed for memory if oom)."""
        with self._lock:
            c = self.containers[container_id]
            c["process_alive"] = False
            c["oom_kills"] += 1 if oom else 0

    def revive_process(self, container_id: str) -> None:
        """Test helper: the user starts the watched process again."""
        with self._lock:
            self.containers[container_id]["process_alive"] = True

    def stop(self, container_id: str) -> None:
        with self._lock:
            self.containers.pop(container_id, None)

    def kill(self, container_id: str) -> None:
        """Test helper: simulate a crash."""
        self.exit(container_id, 137)

    def exit(self, container_id: str, code: int) -> None:
        """Test helper: the container's main process ends with this code."""
        with self._lock:
            self.containers[container_id]["state"] = "exited"
            self.containers[container_id]["exit_code"] = code

    def exit_code(self, container_id: str) -> int | None:
        with self._lock:
            c = self.containers.get(container_id)
            return c["exit_code"] if c and c["state"] == "exited" else None

    def managed_containers(self) -> dict[str, str]:
        with self._lock:
            return {cid: c["session_id"] for cid, c in self.containers.items()}

    def endpoints(self, container_id: str) -> Endpoints | None:
        with self._lock:
            c = self.containers.get(container_id)
        if not c:
            return None
        if self.host:
            return Endpoints(f"http://{self.host}:32768", f"{self.host}:32769")
        return Endpoints(f"http://sim-{c['session_id']}:8080", f"sim-{c['session_id']}:7447")

    def image_available(self, image: str) -> bool:
        return image not in self.missing_images

    def ensure_volume(self, name: str, user_id: str) -> None:
        with self._lock:
            self.volumes.setdefault(name, {"user_id": user_id, "size_mb": 0})

    def delete_volume(self, name: str) -> bool:
        with self._lock:
            return self.volumes.pop(name, None) is not None

    def measure_workspace(self, container_id: str, path: str) -> int | None:
        with self._lock:
            c = self.containers.get(container_id)
            if not c or c["state"] != "running" or not c.get("volume"):
                return None
            return self.volumes[c["volume"]]["size_mb"]

    def session_vram(self) -> dict[str, int]:
        with self._lock:
            return {
                cid: c["vram"]
                for cid, c in self.containers.items()
                if c["state"] == "running" and c["vram"] and time.monotonic() - c["t0"] >= self.startup_s
            }

    def gpus(self) -> list[GpuInfo]:
        # Running sessions use their estimate once ready; starting ones are counted by the orchestrator
        with self._lock:
            used = sum(
                c["vram"]
                for c in self.containers.values()
                if c["state"] == "running" and time.monotonic() - c["t0"] >= self.startup_s
            )
        return [GpuInfo(0, "Mock GPU", self.vram_total_mb, self.vram_total_mb - used, 0.0)]
