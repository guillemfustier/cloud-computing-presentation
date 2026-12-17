"""Session lifecycle: admission, launch, stop, expiry, queue and reconciliation with Docker.

All state changes go through `Orchestrator` under one lock, so the API threads and the
background loop never allocate the same slot or resources twice.
"""
import hashlib
import logging
import secrets
import threading
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession
from sqlalchemy.orm import sessionmaker

from . import schemas
from .backends.base import DESKTOP_USER, LOCAL_NODE, Backend, LaunchSpec, SlotPorts
from .backends.remote_backend import NodeUnavailable, RemoteBackend
from .catalog import Catalog, Environment
from .config import Settings
from .db import ACTIVE_STATUSES, HOLDING_STATUSES, JOB_ACTIVE_STATUSES, EventRow, JobRow, NodeRow, SessionRow, WorkspaceRow, utcnow
from .ice import IceConfig
from .nodes import Node
from .routes import Routes
from .tokens import make_cookie, make_jwt, read_cookie, read_jwt
from .webhooks import deliver_pending

log = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _z(dt: datetime | None) -> datetime | None:
    """Naive UTC (database) -> aware UTC (API)."""
    return dt.replace(tzinfo=timezone.utc) if dt else None


def _naive(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


class Orchestrator:
    def __init__(
        self,
        settings: Settings,
        catalog: Catalog,
        backend: Backend,
        db: sessionmaker,
        clock=utcnow,
        ice: IceConfig | None = None,
        remote_backend=RemoteBackend,
        training_store=None,
    ):
        self.settings = settings
        self.ice = ice or IceConfig(settings)
        self.catalog = catalog
        self.backend = backend  # this machine's
        self.db = db
        self.clock = clock
        self.lock = threading.RLock()
        # GPU machines: this one plus the ones in the nodes table. remote_backend(name, url, token)
        # makes the client of a node agent (tests pass a fake).
        self.remote_backend = remote_backend
        self.nodes: dict[str, Node] = {
            LOCAL_NODE: Node(LOCAL_NODE, backend, remote=False, cpu_budget=settings.cpu_budget, memory_budget_mb=settings.memory_budget_mb)
        }
        with self.db() as db:
            for n in db.scalars(select(NodeRow)):
                self._attach_node(n)
        self._last_probe: dict[str, datetime] = {}  # session id -> last look inside its container
        self._last_probe_ok: dict[str, datetime] = {}  # session id -> last look that got an answer
        self._last_measure: dict[str, datetime] = {}  # session id -> last workspace size measurement
        self._used_tokens: dict[str, float] = {}  # access token id -> expiry (single use)
        self.routes = Routes(settings.routes_dir, settings.internal_url)
        self.routes.write_base()
        # Where training jobs keep everything (None: no training jobs on this server)
        if training_store is None and settings.training_store_url:
            from .training_store import TrainingStore

            training_store = TrainingStore(settings.training_store_url, settings.training_bucket, settings.training_access_key, settings.training_secret_key)
        self.training_store = training_store

    # ------------------------------------------------------------------ helpers

    def ports(self, slot: int) -> SlotPorts:
        return SlotPorts(zenoh=self.settings.zenoh_port_base + slot)

    def _epoch(self) -> float:
        return self.clock().replace(tzinfo=timezone.utc).timestamp()

    @staticmethod
    def _effective(env: Environment, limits: schemas.Limits) -> tuple[float, int, int]:
        r = env.resources
        cpus = min(r.cpus, limits.cpus) if limits.cpus else r.cpus
        mem = min(r.memory_mb, limits.memory_mb) if limits.memory_mb else r.memory_mb
        vram = r.vram_mb if env.runtime.gpu else 0
        return cpus, mem, vram

    @staticmethod
    def _holding(db: DbSession) -> list[SessionRow]:
        return list(db.scalars(select(SessionRow).where(SessionRow.status.in_(HOLDING_STATUSES))))

    def _free_slot(self, holding: list[SessionRow]) -> int | None:
        used = {h.slot for h in holding}
        return next((k for k in range(self.settings.slots) if k not in used), None)

    # ------------------------------------------------------------------ nodes

    def _attach_node(self, n: NodeRow) -> Node:
        node = Node(n.name, self.remote_backend(n.name, n.url, n.token), remote=True, cpu_budget=0, memory_budget_mb=0, url=n.url, enabled=n.enabled, online=False)
        self.nodes[n.name] = node
        return node

    def _images(self) -> "list[str]":
        return sorted({e.runtime.image for e in self.catalog.all()})

    def _refresh_nodes(self, force: bool = False) -> None:
        for node in list(self.nodes.values()):
            node.refresh(self._images(), self.clock(), self.settings.node_refresh_s, force,
                         self.settings.node_offline_refresh_s)

    def _node(self, row: SessionRow) -> Node | None:
        return self.nodes.get(row.node or LOCAL_NODE)

    def _b(self, row: SessionRow) -> Backend:
        node = self._node(row)
        if node is None:
            raise NodeUnavailable(f"node {row.node} was removed")
        return node.backend

    def _reachable(self, row: SessionRow) -> bool:
        node = self._node(row)
        return node is not None and node.online

    def _node_fit(self, node: Node, holding: "list[SessionRow]", cpus: float, mem: int, vram: int) -> tuple[str | None, int]:
        """(None, free RAM left after it) if the session fits on this node, else (reason, 0)."""
        mine = [h for h in holding if (h.node or LOCAL_NODE) == node.name]
        if sum(h.cpus for h in mine) + cpus > node.cpu_budget + 1e-9:
            return "not enough CPU", 0
        free_mem = node.memory_budget_mb - sum(h.memory_mb for h in mine)
        if mem > free_mem:
            return "not enough RAM", 0
        if vram > 0:
            gpus = node.backend.gpus()
            if gpus:
                # Sessions still starting have not allocated their VRAM yet: count their estimate
                pending_vram = sum(h.vram_mb for h in mine if h.status == "starting")
                free = max(g.vram_free_mb for g in gpus) - self.settings.vram_margin_mb - pending_vram
                if free < vram:
                    return "not enough GPU memory", 0
        return None, free_mem - mem

    def _place(self, db: DbSession, cpus: float, mem: int, vram: int, image: str, user_id: str | None = None, workspace: bool = False, job: bool = False) -> tuple[Node | None, str | None]:
        """Node where a session with these resources can start now (the one with most RAM left),
        or the reason why none can. Sessions of training jobs (job=True) need no slot, and run on
        this machine only: the training store is reached on its sessions network."""
        holding = self._holding(db)
        if not job and self._free_slot(holding) is None:
            return None, "no free session slot"
        nodes = [n for n in self.nodes.values() if n.online and n.enabled and not (job and n.remote)]
        if workspace and user_id:
            ws = db.get(WorkspaceRow, user_id)
            if ws is not None:  # the user's files are on one machine: the session goes there
                nodes = [n for n in nodes if n.name == (ws.node or LOCAL_NODE)]
                if not nodes:
                    return None, f"the user's workspace is on GPU node {ws.node}, which is not available"
        reasons = []
        best: tuple[int, bool, Node] | None = None
        for node in nodes:
            if not node.backend.image_available(image):
                reasons.append("image not on the node")
                continue
            if node.remote and not self.ice.cloudflare:
                reasons.append("remote nodes need Cloudflare TURN for the video")
                continue
            reason, left = self._node_fit(node, holding, cpus, mem, vram)
            if reason:
                reasons.append(reason)
            elif best is None or (left, node.local) > best[:2]:
                best = (left, node.local, node)
        if best:
            return best[2], None
        # The local node's reason first (with a single machine, the only one)
        return None, (reasons[0] if reasons else "no GPU node available")

    def _emit(self, db: DbSession, type_: str, row: SessionRow, **extra) -> None:
        now = self.clock()
        payload = {
            "event_id": "evt_" + uuid.uuid4().hex,
            "type": type_,
            "occurred_at": _z(now).isoformat(),
            "session_id": row.id,
            "user_id": row.user_id,
            "stop_reason": row.stop_reason,
            "expires_at": _z(row.expires_at).isoformat() if row.expires_at else None,
            "usage": None,
            "metadata": row.meta or {},
            **extra,
        }
        db.add(EventRow(id=payload["event_id"], payload=payload, created_at=now, next_attempt_at=now))

    def _launch(self, db: DbSession, row: SessionRow, env: Environment, node: Node) -> None:
        if row.job_id is None:
            slot = self._free_slot(self._holding(db))
            assert slot is not None, "admission must be checked before launching"
            row.slot = slot
        row.node = node.name
        row.password = secrets.token_urlsafe(18)
        row.zenoh_password = secrets.token_urlsafe(18)
        row.status = "starting"
        row.starting_at = self.clock()
        spec = LaunchSpec(
            session_id=row.id,
            user_id=row.user_id,
            environment=env,
            password=row.password,
            zenoh_user=row.id,
            zenoh_password=row.zenoh_password,
            cpus=row.cpus,
            memory_mb=row.memory_mb,
            public_host=self.settings.public_host,
        )
        if row.job_id is not None:
            job = db.get(JobRow, row.job_id)
            spec.command = env.training.learner_command if row.role == "learner" else env.training.actor_command
            spec.extra_env = self._job_env(job, row)
        if env.runtime.profile == "selkies":
            # Our coturn only relays inside this machine: sessions on other nodes use Cloudflare's
            spec.rtc_config, row.turn_username = self.ice.make(row.id, self.settings.turn_credentials_ttl_s, coturn=not node.remote)
        try:
            if row.limits.get("persistent_workspace"):
                ws = self._workspace_row(db, row.user_id, create=True, node=node.name)
                node.backend.ensure_volume(ws.volume, row.user_id)
                ws.last_used_at = self.clock()
                row.workspace_volume = spec.workspace_volume = ws.volume
            row.container_id = node.backend.start(spec)
            if env.runtime.profile == "selkies":
                self._add_routes(row)
        except Exception as e:  # image missing, port busy, Docker down, node gone...
            log.exception("start of %s failed", row.id)
            self._fail(db, row, f"could not start container: {e}")
        db.flush()

    def _add_routes(self, row: SessionRow) -> bool:
        """Proxy routes to the session's desktop and Zenoh (only if the environment has ROS 2).
        False if its addresses are not known yet."""
        ep = self._b(row).endpoints(row.container_id) if row.container_id else None
        if ep is None:
            return False
        env = self.catalog.get(row.environment_id)
        zenoh = ep.zenoh_address if env is None or env.ros is not None else None
        self.routes.add(row.id, ep.desktop_url, DESKTOP_USER, row.password, zenoh, row.slot)
        return True

    def _stop_container(self, row: SessionRow) -> None:
        try:
            self._b(row).stop(row.container_id)
        except NodeUnavailable as e:  # removed as an orphan if the node comes back
            log.warning("could not stop %s: %s", row.id, e)

    def _fail(self, db: DbSession, row: SessionRow, message: str) -> None:
        self.routes.remove(row.id)
        if row.container_id:
            self._stop_container(row)
        self._revoke_turn(row)
        row.status = "failed"
        row.stop_reason = "error"
        row.error = message[:1000]
        row.stopped_at = self.clock()
        self._emit(db, "session.failed", row)

    def _finish(self, db: DbSession, row: SessionRow, reason: str, error: str | None = None) -> None:
        self.routes.remove(row.id)
        if row.workspace_volume and row.container_id and row.status == "running":
            self._measure_workspace(db, row)  # last size, while the files are still mounted
        if row.container_id:
            row.status = "stopping"
            db.flush()
            self._stop_container(row)
        self._revoke_turn(row)
        row.status = "stopped"
        row.stop_reason = reason
        row.error = error
        row.stopped_at = self.clock()
        self._report_usage(db, row, row.stopped_at)
        self._emit(db, "session.stopped", row, usage=self.usage(row).model_dump(mode="json"))

    def _revoke_turn(self, row: SessionRow) -> None:
        if row.turn_username:
            self.ice.revoke(row.turn_username)
            row.turn_username = None

    def _get_row(self, db: DbSession, session_id: str) -> SessionRow:
        row = db.get(SessionRow, session_id)
        if row is None:
            raise ApiError(404, "not_found", f"session {session_id} not found")
        return row

    # ------------------------------------------------------------------ output

    @staticmethod
    def _zenoh_override(endpoint: str, row: SessionRow) -> str:
        return (
            f'mode="client";connect/endpoints=["{endpoint}"];'
            f'transport/auth/usrpwd/user="{row.id}";transport/auth/usrpwd/password="{row.zenoh_password}"'
        )

    def to_out(self, db: DbSession, row: SessionRow) -> schemas.SessionOut:
        out = schemas.SessionOut(
            id=row.id,
            user_id=row.user_id,
            environment_id=row.environment_id,
            status=row.status,
            stop_reason=row.stop_reason,
            error=row.error,
            limits=schemas.Limits.model_validate(row.limits),
            created_at=_z(row.created_at),
            started_at=_z(row.started_at),
            expires_at=_z(row.expires_at),
            stopped_at=_z(row.stopped_at),
            last_activity_at=_z(row.last_activity_at),
            metadata=row.meta or {},
            node=(row.node or LOCAL_NODE) if row.container_id else None,
        )
        if row.status == "queued":
            out.queue_position = 1 + db.scalar(
                select(func.count())
                .select_from(SessionRow)
                .where(SessionRow.status == "queued", SessionRow.created_at < row.created_at)
            )
        env = self.catalog.get(row.environment_id)
        if row.status == "running" and row.slot is not None and env and env.runtime.profile == "selkies":
            out.desktop = schemas.DesktopInfo(url=self.settings.public_url + "/")
        if out.desktop and env and env.ros is not None:  # no ROS 2 in the environment: no Zenoh
            endpoint = f"tcp/{self.settings.public_host}:{self.ports(row.slot).zenoh}"
            out.ros = schemas.SessionRosInfo(
                distro=env.ros.distro,
                zenoh_endpoint=endpoint,
                username=row.id,
                password=row.zenoh_password or "",
                zenoh_config_override=self._zenoh_override(endpoint, row),
            )
            if self.settings.ros_tunnel_host:
                host = self.settings.ros_tunnel_host.replace("{slot}", str(row.slot))
                local = "tcp/127.0.0.1:7447"
                out.ros.tunnel = schemas.SessionRosTunnel(
                    hostname=host,
                    command=f"cloudflared access tcp --hostname {host} --url 127.0.0.1:7447",
                    zenoh_endpoint=local,
                    zenoh_config_override=self._zenoh_override(local, row),
                )
        if row.status == "running":
            out.connections = schemas.Connections(desktop=bool(row.desktop_connected), ros=row.ros_connections or 0)
        if row.workspace_volume and row.status in HOLDING_STATUSES:
            ws = db.get(WorkspaceRow, row.user_id)
            out.workspace = schemas.SessionWorkspace(
                path=env.runtime.workspace_path if env else "",
                size_mb=ws.size_mb if ws else None,
                quota_mb=row.limits.get("workspace_quota_mb"),
                measured_at=_z(ws.measured_at) if ws else None,
            )
        if row.status == "running" and row.sim_state:
            out.simulator = schemas.SimulatorInfo(state=row.sim_state, since=_z(row.sim_state_since), oom_kills=row.oom_kills or 0)
        return out

    def usage(self, row: SessionRow) -> schemas.Usage:
        return self._usage_between(row, None, None)

    def _usage_between(self, row: SessionRow, start: datetime | None, end: datetime | None) -> schemas.Usage:
        wall = 0.0
        if row.started_at:
            a = max(row.started_at, start) if start else row.started_at
            b = row.stopped_at or self.clock()
            b = min(b, end) if end else b
            wall = max(0.0, (b - a).total_seconds() / 60)
        return schemas.Usage(
            session_id=row.id,
            environment_id=row.environment_id,
            started_at=_z(row.started_at),
            stopped_at=_z(row.stopped_at),
            wall_minutes=round(wall, 3),
            gpu_minutes=round(wall if row.vram_mb > 0 else 0.0, 3),
        )

    # ------------------------------------------------------------------ API operations

    def create(self, req: schemas.CreateSessionRequest, idempotency_key: str | None) -> tuple[schemas.SessionOut, int]:
        with self.lock, self.db() as db:
            if idempotency_key:
                existing = db.scalar(select(SessionRow).where(SessionRow.idempotency_key == idempotency_key))
                if existing:
                    return self.to_out(db, existing), (202 if existing.status == "queued" else 201)

            env = self.catalog.get(req.environment_id)
            if env is None:
                raise ApiError(404, "not_found", f"environment {req.environment_id} not found")
            if env.kind == "training":
                raise ApiError(400, "invalid_request", f"{env.id} is a training environment: POST /jobs")
            if not self._image_somewhere(env.runtime.image):
                raise ApiError(503, "environment_unavailable", f"the image of {env.id} is not on the server")

            active = db.scalar(
                select(func.count())
                .select_from(SessionRow)
                .where(SessionRow.user_id == req.user_id, SessionRow.status.in_(ACTIVE_STATUSES), SessionRow.job_id.is_(None))
            )
            if active >= req.limits.max_concurrent_sessions:
                raise ApiError(409, "concurrent_limit", f"user already has {active} active session(s)")

            cpus, mem, vram = self._effective(env, req.limits)
            node, reason = self._place(db, cpus, mem, vram, env.runtime.image, req.user_id, req.limits.persistent_workspace)
            if reason and not req.queue_if_full:
                raise ApiError(503, "no_capacity", reason)

            row = SessionRow(
                id="ses_" + secrets.token_hex(6),
                user_id=req.user_id,
                environment_id=env.id,
                status="queued" if reason else "pending",
                limits=req.limits.model_dump(),
                meta=req.metadata,
                queue_if_full=req.queue_if_full,
                idempotency_key=idempotency_key,
                cpus=cpus,
                memory_mb=mem,
                vram_mb=vram,
                created_at=self.clock(),
            )
            db.add(row)
            db.flush()
            if node:
                self._launch(db, row, env, node)
            db.commit()
            return self.to_out(db, row), (202 if row.status == "queued" else 201)

    def get(self, session_id: str) -> schemas.SessionOut:
        with self.db() as db:
            return self.to_out(db, self._get_row(db, session_id))

    def list(self, user_id: str | None, statuses: list[str] | None, limit: int, cursor: str | None) -> schemas.SessionList:
        offset = int(cursor) if cursor and cursor.isdigit() else 0
        with self.db() as db:
            q = select(SessionRow).order_by(SessionRow.created_at.desc(), SessionRow.id)
            if user_id:
                q = q.where(SessionRow.user_id == user_id)
            if statuses:
                q = q.where(SessionRow.status.in_(statuses))
            rows = list(db.scalars(q.offset(offset).limit(limit + 1)))
            more = len(rows) > limit
            return schemas.SessionList(
                items=[self.to_out(db, r) for r in rows[:limit]],
                next_cursor=str(offset + limit) if more else None,
            )

    def stop(self, session_id: str, reason: str = "user") -> schemas.SessionOut:
        with self.lock, self.db() as db:
            row = self._get_row(db, session_id)
            if row.status in ("pending", "queued"):
                row.status, row.stop_reason, row.stopped_at = "stopped", reason, self.clock()
                self._emit(db, "session.stopped", row, usage=self.usage(row).model_dump(mode="json"))
            elif row.status in HOLDING_STATUSES:
                self._finish(db, row, reason)
            db.commit()
            return self.to_out(db, row)

    def extend(self, session_id: str, minutes: int) -> schemas.SessionOut:
        with self.lock, self.db() as db:
            row = self._get_row(db, session_id)
            if row.status != "running":
                raise ApiError(409, "not_running", f"session is {row.status}")
            row.expires_at = row.expires_at + timedelta(minutes=minutes)
            row.expiring_notified = False
            db.commit()
            return self.to_out(db, row)

    # ------------------------------------------------------------------ training jobs

    def _job_env(self, job: JobRow, row: SessionRow) -> dict[str, str]:
        """What a learner or actor needs: where the job's files are in the store, and its role."""
        s = self.settings
        return {
            "STORE": f"s3://{s.training_bucket}/{job.id}",
            "S3_ENDPOINT_URL": s.training_store_url,
            "AWS_ACCESS_KEY_ID": s.training_access_key,
            "AWS_SECRET_ACCESS_KEY": s.training_secret_key,
            "AWS_DEFAULT_REGION": "us-east-1",
            "TOTAL_STEPS": str(job.total_steps),
            "ACTOR_ID": row.id,
            "TORCH_THREADS": str(max(1, int(row.cpus))),
        }

    def _training_env(self, environment_id: str) -> Environment:
        env = self.catalog.get(environment_id)
        if env is None:
            raise ApiError(404, "not_found", f"environment {environment_id} not found")
        if env.kind != "training" or env.training is None:
            raise ApiError(400, "invalid_request", f"{env.id} is not a training environment")
        return env

    def _get_job(self, db: DbSession, job_id: str) -> JobRow:
        job = db.get(JobRow, job_id)
        if job is None:
            raise ApiError(404, "not_found", f"job {job_id} not found")
        return job

    def _job_sessions(self, db: DbSession, job_id: str) -> "list[SessionRow]":
        return list(db.scalars(select(SessionRow).where(SessionRow.job_id == job_id).order_by(SessionRow.created_at)))

    def _new_job_session(self, db: DbSession, job: JobRow, env: Environment, role: str) -> SessionRow:
        res = env.training.learner if role == "learner" else env.resources
        limits = schemas.Limits(max_duration_minutes=self.settings.training_max_minutes, idle_timeout_minutes=self.settings.training_max_minutes)
        row = SessionRow(
            id="ses_" + secrets.token_hex(6),
            user_id=job.user_id,
            environment_id=env.id,
            status="queued",
            limits=limits.model_dump(),
            meta={"job_id": job.id, "role": role},
            queue_if_full=True,
            cpus=res.cpus,
            memory_mb=res.memory_mb,
            vram_mb=res.vram_mb if env.runtime.gpu else 0,
            created_at=self.clock(),
            job_id=job.id,
            role=role,
        )
        db.add(row)
        db.flush()
        # Straight away if it fits and nobody is waiting for a desktop; else the queue starts it
        waiting = db.scalar(select(func.count()).select_from(SessionRow).where(SessionRow.status == "queued", SessionRow.job_id.is_(None)))
        node, _ = (None, None) if waiting else self._place(db, row.cpus, row.memory_mb, row.vram_mb, env.runtime.image, job=True)
        if node:
            row.status = "pending"
            self._launch(db, row, env, node)
        return row

    def _stop_job_sessions(self, db: DbSession, job: JobRow, reason: str, role: str | None = None) -> None:
        for row in self._job_sessions(db, job.id):
            if role and row.role != role:
                continue
            if row.status in ("pending", "queued"):
                row.status, row.stop_reason, row.stopped_at = "stopped", reason, self.clock()
                self._emit(db, "session.stopped", row, usage=self.usage(row).model_dump(mode="json"))
            elif row.status in HOLDING_STATUSES:
                self._finish(db, row, reason)

    def _end_job(self, db: DbSession, job: JobRow, status: str, error: str | None = None) -> None:
        self._stop_job_sessions(db, job, "completed" if status == "completed" else ("error" if status == "failed" else "user"))
        job.status, job.error, job.finished_at = status, error, self.clock()
        log.info("job %s %s%s", job.id, status, f": {error}" if error else "")

    def _reconcile_jobs(self, db: DbSession) -> None:
        for job in list(db.scalars(select(JobRow).where(JobRow.status.in_(JOB_ACTIVE_STATUSES)))):
            self._reconcile_job(db, job)

    def _reconcile_job(self, db: DbSession, job: JobRow) -> None:
        """Keep one learner and job.actors actors; end the job when its learner ends."""
        env = self.catalog.get(job.environment_id)
        if env is None or env.training is None:
            self._end_job(db, job, "failed", "environment no longer exists")
            return
        sessions = self._job_sessions(db, job.id)
        learners = [r for r in sessions if r.role == "learner"]
        learner = learners[-1] if learners else None
        if learner is None:
            learner = self._new_job_session(db, job, env, "learner")
        if learner.status == "stopped" and learner.stop_reason == "completed":
            self._end_job(db, job, "completed")
            return
        if learner.status in ("stopped", "failed"):
            self._end_job(db, job, "failed", f"the learner stopped: {learner.error or learner.stop_reason}")
            return

        failures = sum(1 for r in sessions if r.role == "actor" and r.stop_reason == "error")
        job.actor_failures = failures
        if failures > self.settings.training_max_actor_failures:
            self._end_job(db, job, "failed", f"{failures} actor sessions failed")
            return

        if learner.status == "running":
            if job.started_at is None:
                job.started_at = self.clock()
            done = self._progress_done(job)
            job.status = "evaluating" if done else "running"
        if job.status == "evaluating":
            return  # the actors end by themselves; no new ones

        actors = [r for r in sessions if r.role == "actor" and r.status in ACTIVE_STATUSES]
        for _ in range(job.actors - len(actors)):
            self._new_job_session(db, job, env, "actor")
        if len(actors) > job.actors:
            # Fewer actors: the ones not started yet first, then the newest
            extra = sorted(actors, key=lambda r: (r.status in HOLDING_STATUSES, -r.created_at.timestamp()))
            for row in extra[: len(actors) - job.actors]:
                if row.status in ("pending", "queued"):
                    row.status, row.stop_reason, row.stopped_at = "stopped", "user", self.clock()
                else:
                    self._finish(db, row, "user")

    def _progress_done(self, job: JobRow) -> bool:
        rows = self.training_store.metrics(job.id) if self.training_store else None
        return bool(rows) and rows[-1]["env_steps"] >= job.total_steps

    def create_job(self, req: schemas.CreateJobRequest) -> schemas.JobOut:
        if self.training_store is None:
            raise ApiError(503, "training_unavailable", "this server has no training store (SIM_TRAINING_STORE_URL)")
        env = self._training_env(req.environment_id)
        spec = env.training
        actors = req.actors or spec.default_actors
        steps = req.total_steps or spec.default_steps
        if actors > spec.max_actors:
            raise ApiError(400, "invalid_request", f"at most {spec.max_actors} actors")
        if steps > spec.max_steps:
            raise ApiError(400, "invalid_request", f"at most {spec.max_steps} steps")
        if not self._image_somewhere(env.runtime.image):
            raise ApiError(503, "environment_unavailable", f"the image of {env.id} is not on the server")
        with self.lock, self.db() as db:
            active = db.scalar(select(func.count()).select_from(JobRow).where(JobRow.user_id == req.user_id, JobRow.status.in_(JOB_ACTIVE_STATUSES)))
            if active:
                raise ApiError(409, "concurrent_limit", "the user already has a training running")
            job = JobRow(
                id="job_" + secrets.token_hex(6),
                user_id=req.user_id,
                environment_id=env.id,
                status="queued",
                actors=actors,
                total_steps=steps,
                meta=req.metadata,
                created_at=self.clock(),
            )
            db.add(job)
            db.flush()
            self._reconcile_job(db, job)
            db.commit()
            log.info("job %s created: %s, %d actors, %d steps", job.id, env.id, actors, steps)
            return self._job_out(db, job)

    def get_job(self, job_id: str) -> schemas.JobDetail:
        with self.db() as db:
            job = self._get_job(db, job_id)
            return self._job_out(db, job, detail=True)

    def list_jobs(self, user_id: str | None, limit: int) -> schemas.JobList:
        with self.db() as db:
            q = select(JobRow).order_by(JobRow.created_at.desc()).limit(limit)
            if user_id:
                q = q.where(JobRow.user_id == user_id)
            return schemas.JobList(items=[self._job_out(db, j) for j in db.scalars(q)])

    def stop_job(self, job_id: str) -> schemas.JobOut:
        with self.lock, self.db() as db:
            job = self._get_job(db, job_id)
            if job.status in (*JOB_ACTIVE_STATUSES, "paused"):
                self._end_job(db, job, "stopped")
            db.commit()
            return self._job_out(db, job)

    def pause_job(self, job_id: str) -> schemas.JobOut:
        """Stop every session of the job. The learner saves its checkpoint on SIGTERM (and after
        every iteration), so resume_job continues from the same version."""
        with self.lock, self.db() as db:
            job = self._get_job(db, job_id)
            if job.status not in ("queued", "running"):
                raise ApiError(409, "invalid_state", f"job is {job.status}")
            self._stop_job_sessions(db, job, "paused")
            job.status = "paused"
            db.commit()
            return self._job_out(db, job)

    def resume_job(self, job_id: str) -> schemas.JobOut:
        with self.lock, self.db() as db:
            job = self._get_job(db, job_id)
            if job.status != "paused":
                raise ApiError(409, "invalid_state", f"job is {job.status}")
            active = db.scalar(select(func.count()).select_from(JobRow).where(JobRow.user_id == job.user_id, JobRow.status.in_(JOB_ACTIVE_STATUSES)))
            if active:
                raise ApiError(409, "concurrent_limit", "the user already has a training running")
            env = self._training_env(job.environment_id)
            job.status = "queued"
            self._new_job_session(db, job, env, "learner")
            self._reconcile_job(db, job)
            db.commit()
            return self._job_out(db, job)

    def scale_job(self, job_id: str, actors: int) -> schemas.JobOut:
        with self.lock, self.db() as db:
            job = self._get_job(db, job_id)
            env = self._training_env(job.environment_id)
            if actors > env.training.max_actors:
                raise ApiError(400, "invalid_request", f"at most {env.training.max_actors} actors")
            if job.status not in (*JOB_ACTIVE_STATUSES, "paused"):
                raise ApiError(409, "invalid_state", f"job is {job.status}")
            job.actors = actors
            if job.status in JOB_ACTIVE_STATUSES:
                self._reconcile_job(db, job)
            db.commit()
            return self._job_out(db, job)

    def job_video(self, job_id: str) -> bytes:
        with self.db() as db:
            self._get_job(db, job_id)
        video = self.training_store.video(job_id) if self.training_store else None
        if not video:
            raise ApiError(404, "not_found", "the job has no video (yet)")
        return video

    def job_model(self, job_id: str) -> tuple[int, bytes]:
        with self.db() as db:
            self._get_job(db, job_id)
        model = self.training_store.model(job_id) if self.training_store else None
        if not model:
            raise ApiError(404, "not_found", "the job has not published a policy yet")
        return model

    def _job_out(self, db: DbSession, job: JobRow, detail: bool = False):
        env = self.catalog.get(job.environment_id)
        sessions = self._job_sessions(db, job.id)
        learners = [r for r in sessions if r.role == "learner"]
        actors = [r for r in sessions if r.role == "actor"]
        rows = self.training_store.metrics(job.id) if self.training_store else None
        result = self.training_store.result(job.id) if self.training_store and job.status in ("evaluating", "completed") else None
        fields = dict(
            id=job.id,
            user_id=job.user_id,
            environment_id=job.environment_id,
            status=job.status,
            error=job.error,
            actors=job.actors,
            total_steps=job.total_steps,
            algorithm=env.training.algorithm if env and env.training else "",
            created_at=_z(job.created_at),
            started_at=_z(job.started_at),
            finished_at=_z(job.finished_at),
            sessions=schemas.JobSessions(
                learner=learners[-1].status if learners else None,
                actors_running=sum(1 for r in actors if r.status == "running"),
                actors_starting=sum(1 for r in actors if r.status in ("pending", "queued", "starting")),
            ),
            progress=schemas.JobProgress.model_validate(rows[-1]) if rows else None,
            result=schemas.JobResult.model_validate(result) if result else None,
            metadata=job.meta or {},
        )
        if not detail:
            return schemas.JobOut(**fields)
        step = max(1, -(-len(rows or []) // 200))
        history = [schemas.JobPoint.model_validate(r) for r in (rows or [])[::step]]
        if rows and (len(rows) - 1) % step:
            history.append(schemas.JobPoint.model_validate(rows[-1]))
        return schemas.JobDetail(**fields, history=history)

    # ------------------------------------------------------------------ desktop access

    def access_token(self, session_id: str) -> schemas.AccessToken:
        with self.db() as db:
            row = self._get_row(db, session_id)
            env = self.catalog.get(row.environment_id)
            if row.status != "running":
                raise ApiError(409, "not_running", f"session is {row.status}")
            if not env or env.runtime.profile != "selkies":
                raise ApiError(409, "no_desktop", "this session has no desktop")
        now = self._epoch()
        exp = int(now + self.settings.access_token_ttl_s)
        token = make_jwt(
            self.settings.signing_key,
            {"sid": row.id, "sub": row.user_id, "jti": secrets.token_hex(8), "iat": int(now), "exp": exp},
        )
        return schemas.AccessToken(
            token=token,
            url=f"{self.settings.public_url}/_sim/enter?token={token}",
            expires_at=datetime.fromtimestamp(exp, timezone.utc),
        )

    def enter(self, token: str) -> tuple[str, int]:
        """Exchange an access token for the desktop cookie: (cookie value, max age in s)."""
        now = self._epoch()
        claims = read_jwt(self.settings.signing_key, token, now)
        if not claims or "sid" not in claims:
            raise ApiError(401, "invalid_token", "the link is not valid or has expired")
        with self.lock:
            self._used_tokens = {k: v for k, v in self._used_tokens.items() if v > now}
            if claims.get("jti") in self._used_tokens:
                raise ApiError(401, "invalid_token", "the link has already been used")
            self._used_tokens[claims.get("jti")] = claims["exp"]
        if not self._running(claims["sid"]):
            raise ApiError(410, "session_not_running", "the session is not running")
        max_age = self.settings.desktop_cookie_ttl_s
        return make_cookie(self.settings.signing_key, claims["sid"], int(now + max_age)), max_age

    def check_cookie(self, value: str | None) -> bool:
        """Forward auth: may this browser reach the desktop its cookie names?"""
        sid = read_cookie(self.settings.signing_key, value or "", self._epoch())
        return bool(sid) and self._running(sid)

    def _running(self, session_id: str) -> bool:
        with self.db() as db:
            row = db.get(SessionRow, session_id)
            return row is not None and row.status == "running"

    # ------------------------------------------------------------------ workspaces

    @staticmethod
    def volume_name(user_id: str) -> str:
        # user ids are the platform's: any characters, so the volume name uses a hash
        return "sim-ws-" + hashlib.sha256(user_id.encode()).hexdigest()[:20]

    def _workspace_row(self, db: DbSession, user_id: str, create: bool = False, node: str = LOCAL_NODE) -> WorkspaceRow | None:
        ws = db.get(WorkspaceRow, user_id)
        if ws is None and create:
            ws = WorkspaceRow(user_id=user_id, volume=self.volume_name(user_id), node=node, created_at=self.clock())
            db.add(ws)
            db.flush()
        return ws

    def _measure_workspace(self, db: DbSession, row: SessionRow) -> None:
        env = self.catalog.get(row.environment_id)
        ws = db.get(WorkspaceRow, row.user_id)
        if not env or not ws or not row.container_id:
            return
        try:
            size = self._b(row).measure_workspace(row.container_id, env.runtime.workspace_path)
        except NodeUnavailable:
            return
        if size is None:
            return
        ws.size_mb, ws.measured_at = size, self.clock()
        quota = row.limits.get("workspace_quota_mb")
        over = bool(quota) and size > quota
        if over and not ws.over_quota:
            self._emit(db, "workspace.over_quota", row, workspace={"size_mb": size, "quota_mb": quota})
        ws.over_quota = over

    def _workspace_in_use(self, db: DbSession, user_id: str) -> bool:
        return bool(
            db.scalar(
                select(func.count())
                .select_from(SessionRow)
                .where(SessionRow.user_id == user_id, SessionRow.workspace_volume.is_not(None), SessionRow.status.in_(HOLDING_STATUSES))
            )
        )

    def get_workspace(self, user_id: str) -> schemas.Workspace:
        with self.db() as db:
            ws = self._workspace_row(db, user_id)
            if ws is None:
                raise ApiError(404, "not_found", f"user {user_id} has no workspace")
            return schemas.Workspace(
                user_id=ws.user_id,
                size_mb=ws.size_mb,
                measured_at=_z(ws.measured_at),
                over_quota=ws.over_quota,
                in_use=self._workspace_in_use(db, user_id),
                created_at=_z(ws.created_at),
                last_used_at=_z(ws.last_used_at),
            )

    def delete_workspace(self, user_id: str) -> None:
        """Delete the user's workspace and all its files (for example when the account is closed)."""
        with self.lock, self.db() as db:
            ws = self._workspace_row(db, user_id)
            if ws is None:
                raise ApiError(404, "not_found", f"user {user_id} has no workspace")
            if self._workspace_in_use(db, user_id):
                raise ApiError(409, "workspace_in_use", "stop the user's sessions first")
            node = self.nodes.get(ws.node or LOCAL_NODE)
            if node is None or not node.online:
                raise ApiError(409, "node_unavailable", f"the workspace is on GPU node {ws.node}, which is not available")
            node.backend.delete_volume(ws.volume)
            db.delete(ws)
            db.commit()
            log.info("deleted workspace of %s (%s)", user_id, ws.volume)

    # ------------------------------------------------------------------ catalogue

    def environment_out(self, env: Environment) -> dict:
        return {**env.public(), "available": self._image_somewhere(env.runtime.image)}

    def _image_somewhere(self, image: str) -> bool:
        return any(n.online and n.enabled and n.backend.image_available(image) for n in self.nodes.values())

    def reload_catalog(self) -> "list[dict]":  # quoted: `list` is a method of this class
        """Read the environment files again. On error the current catalogue stays."""
        try:
            self.catalog.reload()
        except Exception as e:
            raise ApiError(400, "invalid_catalogue", f"catalogue not reloaded: {e}"[:2000])
        log.info("catalogue reloaded: %d environments", len(self.catalog.all()))
        return [self.environment_out(e) for e in self.catalog.all()]

    def session_usage(self, session_id: str) -> schemas.Usage:
        with self.db() as db:
            return self.usage(self._get_row(db, session_id))

    def user_usage(self, user_id: str, start: datetime, end: datetime) -> schemas.UserUsage:
        a, b = _naive(start), _naive(end)
        if b <= a:
            raise ApiError(400, "invalid_request", "'to' must be after 'from'")
        with self.db() as db:
            rows = db.scalars(
                select(SessionRow).where(
                    SessionRow.user_id == user_id,
                    SessionRow.started_at.is_not(None),
                    SessionRow.started_at < b,
                    (SessionRow.stopped_at.is_(None)) | (SessionRow.stopped_at > a),
                )
            ).all()
            items = [self._usage_between(r, a, b) for r in rows]
        total = schemas.Usage(
            wall_minutes=round(sum(u.wall_minutes for u in items), 3),
            gpu_minutes=round(sum(u.gpu_minutes for u in items), 3),
        )
        return schemas.UserUsage(user_id=user_id, from_=_z(a), to=_z(b), total=total, sessions=items)

    def capacity(self) -> schemas.Capacity:
        s = self.settings
        with self.lock, self.db() as db:
            holding = self._holding(db)
            queued = db.scalar(select(func.count()).select_from(SessionRow).where(SessionRow.status == "queued"))
            available = [
                e.id
                for e in self.catalog.all()
                if e.kind != "training"
                and self._place(db, *self._effective(e, schemas.Limits(max_duration_minutes=1, idle_timeout_minutes=1)), e.runtime.image)[0]
            ]
            nodes = self._nodes_out(holding)
        usable = [n for n in nodes if n.online and n.enabled]
        return schemas.Capacity(
            accepting=True,
            sessions_running=sum(1 for h in holding if h.status == "running"),
            sessions_queued=queued,
            slots_total=s.slots,
            slots_free=s.slots - sum(1 for h in holding if h.slot is not None),
            cpus_free=round(sum(n.cpus_free for n in usable), 2),
            memory_free_mb=sum(n.memory_free_mb for n in usable),
            gpus=[g for n in usable for g in n.gpus],
            environments_available=available,
            nodes=nodes,
        )

    def _nodes_out(self, holding: "list[SessionRow]") -> "list[schemas.NodeOut]":
        out = []
        for node in self.nodes.values():
            mine = [h for h in holding if (h.node or LOCAL_NODE) == node.name]
            out.append(
                schemas.NodeOut(
                    name=node.name,
                    remote=node.remote,
                    url=node.url or None,
                    online=node.online,
                    enabled=node.enabled,
                    error=node.error,
                    last_seen=_z(node.last_seen) if node.remote else None,
                    version=node.version,
                    sessions=len(mine),
                    cpus_budget=node.cpu_budget,
                    cpus_free=round(node.cpu_budget - sum(h.cpus for h in mine), 2),
                    memory_budget_mb=node.memory_budget_mb,
                    memory_free_mb=node.memory_budget_mb - sum(h.memory_mb for h in mine),
                    gpus=[schemas.GpuOut(node=node.name, **g.__dict__) for g in (node.backend.gpus() if node.online else [])],
                )
            )
        return out

    # ------------------------------------------------------------------ node admin

    def list_nodes(self) -> "list[schemas.NodeOut]":
        # Outside the lock and not forced (the background loop refreshes the nodes too): asking a
        # node that does not answer waits for the agent's timeout, and under the lock that held up
        # every other call to the API
        self._refresh_nodes()
        with self.lock, self.db() as db:
            return self._nodes_out(self._holding(db))

    def add_node(self, req: schemas.AddNodeRequest) -> schemas.NodeOut:
        """Add or update an extra GPU machine. It must answer (agent up, right token)."""
        if req.name == LOCAL_NODE:
            raise ApiError(400, "invalid_request", f"{LOCAL_NODE} is this machine")
        with self.lock, self.db() as db:
            row = db.get(NodeRow, req.name)
            url = req.url or (row.url if row else None)
            token = req.token or (row.token if row else None)
            if not url or not token:
                raise ApiError(400, "invalid_request", "url and token are needed to add a node")
            backend = self.remote_backend(req.name, url, token)
            try:
                info = backend.refresh(self._images())
            except Exception as e:
                raise ApiError(502, "node_unreachable", f"the node agent at {url} did not answer: {e}")
            if info.node != req.name:
                raise ApiError(400, "invalid_request", f"the agent says it is node {info.node!r}, not {req.name!r} (SIM_NODE_NAME)")
            row = row or NodeRow(name=req.name, created_at=self.clock())
            row.url, row.token, row.enabled = url, token, req.enabled
            db.add(row)
            db.commit()
            node = self._attach_node(row)
            node.refresh(self._images(), self.clock(), 0, force=True)
            log.info("GPU node %s added or updated (%s, enabled=%s)", req.name, url, req.enabled)
            return next(n for n in self._nodes_out(self._holding(db)) if n.name == req.name)

    def remove_node(self, name: str) -> None:
        with self.lock, self.db() as db:
            row = db.get(NodeRow, name)
            if row is None:
                raise ApiError(404, "not_found", f"node {name} not found")
            if any((h.node or LOCAL_NODE) == name for h in self._holding(db)):
                raise ApiError(409, "node_in_use", "the node still has sessions: disable it and wait, or stop them")
            db.delete(row)
            db.commit()
            self.nodes.pop(name, None)
            log.info("GPU node %s removed", name)

    # ------------------------------------------------------------------ monitoring

    def metrics(self) -> str:
        """Prometheus text format. Per-container CPU and RAM come from cAdvisor."""
        s = self.settings
        lines: list[str] = []

        def metric(name: str, help_: str, samples: list[tuple[dict, float]], kind: str = "gauge") -> None:
            lines.append(f"# HELP {name} {help_}")
            lines.append(f"# TYPE {name} {kind}")
            for labels, value in samples:
                lab = ",".join(f'{k}="{str(v).replace(chr(92), chr(92) * 2).replace(chr(34), chr(92) + chr(34))}"' for k, v in labels.items())
                lines.append(f"{name}{{{lab}}} {value}" if lab else f"{name} {value}")

        with self.lock, self.db() as db:
            counts = dict(db.execute(select(SessionRow.status, func.count()).group_by(SessionRow.status)).all())
            holding = self._holding(db)
            running = [h for h in holding if h.status == "running"]
            pending_events = db.scalar(select(func.count()).select_from(EventRow).where(EventRow.delivered.is_(False)))
            used: dict[tuple[str, str], float] = {}
            for row in db.scalars(select(SessionRow).where(SessionRow.started_at.is_not(None))):
                key = (row.user_id, row.environment_id)
                used[key] = used.get(key, 0.0) + self.usage(row).wall_minutes
        statuses = ("queued", "starting", "running", "stopping", "stopped", "failed")
        metric("sim_sessions", "Sessions by status", [({"status": st}, counts.get(st, 0)) for st in statuses])
        metric("sim_slots_total", "Session slots", [({}, s.slots)])
        metric("sim_slots_used", "Session slots in use", [({}, sum(1 for h in holding if h.slot is not None))])
        up = [n for n in self.nodes.values() if n.online]
        metric("sim_cpus_budget", "CPUs sessions may reserve (GPU nodes online)", [({}, sum(n.cpu_budget for n in up))])
        metric("sim_cpus_reserved", "CPUs reserved by sessions", [({}, sum(h.cpus for h in holding))])
        metric("sim_memory_budget_bytes", "RAM sessions may reserve (GPU nodes online)", [({}, sum(n.memory_budget_mb for n in up) * 2**20)])
        metric("sim_memory_reserved_bytes", "RAM reserved by sessions", [({}, sum(h.memory_mb for h in holding) * 2**20)])
        on = lambda n: [h for h in holding if (h.node or LOCAL_NODE) == n.name]  # noqa: E731
        nodes = list(self.nodes.values())
        metric("sim_node_up", "1 if the GPU node answers (the local one always does)", [({"node": n.name, "remote": str(n.remote).lower()}, int(n.online)) for n in nodes])
        metric("sim_node_enabled", "1 if the GPU node takes new sessions", [({"node": n.name}, int(n.enabled)) for n in nodes])
        metric("sim_node_sessions", "Sessions holding resources on the node", [({"node": n.name}, len(on(n))) for n in nodes])
        metric("sim_node_cpus_budget", "CPUs sessions may reserve on the node", [({"node": n.name}, n.cpu_budget) for n in up])
        metric("sim_node_cpus_reserved", "CPUs reserved on the node", [({"node": n.name}, sum(h.cpus for h in on(n))) for n in nodes])
        metric("sim_node_memory_budget_bytes", "RAM sessions may reserve on the node", [({"node": n.name}, n.memory_budget_mb * 2**20) for n in up])
        metric("sim_node_memory_reserved_bytes", "RAM reserved on the node", [({"node": n.name}, sum(h.memory_mb for h in on(n)) * 2**20) for n in nodes])
        gpus = [(n.name, g) for n in up for g in n.backend.gpus()]
        lab = lambda node, g: {"node": node, "gpu": g.index, "name": g.name}  # noqa: E731
        metric("sim_gpu_memory_total_bytes", "GPU memory", [(lab(n, g), g.vram_total_mb * 2**20) for n, g in gpus])
        metric("sim_gpu_memory_free_bytes", "Free GPU memory", [(lab(n, g), g.vram_free_mb * 2**20) for n, g in gpus])
        metric("sim_gpu_utilization_ratio", "GPU utilization (0-1)", [(lab(n, g), g.utilization_pct / 100) for n, g in gpus])
        for name, help_, attr, scale in (
            ("sim_gpu_temperature_celsius", "GPU temperature", "temperature_c", 1),
            ("sim_gpu_power_watts", "GPU power draw", "power_w", 1),
            ("sim_gpu_power_limit_watts", "GPU power limit", "power_limit_w", 1),
            ("sim_gpu_encoder_utilization_ratio", "Video encoder (NVENC) utilization (0-1)", "encoder_pct", 0.01),
            ("sim_gpu_decoder_utilization_ratio", "Video decoder utilization (0-1)", "decoder_pct", 0.01),
        ):
            metric(name, help_, [(lab(n, g), getattr(g, attr) * scale) for n, g in gpus if getattr(g, attr) is not None])
        info = lambda h: {"session_id": h.id, "user_id": h.user_id, "environment_id": h.environment_id, "node": h.node or LOCAL_NODE}  # noqa: E731
        metric("sim_session_info", "Running sessions (1 each)", [(info(h), 1) for h in running])
        vram: dict[str, int] = {}
        for n in up:
            vram.update(n.backend.session_vram())
        metric("sim_session_vram_bytes", "GPU memory used by the session", [({"session_id": h.id, "user_id": h.user_id}, vram.get(h.container_id, 0) * 2**20) for h in running])
        metric("sim_session_cpus_limit", "CPUs the session may use", [({"session_id": h.id, "user_id": h.user_id}, h.cpus) for h in running])
        metric("sim_session_memory_limit_bytes", "RAM the session may use", [({"session_id": h.id, "user_id": h.user_id}, h.memory_mb * 2**20) for h in running])
        metric(
            "sim_usage_minutes_total",
            "Minutes of sessions run so far (running ones included), by user and environment",
            [({"user_id": u, "environment_id": e}, round(m, 3)) for (u, e), m in sorted(used.items())],
            kind="counter",
        )
        metric("sim_session_desktop_connected", "1 if a browser has the desktop open", [({"session_id": h.id}, int(bool(h.desktop_connected))) for h in running])
        metric("sim_session_ros_connections", "Zenoh connections from outside", [({"session_id": h.id}, h.ros_connections or 0) for h in running])
        metric("sim_session_simulator_up", "1 if the simulator runs", [({"session_id": h.id}, int(h.sim_state == "ok")) for h in running if h.sim_state])
        metric("sim_session_oom_kills", "Processes killed for memory", [({"session_id": h.id}, h.oom_kills or 0) for h in running])
        metric("sim_webhook_events_pending", "Events not delivered to the platform yet", [({}, pending_events)])
        return "\n".join(lines) + "\n"

    # ------------------------------------------------------------------ background loop

    def _check_simulator(self, db: DbSession, row: SessionRow, now: datetime) -> None:
        """Watch the simulator inside a running session. The session is not stopped when it dies
        (the user may start it again from the desktop): the platform gets an event and decides."""
        env = self.catalog.get(row.environment_id)
        process = env.runtime.watched_process() if env else None
        last = self._last_probe.get(row.id)
        if last and (now - last).total_seconds() < self.settings.probe_interval_s:
            return
        self._last_probe[row.id] = now
        probe = self._b(row).probe(row.container_id, process)
        if probe is None:
            return

        self._last_probe_ok[row.id] = now
        row.desktop_connected = probe.desktop_connected
        row.ros_connections = probe.ros_connections
        gpu_in_use = probe.gpu_busy and env is not None and env.runtime.gpu_counts_as_activity
        if probe.desktop_connected or probe.ros_connections or gpu_in_use:
            row.last_activity_at = now
            row.idle_warned = False

        new_ooms = probe.oom_kills > (row.oom_kills or 0)
        row.oom_kills = probe.oom_kills
        if not process or probe.process_alive is None:
            return

        state = row.sim_state or "starting"
        if probe.process_alive:
            if state != "ok":
                row.sim_state, row.sim_state_since = "ok", now
                if state == "down":
                    self._emit(db, "session.simulator_up", row, simulator=self._sim_payload(row))
            return
        grace_over = (now - row.started_at).total_seconds() >= self.settings.sim_start_grace_s
        if state == "ok" or (state == "starting" and (grace_over or new_ooms)):
            row.sim_state, row.sim_state_since = "down", now
            cause = "out_of_memory" if new_ooms else ("exited" if state == "ok" else "never_started")
            log.warning("session %s: simulator down (%s)", row.id, cause)
            self._emit(db, "session.simulator_down", row, simulator={**self._sim_payload(row), "cause": cause})

    def _check_idle(self, db: DbSession, row: SessionRow, now: datetime) -> bool:
        """Stop the session if nobody has used it for limits.idle_timeout_minutes. True if stopped.

        "Used" means a browser with the desktop open or a ROS 2 connection from outside, or, in
        environments with runtime.gpu_counts_as_activity, a process computing on the GPU. Only
        decided on fresh information: if the container could not be looked at lately, wait."""
        last_ok = self._last_probe_ok.get(row.id)
        if last_ok is None or (now - last_ok).total_seconds() > 3 * self.settings.probe_interval_s:
            return False
        timeout = timedelta(minutes=row.limits["idle_timeout_minutes"])
        idle_for = now - (row.last_activity_at or row.started_at)
        if idle_for >= timeout:
            log.info("session %s idle for %s: stopping", row.id, idle_for)
            self._finish(db, row, "idle")
            return True
        warn_at = timeout - timedelta(minutes=self.settings.idle_warning_minutes)
        if not row.idle_warned and idle_for >= warn_at:
            row.idle_warned = True
            self._emit(db, "session.idle_warning", row, stops_at=_z(now + timeout - idle_for).isoformat())
        return False

    def _report_usage(self, db: DbSession, row: SessionRow, until: datetime) -> None:
        """usage.tick with the usage since the previous one. The ticks of a session add up to its
        total: the last one is sent when it stops, just before session.stopped."""
        start = row.usage_reported_until or row.started_at
        if start is None or until <= start:
            return
        u = self._usage_between(row, start, until)
        u.started_at, u.stopped_at = _z(start), _z(until)
        row.usage_reported_until = until
        self._emit(db, "usage.tick", row, usage=u.model_dump(mode="json"))

    @staticmethod
    def _sim_payload(row: SessionRow) -> dict:
        return {"state": row.sim_state, "oom_kills": row.oom_kills or 0}

    def tick(self) -> None:
        """One pass of the background loop. Safe to call at any time."""
        s = self.settings
        self._refresh_nodes()
        with self.lock, self.db() as db:
            now = self.clock()

            for row in list(db.scalars(select(SessionRow).where(SessionRow.status == "starting"))):
                env = self.catalog.get(row.environment_id)
                if not self._reachable(row):
                    if (now - row.starting_at).total_seconds() > s.startup_timeout_s:
                        self._fail(db, row, f"GPU node {row.node} not answering")
                    continue
                try:
                    state = self._b(row).state(row.container_id) if row.container_id else "missing"
                except NodeUnavailable:
                    continue
                if row.job_id is not None and state == "exited" and self._b(row).exit_code(row.container_id) == 0:
                    self._finish(db, row, "completed")  # a short job that ended before we looked
                elif state != "running" or env is None:
                    self._fail(db, row, "container exited during startup")
                elif self._b(row).ready(row.container_id, env):
                    if env.runtime.profile == "selkies" and row.id not in self.routes.sessions():
                        self._add_routes(row)  # addresses were not known at launch
                    row.status = "running"
                    row.started_at = row.last_activity_at = row.usage_reported_until = now
                    row.expires_at = now + timedelta(minutes=row.limits["max_duration_minutes"])
                    if env.runtime.watched_process():
                        row.sim_state, row.sim_state_since = "starting", now
                    self._emit(db, "session.running", row)
                elif (now - row.starting_at).total_seconds() > s.startup_timeout_s:
                    self._fail(db, row, f"not ready after {s.startup_timeout_s:.0f} s")

            for row in list(db.scalars(select(SessionRow).where(SessionRow.status == "running"))):
                try:
                    # A node that does not answer: its sessions are left alone (not taken for
                    # crashed) until it is back, except for the end of their time
                    state = self._b(row).state(row.container_id) if self._reachable(row) else None
                except NodeUnavailable as e:
                    log.warning("session %s: %s", row.id, e)
                    state = None
                if state is None:
                    if now >= row.expires_at:
                        self._finish(db, row, "expired")
                    continue
                if state != "running":
                    code = self._b(row).exit_code(row.container_id) if row.job_id is not None else None
                    if code == 0:
                        self._finish(db, row, "completed")  # a learner or actor that finished its work
                    else:
                        self._finish(db, row, "error", "container stopped unexpectedly" + (f" (exit code {code})" if code is not None else ""))
                elif now >= row.expires_at:
                    self._finish(db, row, "expired")
                else:
                    if not row.expiring_notified and row.expires_at - now <= timedelta(minutes=s.expiring_warning_minutes):
                        row.expiring_notified = True
                        self._emit(db, "session.expiring", row)
                    self._check_simulator(db, row, now)
                    # Nobody looks at a training job: it is not idle, it ends by itself
                    if row.job_id is None and self._check_idle(db, row, now):
                        continue
                    if row.workspace_volume:
                        last = self._last_measure.get(row.id)
                        if last is None or now - last >= timedelta(minutes=s.workspace_measure_minutes):
                            self._last_measure[row.id] = now
                            self._measure_workspace(db, row)
                    if s.usage_tick_minutes and now - (row.usage_reported_until or row.started_at) >= timedelta(minutes=s.usage_tick_minutes):
                        self._report_usage(db, row, now)
            db.flush()

            # Training jobs: start, scale and end their sessions
            self._reconcile_jobs(db)
            db.flush()

            # Queue: FIFO, the first one that does not fit blocks the rest. People waiting for a
            # desktop go before the sessions of training jobs, which can wait.
            queued = db.scalars(select(SessionRow).where(SessionRow.status == "queued").order_by(SessionRow.job_id.is_not(None), SessionRow.created_at))
            for row in list(queued):
                env = self.catalog.get(row.environment_id)
                if env is None:
                    self._fail(db, row, "environment no longer exists")
                    continue
                node, _ = self._place(db, row.cpus, row.memory_mb, row.vram_mb, env.runtime.image, row.user_id, bool(row.limits.get("persistent_workspace")), job=row.job_id is not None)
                if node is None:
                    break
                self._launch(db, row, env, node)

            # Containers that no active session owns (orchestrator restarted, manual docker run...)
            db.flush()
            owned = {h.container_id for h in self._holding(db)}
            alive = {h.id for h in self._holding(db)}
            self._last_probe = {k: v for k, v in self._last_probe.items() if k in alive}
            self._last_probe_ok = {k: v for k, v in self._last_probe_ok.items() if k in alive}
            self._last_measure = {k: v for k, v in self._last_measure.items() if k in alive}
            for sid in self.routes.sessions() - alive:
                log.warning("removing proxy route of %s (no active session)", sid)
                self.routes.remove(sid)
            for node in self.nodes.values():
                if not node.online:
                    continue
                try:
                    found = node.backend.managed_containers()
                except NodeUnavailable:
                    continue
                for cid in found:
                    if cid not in owned:
                        log.warning("removing orphan container %s on %s", cid[:12], node.name)
                        node.backend.stop(cid)

            db.commit()

        with self.db() as db:
            deliver_pending(db, s.webhook_url, s.webhook_secret, s.webhook_max_attempts)


class Reaper(threading.Thread):
    def __init__(self, orch: Orchestrator, interval_s: float):
        super().__init__(name="reaper", daemon=True)
        self.orch, self.interval_s = orch, interval_s
        self.stopped = threading.Event()

    def run(self) -> None:
        while not self.stopped.wait(self.interval_s):
            try:
                self.orch.tick()
            except Exception:
                log.exception("reaper tick failed")
