"""Geoinformatics environments (images/geo-desktop): no ROS 2, JupyterLab is the watched process,
and computing on the GPU counts as use so a training run is not stopped as idle."""
import ast
import types

import pytest
import yaml

from orchestrator.catalog import Catalog
from orchestrator.db import EventRow

from conftest import REAL_ENVS, new_session
from test_nodes import add_node, cluster, local_fits_one  # noqa: F401 (cluster is a fixture)

GEO_IMAGE_DIR = REAL_ENVS.parent / "images" / "geo-desktop"
GEO_ENVS = ["geo-landuse-eurosat", "geo-yolo-detection", "geo-timeseries", "geo-workbench"]


def events(client):
    with client.orch.db() as db:
        return [e.payload for e in db.query(EventRow).order_by(EventRow.created_at)]


def start_geo(client, env="geo-landuse-eurosat", user="u1"):
    r = new_session(client, user=user, env=env)
    assert r.status_code == 201, r.text
    client.orch.tick()  # ready
    return get(client, r.json()["id"])


def get(client, sid):
    return client.get(f"/v1/sessions/{sid}").json()


def run(client, minutes):
    for _ in range(minutes * 4):  # one look every 15 s
        client.clock.advance(seconds=15)
        client.orch.tick()


# ------------------------------------------------------------------ catalogue and image


def test_geo_environments_in_catalogue(client):
    items = {e["id"]: e for e in client.get("/v1/environments").json()["items"]}
    for env_id in GEO_ENVS:
        e = items[env_id]
        assert "geo" in e["tags"], env_id
        assert e["ros"] is None and e["available"] and "runtime" not in e
    robotics = [e for i, e in items.items() if i.startswith(("gazebo-", "unitree-"))]
    assert robotics and all("geo" not in e["tags"] and e["ros"]["distro"] == "jazzy" for e in robotics)


def test_geo_environments_match_the_image():
    catalog = Catalog(REAL_ENVS)
    images = set()
    for env_id in GEO_ENVS:
        rt = catalog.get(env_id).runtime
        images.add(rt.image)
        assert rt.profile == "selkies" and rt.gpu and rt.world is None
        assert rt.watched_process() == "jupyter-lab" and rt.gpu_counts_as_activity
        space = rt.env["GEO_SPACE"]
        # The image opens spaces/<space>/<space>.ipynb, built from this jupytext file
        assert (GEO_IMAGE_DIR / "spaces" / space / f"{space}.py").is_file(), space
    assert len(images) == 1  # one image for every space
    image = images.pop()
    assert image.startswith("geo-desktop:")
    assert f"docker build -t {image} ." in (GEO_IMAGE_DIR / "Dockerfile").read_text()


def test_robotics_environments_do_not_count_gpu_work():
    catalog = Catalog(REAL_ENVS)
    for env in catalog.all():
        if env.id not in GEO_ENVS:
            assert not env.runtime.gpu_counts_as_activity, env.id  # Gazebo renders on the GPU all the time


NOTEBOOKS = sorted(GEO_IMAGE_DIR.glob("spaces/*/*.py"))


def test_every_space_has_a_notebook():
    assert sorted(p.parent.name for p in NOTEBOOKS) == sorted(
        Catalog(REAL_ENVS).get(e).runtime.env["GEO_SPACE"] for e in GEO_ENVS
    )


@pytest.mark.parametrize("path", NOTEBOOKS, ids=[p.parent.name for p in NOTEBOOKS])
def test_notebooks_are_valid_python(path):
    source = path.read_text(encoding="utf-8")
    ast.parse(source, filename=str(path))
    assert source.startswith("# ---\n# jupyter:")  # jupytext header: converted to .ipynb in the image
    assert "# %% [markdown]" in source and source.count("# %%\n") >= 3


# ------------------------------------------------------------------ sessions


def test_geo_session_has_desktop_but_no_ros(client):
    s = start_geo(client)
    assert s["status"] == "running"
    assert s["desktop"]["url"] and s["ros"] is None
    assert s["connections"] == {"desktop": True, "ros": 0}
    conf = yaml.safe_load((client.orch.settings.routes_dir / f"{s['id']}.yml").read_text())
    assert s["id"] in conf["http"]["routers"]
    assert "tcp" not in conf  # no Zenoh entry point for the slot


def test_robotics_session_still_has_ros(client):
    s = new_session(client).json()
    client.orch.tick()
    s = get(client, s["id"])
    assert s["ros"]["zenoh_endpoint"] == "tcp/10.0.0.5:41000"
    assert "tcp" in yaml.safe_load((client.orch.settings.routes_dir / f"{s['id']}.yml").read_text())


def test_jupyter_is_watched(client):
    s = start_geo(client, env="geo-timeseries")
    assert s["simulator"]["state"] == "ok"
    cid = next(iter(client.backend.containers))
    client.backend.kill_process(cid)  # JupyterLab stopped
    run(client, 1)
    s = get(client, s["id"])
    assert s["status"] == "running" and s["simulator"]["state"] == "down"
    assert events(client)[-1]["type"] == "session.simulator_down"


def test_training_on_the_gpu_keeps_a_geo_session(client):
    s = start_geo(client)  # idle_timeout_minutes = 15
    cid = next(iter(client.backend.containers))
    client.backend.set_users(cid, desktop=False)  # the user closes the tab...
    client.backend.set_gpu_busy(cid, True)  # ...while the model trains
    run(client, 30)
    assert get(client, s["id"])["status"] == "running"
    assert not [e for e in events(client) if e["type"] == "session.idle_warning"]

    client.backend.set_gpu_busy(cid, False)  # training done, nobody looking
    run(client, 10)
    assert [e["type"] for e in events(client)].count("session.idle_warning") == 1
    run(client, 5)
    s = get(client, s["id"])
    assert s["status"] == "stopped" and s["stop_reason"] == "idle"


def test_gpu_work_does_not_count_where_not_enabled(client):
    s = new_session(client).json()  # gazebo-diff-drive
    client.orch.tick()
    cid = next(iter(client.backend.containers))
    client.backend.set_users(cid, desktop=False)
    client.backend.set_gpu_busy(cid, True)
    run(client, 15)
    s = get(client, s["id"])
    assert s["status"] == "stopped" and s["stop_reason"] == "idle"


def test_training_still_ends_at_max_duration(client):
    s = start_geo(client, env="geo-yolo-detection")  # max_duration_minutes = 60
    cid = next(iter(client.backend.containers))
    client.backend.set_users(cid, desktop=False)
    client.backend.set_gpu_busy(cid, True)
    run(client, 61)
    s = get(client, s["id"])
    assert s["status"] == "stopped" and s["stop_reason"] == "expired"


def test_geo_session_on_a_remote_node(cluster):  # noqa: F811
    add_node(cluster)
    local_fits_one(cluster)  # 4 GB left here: the geo session (8 GB) only fits on the node
    s = start_geo(cluster)
    assert (s["status"], s["node"], s["ros"]) == ("running", "hermano", None)
    conf = yaml.safe_load((cluster.orch.settings.routes_dir / f"{s['id']}.yml").read_text())
    assert "tcp" not in conf

    cid = next(iter(cluster.node_backend.containers))
    cluster.node_backend.set_users(cid, desktop=False)
    cluster.node_backend.set_gpu_busy(cid, True)  # reported by the node agent's probe
    run(cluster, 30)
    assert get(cluster, s["id"])["status"] == "running"


def test_probe_reports_no_gpu_work_by_default(client):
    start_geo(client)
    cid = next(iter(client.backend.containers))
    assert client.backend.probe(cid, "jupyter-lab").gpu_busy is False


# ------------------------------------------------------------------ NVML (Docker backend)


class _NvmlError(Exception):
    def __init__(self, value):
        self.value = value


def _fake_nvml(monkeypatch, compute_pids, samples=None, error=None):
    from orchestrator.backends import docker_backend

    def utilization(handle, since_us):
        assert since_us > 0
        if error is not None:
            raise _NvmlError(error)
        return samples

    nv = types.SimpleNamespace(
        NVMLError=_NvmlError,
        NVML_ERROR_NOT_FOUND=6,
        nvmlDeviceGetCount=lambda: 1,
        nvmlDeviceGetHandleByIndex=lambda i: "gpu0",
        nvmlDeviceGetComputeRunningProcesses=lambda h: [types.SimpleNamespace(pid=p) for p in compute_pids],
        nvmlDeviceGetProcessUtilization=utilization,
    )
    containers = {10: "a" * 64, 11: "b" * 64, 20: "c" * 64}
    monkeypatch.setattr(docker_backend, "_container_of", containers.get)
    nvml = docker_backend._Nvml.__new__(docker_backend._Nvml)
    nvml.ok, nvml.nv, nvml._busy = True, nv, (float("-inf"), set())
    return nvml


def _sample(pid, sm):
    return types.SimpleNamespace(pid=pid, smUtil=sm, memUtil=0, encUtil=0, decUtil=0, timeStamp=0)


def test_nvml_busy_means_computing_not_holding_memory(monkeypatch):
    nvml = _fake_nvml(
        monkeypatch,
        compute_pids=[10, 11],
        # 10: training; 11: notebook kernel with a model loaded, idle; 20: graphics only (desktop)
        samples=[_sample(10, 55), _sample(11, 2), _sample(20, 90)],
    )
    assert nvml.busy_containers(10, 30) == {"a" * 64}


def test_nvml_busy_without_samples_or_support(monkeypatch):
    assert _fake_nvml(monkeypatch, [10], error=6).busy_containers(10, 30) == set()  # no samples: idle
    # GPU without per-process utilization: any compute process counts
    assert _fake_nvml(monkeypatch, [10, 11], error=3).busy_containers(10, 30) == {"a" * 64, "b" * 64}
    assert _fake_nvml(monkeypatch, [], error=3).busy_containers(10, 30) == set()


def test_nvml_busy_is_cached_briefly(monkeypatch):
    nvml = _fake_nvml(monkeypatch, [10], samples=[_sample(10, 80)])
    assert nvml.busy_containers(10, 30) == {"a" * 64}
    nvml.nv.nvmlDeviceGetProcessUtilization = lambda h, s: []
    assert nvml.busy_containers(10, 30) == {"a" * 64}  # same pass: not asked again
