"""GPU machines sessions can run on: this one ("local") and the extra ones added with
POST /v1/nodes, each reached through its node agent (agent.py)."""
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime

from .backends.base import LOCAL_NODE, Backend

log = logging.getLogger(__name__)


@dataclass
class Node:
    name: str
    backend: Backend
    remote: bool
    cpu_budget: float
    memory_budget_mb: int
    url: str = ""
    enabled: bool = True  # False: keeps its sessions, gets no new ones
    online: bool = True  # answered the last time it was asked (the local node always does)
    error: str | None = None
    last_seen: datetime | None = None
    version: str | None = None
    refreshed_at: float = field(default=0.0)  # monotonic

    @property
    def local(self) -> bool:
        return self.name == LOCAL_NODE

    def refresh(self, images: list[str], now: datetime, every_s: float, force: bool = False,
                offline_every_s: float | None = None) -> None:
        """Ask a remote node for its state, at most every `every_s` seconds, or every
        `offline_every_s` while it does not answer (each try waits for the agent's timeout)."""
        wait = offline_every_s if offline_every_s is not None and not self.online else every_s
        if not self.remote or (not force and time.monotonic() - self.refreshed_at < wait):
            return
        self.refreshed_at = time.monotonic()
        try:
            info = self.backend.refresh(images)  # type: ignore[attr-defined]
        except Exception as e:
            if self.online:
                log.warning("GPU node %s is not answering: %s", self.name, e)
            self.online, self.error = False, str(e)[:300]
            return
        if not self.online:
            log.info("GPU node %s is back", self.name)
        self.online, self.error, self.last_seen = True, None, now
        self.cpu_budget, self.memory_budget_mb, self.version = info.cpu_budget, info.memory_budget_mb, info.version
