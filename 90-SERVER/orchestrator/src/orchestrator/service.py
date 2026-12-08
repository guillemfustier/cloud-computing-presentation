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
from .backends.base import DESKTOP_USER, Backend, LaunchSpec, SlotPorts, container_name
from .catalog import Catalog, Environment
from .config import Settings
from .db import ACTIVE_STATUSES, HOLDING_STATUSES, EventRow, SessionRow, WorkspaceRow, utcnow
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
    ):
        self.settings = settings
        self.catalog = catalog
        self.backend = backend
        self.db = db
        self.clock = clock
        self.lock = threading.RLock()
        self._last_probe: dict[str, datetime] = {}  # session id -> last look inside its container
        self._last_probe_ok: dict[str, datetime] = {}  # session id -> last look that got an answer
        self._last_measure: dict[str, datetime] = {}  # session id -> last workspace size measurement
        self._used_tokens: dict[str, float] = {}  # access token id -> expiry (single use)
        self.routes = Routes(settings.routes_dir, settings.internal_url)
        self.routes.write_base()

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

    def _admission(self, db: DbSession, cpus: float, mem: int, vram: int) -> str | None:
        """None if a session with these resources can start now, else the reason."""
        s = self.settings
        holding = self._holding(db)
        if self._free_slot(holding) is None:
            return "no free session slot"
        if sum(h.cpus for h in holding) + cpus > s.cpu_budget + 1e-9:
            return "not enough CPU"
        if sum(h.memory_mb for h in holding) + mem > s.memory_budget_mb:
            return "not enough RAM"
        if vram > 0:
            gpus = self.backend.gpus()
            if gpus:
                # Sessions still starting have not allocated their VRAM yet: count their estimate
                pending_vram = sum(h.vram_mb for h in holding if h.status == "starting")
                free = max(g.vram_free_mb for g in gpus) - s.vram_margin_mb - pending_vram
                if free < vram:
                    return "not enough GPU memory"
        return None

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

    def _launch(self, db: DbSession, row: SessionRow, env: Environment) -> None:
        slot = self._free_slot(self._holding(db))
        assert slot is not None, "admission must be checked before launching"
        row.slot = slot
        row.password = secrets.token_urlsafe(18)
        row.zenoh_password = secrets.token_urlsafe(18)
        row.status = "starting"
        row.starting_at = self.clock()
        spec = LaunchSpec(
            session_id=row.id,
            user_id=row.user_id,
            environment=env,
            ports=self.ports(slot) if env.runtime.profile == "selkies" else None,
            password=row.password,
            zenoh_user=row.id,
            zenoh_password=row.zenoh_password,
            cpus=row.cpus,
            memory_mb=row.memory_mb,
            public_host=self.settings.public_host,
        )
        try:
            if row.limits.get("persistent_workspace"):
                ws = self._workspace_row(db, row.user_id, create=True)
                self.backend.ensure_volume(ws.volume, row.user_id)
                ws.last_used_at = self.clock()
                row.workspace_volume = spec.workspace_volume = ws.volume
            row.container_id = self.backend.start(spec)
            if env.runtime.profile == "selkies":
                self.routes.add(row.id, container_name(row.id), DESKTOP_USER, row.password)
        except Exception as e:  # image missing, port busy, Docker down...
            log.exception("start of %s failed", row.id)
            self._fail(db, row, f"could not start container: {e}")
        db.flush()

    def _fail(self, db: DbSession, row: SessionRow, message: str) -> None:
        self.routes.remove(row.id)
        if row.container_id:
            self.backend.stop(row.container_id)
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
            self.backend.stop(row.container_id)
        row.status = "stopped"
        row.stop_reason = reason
        row.error = error
        row.stopped_at = self.clock()
        self._report_usage(db, row, row.stopped_at)
        self._emit(db, "session.stopped", row, usage=self.usage(row).model_dump(mode="json"))

    def _get_row(self, db: DbSession, session_id: str) -> SessionRow:
        row = db.get(SessionRow, session_id)
        if row is None:
            raise ApiError(404, "not_found", f"session {session_id} not found")
        return row

    # ------------------------------------------------------------------ output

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
        )
        if row.status == "queued":
            out.queue_position = 1 + db.scalar(
                select(func.count())
                .select_from(SessionRow)
                .where(SessionRow.status == "queued", SessionRow.created_at < row.created_at)
            )
        env = self.catalog.get(row.environment_id)
        if row.status == "running" and row.slot is not None and env and env.runtime.profile == "selkies":
            endpoint = f"tcp/{self.settings.public_host}:{self.ports(row.slot).zenoh}"
            out.desktop = schemas.DesktopInfo(url=self.settings.public_url + "/")
            out.ros = schemas.SessionRosInfo(
                distro=env.ros.distro,
                zenoh_endpoint=endpoint,
                username=row.id,
                password=row.zenoh_password or "",
                zenoh_config_override=(
                    f'mode="client";connect/endpoints=["{endpoint}"];'
                    f'transport/auth/usrpwd/user="{row.id}";transport/auth/usrpwd/password="{row.zenoh_password}"'
                ),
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
            if not self.backend.image_available(env.runtime.image):
                raise ApiError(503, "environment_unavailable", f"the image of {env.id} is not on the server")

            active = db.scalar(
                select(func.count())
                .select_from(SessionRow)
                .where(SessionRow.user_id == req.user_id, SessionRow.status.in_(ACTIVE_STATUSES))
            )
            if active >= req.limits.max_concurrent_sessions:
                raise ApiError(409, "concurrent_limit", f"user already has {active} active session(s)")

            cpus, mem, vram = self._effective(env, req.limits)
            reason = self._admission(db, cpus, mem, vram)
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
            if not reason:
                self._launch(db, row, env)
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

    def _workspace_row(self, db: DbSession, user_id: str, create: bool = False) -> WorkspaceRow | None:
        ws = db.get(WorkspaceRow, user_id)
        if ws is None and create:
            ws = WorkspaceRow(user_id=user_id, volume=self.volume_name(user_id), created_at=self.clock())
            db.add(ws)
            db.flush()
        return ws

    def _measure_workspace(self, db: DbSession, row: SessionRow) -> None:
        env = self.catalog.get(row.environment_id)
        ws = db.get(WorkspaceRow, row.user_id)
        if not env or not ws or not row.container_id:
            return
        size = self.backend.measure_workspace(row.container_id, env.runtime.workspace_path)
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
            self.backend.delete_volume(ws.volume)
            db.delete(ws)
            db.commit()
            log.info("deleted workspace of %s (%s)", user_id, ws.volume)

    # ------------------------------------------------------------------ catalogue

    def environment_out(self, env: Environment) -> dict:
        return {**env.public(), "available": self.backend.image_available(env.runtime.image)}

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
                if self.backend.image_available(e.runtime.image)
                and self._admission(db, *self._effective(e, schemas.Limits(max_duration_minutes=1, idle_timeout_minutes=1)))
                is None
            ]
        return schemas.Capacity(
            accepting=True,
            sessions_running=sum(1 for h in holding if h.status == "running"),
            sessions_queued=queued,
            slots_total=s.slots,
            slots_free=s.slots - len(holding),
            cpus_free=round(s.cpu_budget - sum(h.cpus for h in holding), 2),
            memory_free_mb=s.memory_budget_mb - sum(h.memory_mb for h in holding),
            gpus=[schemas.GpuOut(**g.__dict__) for g in self.backend.gpus()],
            environments_available=available,
        )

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
        statuses = ("queued", "starting", "running", "stopping", "stopped", "failed")
        metric("sim_sessions", "Sessions by status", [({"status": st}, counts.get(st, 0)) for st in statuses])
        metric("sim_slots_total", "Session slots", [({}, s.slots)])
        metric("sim_slots_used", "Session slots in use", [({}, len(holding))])
        metric("sim_cpus_budget", "CPUs sessions may reserve", [({}, s.cpu_budget)])
        metric("sim_cpus_reserved", "CPUs reserved by sessions", [({}, sum(h.cpus for h in holding))])
        metric("sim_memory_budget_bytes", "RAM sessions may reserve", [({}, s.memory_budget_mb * 2**20)])
        metric("sim_memory_reserved_bytes", "RAM reserved by sessions", [({}, sum(h.memory_mb for h in holding) * 2**20)])
        gpus = self.backend.gpus()
        metric("sim_gpu_memory_total_bytes", "GPU memory", [({"gpu": g.index, "name": g.name}, g.vram_total_mb * 2**20) for g in gpus])
        metric("sim_gpu_memory_free_bytes", "Free GPU memory", [({"gpu": g.index, "name": g.name}, g.vram_free_mb * 2**20) for g in gpus])
        metric("sim_gpu_utilization_ratio", "GPU utilization (0-1)", [({"gpu": g.index, "name": g.name}, g.utilization_pct / 100) for g in gpus])
        info = lambda h: {"session_id": h.id, "user_id": h.user_id, "environment_id": h.environment_id}  # noqa: E731
        metric("sim_session_info", "Running sessions (1 each)", [(info(h), 1) for h in running])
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
        probe = self.backend.probe(row.container_id, process)
        if probe is None:
            return

        self._last_probe_ok[row.id] = now
        row.desktop_connected = probe.desktop_connected
        row.ros_connections = probe.ros_connections
        if probe.desktop_connected or probe.ros_connections:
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

        "Used" means a browser with the desktop open or a ROS 2 connection from outside. Only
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
        with self.lock, self.db() as db:
            now = self.clock()

            for row in list(db.scalars(select(SessionRow).where(SessionRow.status == "starting"))):
                env = self.catalog.get(row.environment_id)
                state = self.backend.state(row.container_id) if row.container_id else "missing"
                if state != "running" or env is None:
                    self._fail(db, row, "container exited during startup")
                elif self.backend.ready(row.container_id, env):
                    row.status = "running"
                    row.started_at = row.last_activity_at = row.usage_reported_until = now
                    row.expires_at = now + timedelta(minutes=row.limits["max_duration_minutes"])
                    if env.runtime.watched_process():
                        row.sim_state, row.sim_state_since = "starting", now
                    self._emit(db, "session.running", row)
                elif (now - row.starting_at).total_seconds() > s.startup_timeout_s:
                    self._fail(db, row, f"not ready after {s.startup_timeout_s:.0f} s")

            for row in list(db.scalars(select(SessionRow).where(SessionRow.status == "running"))):
                if self.backend.state(row.container_id) != "running":
                    self._finish(db, row, "error", "container stopped unexpectedly")
                elif now >= row.expires_at:
                    self._finish(db, row, "expired")
                else:
                    if not row.expiring_notified and row.expires_at - now <= timedelta(minutes=s.expiring_warning_minutes):
                        row.expiring_notified = True
                        self._emit(db, "session.expiring", row)
                    self._check_simulator(db, row, now)
                    if self._check_idle(db, row, now):
                        continue
                    if row.workspace_volume:
                        last = self._last_measure.get(row.id)
                        if last is None or now - last >= timedelta(minutes=s.workspace_measure_minutes):
                            self._last_measure[row.id] = now
                            self._measure_workspace(db, row)
                    if s.usage_tick_minutes and now - (row.usage_reported_until or row.started_at) >= timedelta(minutes=s.usage_tick_minutes):
                        self._report_usage(db, row, now)
            db.flush()

            # Queue: strict FIFO, the first one that does not fit blocks the rest
            for row in list(db.scalars(select(SessionRow).where(SessionRow.status == "queued").order_by(SessionRow.created_at))):
                env = self.catalog.get(row.environment_id)
                if env is None:
                    self._fail(db, row, "environment no longer exists")
                    continue
                if self._admission(db, row.cpus, row.memory_mb, row.vram_mb):
                    break
                self._launch(db, row, env)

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
            for cid in self.backend.managed_containers():
                if cid not in owned:
                    log.warning("removing orphan container %s", cid[:12])
                    self.backend.stop(cid)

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
