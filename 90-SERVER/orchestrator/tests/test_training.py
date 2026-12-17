"""Training jobs: one learner and N actor sessions of a kind: training environment."""
import pytest
from fastapi.testclient import TestClient

from orchestrator.backends.mock_backend import MockBackend
from orchestrator.config import Settings
from orchestrator.main import create_app
from orchestrator.training_store import MemoryTrainingStore

from conftest import TOKEN, Clock, new_session

ENV = "g1-reach-training"


@pytest.fixture
def tc(envs_dir, tmp_path):
    """Client with a training store in memory. CPU budget 12: learner 4 + up to 8 actors of 1."""
    settings = Settings(
        api_token=TOKEN,
        backend="mock",
        database_url=f"sqlite:///{tmp_path}/db.sqlite",
        environments_dir=envs_dir,
        public_host="10.0.0.5",
        reaper_enabled=False,
        cpu_budget=12,
        memory_budget_mb=24576,
        routes_dir=tmp_path / "routes",
        training_store_url="http://sim-store:9000",
        training_access_key="key",
        training_secret_key="secret",
        training_max_actor_failures=2,
    )
    store = MemoryTrainingStore()
    clock = Clock()
    backend = MockBackend(startup_s=0)
    app = create_app(settings, backend=backend, clock=clock, training_store=store)
    c = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
    c.orch, c.backend, c.clock, c.store = app.state.orch, backend, clock, store
    return c


def new_job(c, user="u1", **body):
    return c.post("/v1/jobs", json={"user_id": user, "environment_id": ENV, **body})


def job_sessions(c, job_id, role=None, status=None):
    items = c.get("/v1/sessions", params={"limit": 200}).json()["items"]
    return [s for s in items if s["metadata"].get("job_id") == job_id and (role is None or s["metadata"]["role"] == role) and (status is None or s["status"] == status)]


def container(c, session_id):
    return next(v for v in c.backend.containers.values() if v["session_id"] == session_id)


def cid(c, session_id):
    return next(k for k, v in c.backend.containers.items() if v["session_id"] == session_id)


def metrics(c, job_id, steps, success=0.5):
    c.store.put_json(f"{job_id}/metrics.json", [
        {"version": i + 1, "env_steps": s, "wall_s": i * 2.0, "steps_per_s": 8000.0, "actors": 4,
         "mean_return": -50.0 + i, "success_rate": success, "wait_s": 1.0, "train_s": 0.5}
        for i, s in enumerate(steps)
    ])


def test_job_starts_a_learner_and_its_actors(tc):
    r = new_job(tc, actors=3, total_steps=100_000)
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["status"] == "queued" and job["actors"] == 3 and job["algorithm"] == "PPO"
    tc.orch.tick()
    job = tc.get(f"/v1/jobs/{job['id']}").json()
    assert job["status"] == "running"
    assert job["sessions"] == {"learner": "running", "actors_running": 3, "actors_starting": 0}

    learner = job_sessions(tc, job["id"], "learner")[0]
    actor = job_sessions(tc, job["id"], "actor")[0]
    assert container(tc, learner["id"])["command"] == ["python", "-m", "trainer.learner"]
    assert container(tc, actor["id"])["command"] == ["python", "-m", "trainer.actor"]
    env = container(tc, actor["id"])["env"]
    assert env["STORE"] == f"s3://training/{job['id']}" and env["ACTOR_ID"] == actor["id"]
    assert env["S3_ENDPOINT_URL"] == "http://sim-store:9000" and env["TOTAL_STEPS"] == "100000"
    # No desktop, no Zenoh port: the slots stay free for desktops
    assert tc.get("/v1/capacity").json()["slots_free"] == 8
    assert learner["desktop"] is None


def test_requests_that_do_not_fit_the_environment(tc):
    assert tc.post("/v1/sessions", json={"user_id": "u1", "environment_id": ENV, "limits": {"max_duration_minutes": 60, "idle_timeout_minutes": 15}}).status_code == 400
    assert tc.post("/v1/jobs", json={"user_id": "u1", "environment_id": "gazebo-diff-drive"}).status_code == 400
    assert new_job(tc, actors=9).status_code == 400
    assert new_job(tc, total_steps=10**9).status_code == 400
    assert new_job(tc).status_code == 201
    assert new_job(tc).status_code == 409  # one training per user at a time
    assert new_job(tc, user="u2").status_code == 201


def test_no_store_no_jobs(client):
    r = client.post("/v1/jobs", json={"user_id": "u1", "environment_id": ENV})
    assert r.status_code == 503 and r.json()["code"] == "training_unavailable"


def test_a_job_does_not_take_the_users_desktop_and_is_never_idle(tc):
    job = new_job(tc, actors=2).json()
    tc.orch.tick()
    assert new_session(tc, env="gazebo-shapes").status_code == 201  # max_concurrent_sessions 1
    for cid_, c in tc.backend.containers.items():
        c["desktop"] = False  # nobody looks at anything
    tc.clock.advance(minutes=30)
    tc.orch.tick()
    assert tc.get(f"/v1/jobs/{job['id']}").json()["sessions"]["actors_running"] == 2
    assert len(job_sessions(tc, job["id"], status="running")) == 3


def test_scale_up_and_down_while_training(tc):
    job = new_job(tc, actors=2).json()
    tc.orch.tick()
    assert tc.patch(f"/v1/jobs/{job['id']}", json={"actors": 6}).json()["actors"] == 6
    tc.orch.tick()
    assert tc.get(f"/v1/jobs/{job['id']}").json()["sessions"]["actors_running"] == 6
    tc.patch(f"/v1/jobs/{job['id']}", json={"actors": 1})
    tc.orch.tick()
    assert tc.get(f"/v1/jobs/{job['id']}").json()["sessions"]["actors_running"] == 1
    assert tc.patch(f"/v1/jobs/{job['id']}", json={"actors": 9}).status_code == 400


def test_progress_evaluation_and_result(tc):
    job = new_job(tc, actors=2, total_steps=50_000).json()
    jid = job["id"]
    tc.orch.tick()
    metrics(tc, jid, [16384 * k for k in range(1, 3)])
    detail = tc.get(f"/v1/jobs/{jid}").json()
    assert detail["status"] == "running"
    assert detail["progress"]["env_steps"] == 32768 and len(detail["history"]) == 2

    # Last iteration done: the learner evaluates, the actors leave and are not replaced
    metrics(tc, jid, [16384 * k for k in range(1, 5)], success=0.65)
    for a in job_sessions(tc, jid, "actor", "running"):
        tc.backend.exit(cid(tc, a["id"]), 0)
    tc.orch.tick()
    detail = tc.get(f"/v1/jobs/{jid}").json()
    assert detail["status"] == "evaluating"
    assert detail["sessions"]["actors_running"] == 0 and detail["sessions"]["actors_starting"] == 0
    assert all(a["stop_reason"] == "completed" for a in job_sessions(tc, jid, "actor"))

    tc.store.put_json(f"{jid}/result.json", {"version": 4, "episodes": 100, "success_rate": 0.9, "median_final_distance_m": 0.03, "video": True})
    tc.store.objects[f"{jid}/video.mp4"] = b"mp4"
    tc.store.put_json(f"{jid}/policy/latest.json", {"version": 4, "key": "policy/000004.npz"})
    tc.store.objects[f"{jid}/policy/000004.npz"] = b"npz"
    tc.backend.exit(cid(tc, job_sessions(tc, jid, "learner")[0]["id"]), 0)
    tc.orch.tick()
    detail = tc.get(f"/v1/jobs/{jid}").json()
    assert detail["status"] == "completed" and detail["finished_at"]
    assert detail["result"]["success_rate"] == 0.9 and detail["result"]["video"] is True
    assert tc.get(f"/v1/jobs/{jid}/video").content == b"mp4"
    r = tc.get(f"/v1/jobs/{jid}/model")
    assert r.content == b"npz" and r.headers["x-policy-version"] == "4"
    assert new_job(tc).status_code == 201  # the user may train again


def test_crashed_actors_are_replaced_until_too_many_fail(tc):
    job = new_job(tc, actors=2).json()
    jid = job["id"]
    tc.orch.tick()
    for _ in range(3):  # training_max_actor_failures=2
        a = job_sessions(tc, jid, "actor", "running")[0]
        tc.backend.kill(cid(tc, a["id"]))
        tc.orch.tick()
        if tc.get(f"/v1/jobs/{jid}").json()["status"] == "failed":
            break
        tc.orch.tick()
        assert tc.get(f"/v1/jobs/{jid}").json()["sessions"]["actors_running"] == 2
    detail = tc.get(f"/v1/jobs/{jid}").json()
    assert detail["status"] == "failed" and "actor sessions failed" in detail["error"]
    assert not job_sessions(tc, jid, status="running")


def test_learner_crash_fails_the_job(tc):
    jid = new_job(tc, actors=2).json()["id"]
    tc.orch.tick()
    tc.backend.exit(cid(tc, job_sessions(tc, jid, "learner")[0]["id"]), 1)
    tc.orch.tick()
    detail = tc.get(f"/v1/jobs/{jid}").json()
    assert detail["status"] == "failed" and "exit code 1" in detail["error"]
    assert not job_sessions(tc, jid, status="running")


def test_pause_frees_everything_and_resume_continues(tc):
    jid = new_job(tc, actors=3).json()["id"]
    tc.orch.tick()
    paused = tc.post(f"/v1/jobs/{jid}/pause").json()
    assert paused["status"] == "paused"
    assert all(s["stop_reason"] == "paused" for s in job_sessions(tc, jid))
    assert tc.get("/v1/capacity").json()["cpus_free"] == 12
    assert tc.post(f"/v1/jobs/{jid}/pause").status_code == 409

    resumed = tc.post(f"/v1/jobs/{jid}/resume").json()
    assert resumed["status"] == "queued"
    tc.orch.tick()
    detail = tc.get(f"/v1/jobs/{jid}").json()
    assert detail["status"] == "running" and detail["sessions"]["actors_running"] == 3
    assert len(job_sessions(tc, jid, "learner")) == 2  # a new learner, same store prefix
    assert tc.post(f"/v1/jobs/{jid}/resume").status_code == 409


def test_stop_ends_the_job(tc):
    jid = new_job(tc, actors=2).json()["id"]
    tc.orch.tick()
    assert tc.delete(f"/v1/jobs/{jid}").json()["status"] == "stopped"
    assert not job_sessions(tc, jid, status="running")
    assert [j["id"] for j in tc.get("/v1/jobs", params={"user_id": "u1"}).json()["items"]] == [jid]


def test_people_waiting_for_a_desktop_go_before_actors(tc):
    tc.orch.settings.training_max_actor_failures = 10  # three crashes below are not a failed job
    jid = new_job(tc, actors=8).json()["id"]  # learner 4 + 8 actors: the whole budget of 12 CPUs
    tc.orch.tick()
    assert tc.get("/v1/capacity").json()["cpus_free"] == 0
    r = new_session(tc, env="gazebo-shapes", queue_if_full=True)  # 3 CPUs
    assert r.status_code == 202
    for a in job_sessions(tc, jid, "actor", "running")[:3]:
        tc.backend.kill(cid(tc, a["id"]))
    tc.orch.tick()  # 3 CPUs free: the desktop takes them, the 3 new actors wait
    assert tc.get(f"/v1/sessions/{r.json()['id']}").json()["status"] in ("starting", "running")
    assert tc.get(f"/v1/jobs/{jid}").json()["sessions"] == {"learner": "running", "actors_running": 5, "actors_starting": 3}


def test_training_environment_is_listed_with_its_limits(tc):
    env = tc.get(f"/v1/environments/{ENV}").json()
    assert env["kind"] == "training"
    assert env["training"]["max_actors"] == 8 and "learner_command" not in env["training"]
    assert ENV not in tc.get("/v1/capacity").json()["environments_available"]
