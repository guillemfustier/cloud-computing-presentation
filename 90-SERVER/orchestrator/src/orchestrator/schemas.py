"""Request and response bodies of the API. Kept in line with ../../openapi.yaml."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from .catalog import Resources, RosInfo

SessionStatus = Literal["pending", "queued", "starting", "running", "stopping", "stopped", "failed"]
StopReason = Literal["user", "expired", "idle", "quota_exceeded", "admin", "error", "completed", "paused"]


class Error(BaseModel):
    code: str
    message: str


class EnvironmentOut(BaseModel):
    id: str
    name: str
    description: str
    kind: Literal["desktop", "headless", "training"]
    thumbnail_url: str | None
    tags: list[str]
    resources: Resources
    ros: RosInfo | None  # null: no ROS 2 in this environment
    # kind training: actors allowed, steps allowed, algorithm, resources of the learner
    training: dict | None = None
    # The environment's image is on the server. If false, sessions of it cannot be created.
    available: bool = True


class EnvironmentList(BaseModel):
    items: list[EnvironmentOut]


class Limits(BaseModel):
    max_duration_minutes: int = Field(ge=1, le=7 * 24 * 60)
    idle_timeout_minutes: int = Field(ge=1)
    max_concurrent_sessions: int = Field(default=1, ge=1)
    cpus: float | None = Field(default=None, gt=0)
    memory_mb: int | None = Field(default=None, gt=0)
    persistent_workspace: bool = False
    workspace_quota_mb: int | None = None


class CreateSessionRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=128)
    environment_id: str
    limits: Limits
    queue_if_full: bool = False
    metadata: dict[str, str] = {}


class ExtendRequest(BaseModel):
    minutes: int = Field(ge=1, le=1440)


class DesktopInfo(BaseModel):
    # Base address of the desktops. To open this session's desktop the user needs a link with
    # an access token (POST /sessions/{id}/access-token).
    url: str


class SessionRosTunnel(BaseModel):
    """ROS 2 from the Internet through the Cloudflare Tunnel (only when the server offers it)."""
    hostname: str
    # Run on the user's machine (cloudflared installed) and leave it open
    command: str
    zenoh_endpoint: str
    zenoh_config_override: str


class SessionRosInfo(BaseModel):
    distro: str
    # Reachable on the server's network (LAN or Tailscale)
    zenoh_endpoint: str
    username: str
    password: str
    # Ready to use on the user's machine: export ZENOH_CONFIG_OVERRIDE='<this>'
    zenoh_config_override: str
    tunnel: SessionRosTunnel | None = None


class AccessToken(BaseModel):
    token: str
    url: str
    expires_at: datetime


class SimulatorInfo(BaseModel):
    # starting: desktop ready, simulator not seen yet; ok: running; down: it died
    state: Literal["starting", "ok", "down"]
    since: datetime | None = None
    # Processes killed in the session for going over its memory cap
    oom_kills: int = 0


class Connections(BaseModel):
    # A browser has the desktop open. Selkies serves one browser at a time: if true, opening it
    # somewhere else will not work until that one is closed.
    desktop: bool
    # Connections to the session's Zenoh router from outside (a ROS 2 node opens about two)
    ros: int


class SessionWorkspace(BaseModel):
    path: str  # inside the desktop
    size_mb: int | None = None
    quota_mb: int | None = None
    measured_at: datetime | None = None


class Workspace(BaseModel):
    user_id: str
    size_mb: int | None = None  # last measured, while a session of the user was running
    measured_at: datetime | None = None
    over_quota: bool
    in_use: bool  # mounted in an active session
    created_at: datetime
    last_used_at: datetime | None = None


class SessionOut(BaseModel):
    id: str
    user_id: str
    environment_id: str
    status: SessionStatus
    stop_reason: StopReason | None = None
    error: str | None = None
    node: str | None = None  # GPU machine it runs (or ran) on, once launched
    queue_position: int | None = None
    limits: Limits
    created_at: datetime
    started_at: datetime | None = None
    expires_at: datetime | None = None
    stopped_at: datetime | None = None
    last_activity_at: datetime | None = None
    desktop: DesktopInfo | None = None
    ros: SessionRosInfo | None = None
    simulator: SimulatorInfo | None = None
    connections: Connections | None = None
    workspace: SessionWorkspace | None = None
    metadata: dict[str, str] = {}


class SessionList(BaseModel):
    items: list[SessionOut]
    next_cursor: str | None = None


class Usage(BaseModel):
    session_id: str | None = None
    environment_id: str | None = None
    started_at: datetime | None = None
    stopped_at: datetime | None = None
    wall_minutes: float
    gpu_minutes: float
    peak_vram_mb: int | None = None
    avg_cpu: float | None = None


class UserUsage(BaseModel):
    user_id: str
    from_: datetime = Field(alias="from")
    to: datetime
    total: Usage
    sessions: list[Usage]

    model_config = {"populate_by_name": True}


class GpuOut(BaseModel):
    node: str = "local"
    index: int
    name: str
    vram_total_mb: int
    vram_free_mb: int
    utilization_pct: float


class Capacity(BaseModel):
    accepting: bool
    sessions_running: int
    sessions_queued: int
    slots_total: int
    slots_free: int
    cpus_free: float
    memory_free_mb: int
    gpus: list[GpuOut]
    environments_available: list[str]
    nodes: list["NodeOut"] = []


class NodeOut(BaseModel):
    """A GPU machine sessions can run on: "local" (this one) or an extra one with a node agent."""
    name: str
    remote: bool
    url: str | None = None
    online: bool
    enabled: bool
    error: str | None = None
    last_seen: datetime | None = None
    version: str | None = None
    sessions: int
    cpus_budget: float
    cpus_free: float
    memory_budget_mb: int
    memory_free_mb: int
    gpus: list[GpuOut]


class AddNodeRequest(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,31}$")
    # Node agent, e.g. http://100.64.0.7:8001, and its token. Both may be left out to change only
    # `enabled` of a node already added.
    url: str | None = Field(default=None, pattern=r"^https?://")
    token: str | None = Field(default=None, min_length=16)
    enabled: bool = True


class NodeList(BaseModel):
    items: list[NodeOut]


Capacity.model_rebuild()


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    backend: str


# ---------------------------------------------------------------- training jobs

JobStatus = Literal["queued", "running", "evaluating", "completed", "paused", "stopped", "failed"]


class CreateJobRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=128)
    environment_id: str  # an environment of kind training
    actors: int | None = Field(default=None, ge=1)  # default: the environment's default_actors
    total_steps: int | None = Field(default=None, ge=1)  # default: the environment's default_steps
    metadata: dict[str, str] = {}


class ScaleJobRequest(BaseModel):
    actors: int = Field(ge=1)


class JobProgress(BaseModel):
    """Last iteration the learner reported (its metrics.json in the store)."""

    version: int
    env_steps: int
    wall_s: float
    steps_per_s: float
    actors: int
    mean_return: float | None = None
    success_rate: float | None = None
    wait_s: float | None = None
    train_s: float | None = None


class JobPoint(BaseModel):
    env_steps: int
    wall_s: float
    mean_return: float | None = None
    success_rate: float | None = None
    steps_per_s: float
    actors: int


class JobResult(BaseModel):
    """Evaluation of the final policy on targets it never trained on, without exploration noise."""

    version: int
    episodes: int
    success_rate: float
    median_final_distance_m: float | None = None
    video: bool = False  # GET /jobs/{id}/video has it


class JobSessions(BaseModel):
    learner: str | None = None  # status of the learner session
    actors_running: int = 0
    actors_starting: int = 0  # pending, queued or starting


class JobOut(BaseModel):
    id: str
    user_id: str
    environment_id: str
    status: JobStatus
    error: str | None = None
    actors: int  # wanted
    total_steps: int
    algorithm: str
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    sessions: JobSessions
    progress: JobProgress | None = None
    result: JobResult | None = None
    metadata: dict[str, str] = {}


class JobDetail(JobOut):
    # The learning curve, at most ~200 points
    history: list[JobPoint] = []


class JobList(BaseModel):
    items: list[JobOut]
