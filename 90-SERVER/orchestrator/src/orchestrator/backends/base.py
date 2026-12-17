"""What the orchestrator needs from the execution layer. Docker today; k3s could implement it later."""
from dataclasses import dataclass, field
from typing import Literal, Protocol

from ..catalog import Environment

ContainerState = Literal["running", "exited", "missing"]

# Labels put on every container the orchestrator creates
LABEL_MANAGED = "sim.managed"
LABEL_SESSION = "sim.session_id"
LABEL_USER = "sim.user_id"
LABEL_ENV = "sim.environment_id"
LABEL_WORKSPACE = "sim.workspace"  # on workspace volumes, with sim.user_id
LABEL_NODE = "sim.node"  # GPU machine that runs the container (missing on old containers: "local")

LOCAL_NODE = "local"  # the machine the orchestrator itself runs on


def container_name(session_id: str) -> str:
    return f"sim-{session_id}"


# User of the desktop inside the session image (Selkies login)
DESKTOP_USER = "ubuntu"


@dataclass(frozen=True)
class SlotPorts:
    zenoh: int


@dataclass
class LaunchSpec:
    session_id: str
    user_id: str
    environment: Environment
    password: str  # desktop login inside the container; the proxy sends it, users never see it
    zenoh_user: str
    zenoh_password: str
    cpus: float
    memory_mb: int
    public_host: str
    workspace_volume: str | None = None  # mounted at environment.runtime.workspace_path
    extra_env: dict[str, str] = field(default_factory=dict)
    rtc_config: str | None = None  # TURN servers for the video (ice.py), written to /tmp/rtc.json
    command: list[str] | None = None  # instead of the environment's (training: learner or actor)


@dataclass(frozen=True)
class Endpoints:
    """Where the proxy reaches a session: its desktop (HTTP) and its Zenoh router (TCP)."""

    desktop_url: str  # http://host:port
    zenoh_address: str  # host:port


@dataclass(frozen=True)
class GpuInfo:
    index: int
    name: str
    vram_total_mb: int
    vram_free_mb: int
    utilization_pct: float
    # For monitoring only (None when the GPU does not report it)
    temperature_c: float | None = None
    power_w: float | None = None
    power_limit_w: float | None = None
    encoder_pct: float | None = None
    decoder_pct: float | None = None


@dataclass(frozen=True)
class Probe:
    """What is happening inside a running session's container."""

    process_alive: bool | None  # None: nothing to watch
    oom_kills: int  # processes killed so far for going over the memory cap
    desktop_connected: bool = False  # a browser has the desktop open (Selkies signalling)
    ros_connections: int = 0  # connections to the session's Zenoh router from outside the session
    gpu_busy: bool = False  # a process of the session is computing on the GPU (not just holding memory)


class Backend(Protocol):
    def start(self, spec: LaunchSpec) -> str:
        """Start the session's container. Returns its id. Raises on failure."""

    def state(self, container_id: str) -> ContainerState: ...

    def ready(self, container_id: str, environment: Environment) -> bool:
        """True once the session can be used (desktop answering)."""

    def probe(self, container_id: str, process: str | None) -> Probe | None:
        """Look inside the container: is `process` (pgrep -f pattern) alive, how many OOM kills.
        None if the container could not be inspected right now."""

    def exit_code(self, container_id: str) -> int | None:
        """Exit code of a container that has exited. None if it is running, gone or unknown."""

    def stop(self, container_id: str) -> None:
        """Stop and remove. Must not fail if the container is already gone."""

    def managed_containers(self) -> dict[str, str]:
        """Containers created by the orchestrator: {container_id: session_id}."""

    def gpus(self) -> list[GpuInfo]: ...

    def session_vram(self) -> dict[str, int]:
        """GPU memory in MB used by each session container right now: {container_id: MB}.
        Containers using no GPU memory are left out."""

    def image_available(self, image: str) -> bool:
        """The environment's image is on this server (built or pulled)."""

    def ensure_volume(self, name: str, user_id: str) -> None:
        """Create the user's workspace volume if it does not exist yet."""

    def delete_volume(self, name: str) -> bool:
        """Delete a workspace volume and its files. False if it did not exist."""

    def measure_workspace(self, container_id: str, path: str) -> int | None:
        """Size in MB of the workspace mounted in a running container. None if not measurable now."""

    def endpoints(self, container_id: str) -> Endpoints | None:
        """Desktop and Zenoh addresses of a session for the proxy. None if not known (yet)."""
