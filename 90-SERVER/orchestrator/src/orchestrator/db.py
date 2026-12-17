"""Persistent state: sessions and the outbox of events for the web platform. Times are naive UTC."""
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text, create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


ACTIVE_STATUSES = ("pending", "queued", "starting", "running", "stopping")
# Statuses that hold a slot and resources
HOLDING_STATUSES = ("starting", "running", "stopping")


class SessionRow(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    environment_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), index=True)
    stop_reason: Mapped[str | None] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(Text)

    limits: Mapped[dict] = mapped_column(JSON)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    queue_if_full: Mapped[bool] = mapped_column(Boolean, default=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True)

    # Effective resources reserved for the session (environment value capped by limits)
    cpus: Mapped[float] = mapped_column()
    memory_mb: Mapped[int] = mapped_column(Integer)
    vram_mb: Mapped[int] = mapped_column(Integer)

    slot: Mapped[int | None] = mapped_column(Integer)
    node: Mapped[str] = mapped_column(String(32), default="local")  # GPU machine it runs on
    container_id: Mapped[str | None] = mapped_column(String(80))
    password: Mapped[str | None] = mapped_column(String(64))  # desktop login, only the proxy uses it
    zenoh_password: Mapped[str | None] = mapped_column(String(64))
    turn_username: Mapped[str | None] = mapped_column(String(128))  # Cloudflare TURN, revoked at stop
    expiring_notified: Mapped[bool] = mapped_column(Boolean, default=False)

    # Watched process inside the session (Gazebo): starting | ok | down. None when nothing is watched.
    sim_state: Mapped[str | None] = mapped_column(String(16))
    sim_state_since: Mapped[datetime | None] = mapped_column(DateTime)
    oom_kills: Mapped[int] = mapped_column(Integer, default=0)

    # Who is using the session, from the last look inside it
    desktop_connected: Mapped[bool] = mapped_column(Boolean, default=False)
    ros_connections: Mapped[int] = mapped_column(Integer, default=0)
    idle_warned: Mapped[bool] = mapped_column(Boolean, default=False)
    # Docker volume of the user's persistent workspace mounted in this session, if any
    workspace_volume: Mapped[str | None] = mapped_column(String(64))
    # End of the period already reported in usage.tick events
    usage_reported_until: Mapped[datetime | None] = mapped_column(DateTime)
    # Sessions of a training job: which job, and "learner" or "actor". None for user sessions.
    job_id: Mapped[str | None] = mapped_column(String(32), index=True)
    role: Mapped[str | None] = mapped_column(String(16))

    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    starting_at: Mapped[datetime | None] = mapped_column(DateTime)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime)


JOB_ACTIVE_STATUSES = ("queued", "running", "evaluating")


class JobRow(Base):
    """A training job: a learner and N actors (sessions with job_id) sharing a prefix of the store.

    queued -> running -> evaluating -> completed, or paused (sessions stopped, checkpoint kept,
    can be resumed), stopped (by the user) or failed."""

    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    environment_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), index=True)
    actors: Mapped[int] = mapped_column(Integer)  # wanted; the loop keeps that many actor sessions
    total_steps: Mapped[int] = mapped_column(Integer)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    actor_failures: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class WorkspaceRow(Base):
    """A user's persistent workspace: one Docker volume, kept until the platform deletes it."""

    __tablename__ = "workspaces"

    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    volume: Mapped[str] = mapped_column(String(64), unique=True)
    node: Mapped[str] = mapped_column(String(32), default="local")  # the volume lives on this machine
    size_mb: Mapped[int | None] = mapped_column(Integer)  # last measured (inside a session)
    measured_at: Mapped[datetime | None] = mapped_column(DateTime)
    over_quota: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime)


class NodeRow(Base):
    """An extra GPU machine, reached through its node agent. The main server ("local") is implicit."""

    __tablename__ = "nodes"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    url: Mapped[str] = mapped_column(String(256))  # agent, e.g. http://100.64.0.7:8001
    token: Mapped[str] = mapped_column(String(128))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)  # False: no new sessions there
    created_at: Mapped[datetime] = mapped_column(DateTime)


class EventRow(Base):
    """Outbox: events are stored first and delivered by the background loop (at least once)."""

    __tablename__ = "events"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    delivered: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime)
    last_error: Mapped[str | None] = mapped_column(Text)


def make_sessionmaker(database_url: str) -> sessionmaker:
    if database_url.startswith("sqlite:///") and not database_url.startswith("sqlite:///:memory:"):
        Path(database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    kwargs = {}
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if ":memory:" in database_url:
            from sqlalchemy.pool import StaticPool

            kwargs["poolclass"] = StaticPool
    engine = create_engine(database_url, **kwargs)
    if database_url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _pragmas(conn, _):
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")

    Base.metadata.create_all(engine)
    _add_missing_columns(engine)
    return sessionmaker(engine, expire_on_commit=False)


def _add_missing_columns(engine) -> None:
    """Minimal migration: columns added to the models after the database was created."""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in existing:
                    ddl = col.type.compile(dialect=engine.dialect)
                    default = col.default.arg if col.default is not None and col.default.is_scalar else None
                    clause = f" DEFAULT {int(default) if isinstance(default, bool) else default!r}" if default is not None else ""
                    conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN "{col.name}" {ddl}{clause}'))
