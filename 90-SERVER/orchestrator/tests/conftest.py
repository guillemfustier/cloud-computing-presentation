from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from orchestrator.backends.mock_backend import MockBackend
from orchestrator.config import Settings
from orchestrator.main import create_app

REAL_ENVS = Path(__file__).resolve().parents[2] / "environments"
TOKEN = "test-token"


class Clock:
    def __init__(self):
        self.now = datetime(2026, 1, 1, 12, 0, 0)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


@pytest.fixture
def envs_dir(tmp_path):
    d = tmp_path / "envs"
    d.mkdir()
    for p in REAL_ENVS.glob("*.yaml"):
        (d / p.name).write_text(p.read_text())
    (d / "broken.yaml").write_text(
        yaml.safe_dump(
            {
                "id": "broken",
                "name": "Broken",
                "resources": {"cpus": 1, "memory_mb": 512, "vram_mb": 0},
                "runtime": {"image": "fail", "profile": "plain", "gpu": False},
            }
        )
    )
    return d


@pytest.fixture
def make_client(envs_dir, tmp_path):
    def _make(**overrides):
        settings = Settings(
            api_token=TOKEN,
            backend="mock",
            database_url=f"sqlite:///{tmp_path}/db.sqlite",
            environments_dir=envs_dir,
            public_host="10.0.0.5",
            reaper_enabled=False,
            cpu_budget=12,
            memory_budget_mb=12288,
            routes_dir=tmp_path / "routes",
            **overrides,
        )
        clock = Clock()
        backend = MockBackend(startup_s=0)
        app = create_app(settings, backend=backend, clock=clock)
        client = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
        client.orch = app.state.orch
        client.backend = backend
        client.clock = clock
        return client

    return _make


@pytest.fixture
def client(make_client):
    return make_client()


LIMITS = {"max_duration_minutes": 60, "idle_timeout_minutes": 15}


def new_session(client, user="u1", env="gazebo-diff-drive", **extra):
    return client.post("/v1/sessions", json={"user_id": user, "environment_id": env, "limits": LIMITS, **extra})
