"""Extra GPU machines: the main orchestrator talks over HTTP to a real node agent (agent.py)
that drives a fake Docker (MockBackend)."""
import json

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from orchestrator.agent import create_agent_app
from orchestrator.backends.mock_backend import MockBackend
from orchestrator.backends.remote_backend import RemoteBackend
from orchestrator.config import Settings
from orchestrator.ice import IceConfig

from conftest import LIMITS, new_session

NODE_TOKEN = "node-token-0123456789abcdef"
NODE_URL = "http://100.64.0.7:8001"


def cloudflare(request: httpx.Request):
    if request.url.path.endswith("/generate-ice-servers"):
        return httpx.Response(201, json={"iceServers": [{"urls": ["turn:turn.cloudflare.com:3478?transport=udp"], "username": "cf", "credential": "x"}]})
    return httpx.Response(204)


@pytest.fixture
def cluster(make_client):
    """Main orchestrator (local mock: 12 CPUs, 12 GB) + node "hermano" (8 CPUs, 10 GB, 8 GB GPU)."""
    node_backend = MockBackend(startup_s=0, vram_total_mb=8192, host="100.64.0.7")
    agent = create_agent_app(
        Settings(api_token=NODE_TOKEN, backend="mock", node_name="hermano", publish_host="100.64.0.7", cpu_budget=8, memory_budget_mb=10000),
        backend=node_backend,
    )
    agent_http = TestClient(agent)
    client = make_client(cf_turn_key_id="k", cf_turn_key_token="t", turn_secret="s")
    client.orch.ice = IceConfig(client.orch.settings, http=httpx.Client(transport=httpx.MockTransport(cloudflare)))
    client.orch.remote_backend = lambda name, url, token: RemoteBackend(name, url, token, http=agent_http)
    client.node_backend = node_backend
    return client


def add_node(client, token=NODE_TOKEN):
    return client.put("/v1/nodes/hermano", json={"name": "hermano", "url": NODE_URL, "token": token})


def local_fits_one(client):
    client.orch.nodes["local"].memory_budget_mb = 4096  # one 4 GB session


def test_add_and_list_nodes(cluster):
    assert add_node(cluster, token="wrong-token-0123456789").status_code == 502
    r = add_node(cluster)
    assert r.status_code == 200, r.text
    n = r.json()
    assert n["online"] and n["remote"] and n["cpus_budget"] == 8 and n["memory_budget_mb"] == 10000
    assert n["gpus"][0]["vram_total_mb"] == 8192 and n["gpus"][0]["node"] == "hermano"
    names = [x["name"] for x in cluster.get("/v1/nodes").json()["items"]]
    assert names == ["local", "hermano"]
    cap = cluster.get("/v1/capacity").json()
    assert cap["memory_free_mb"] == 12288 + 10000 and len(cap["gpus"]) == 2
    assert 'sim_node_up{node="hermano",remote="true"} 1' in TestClient(cluster.app).get("/metrics").text


def test_sessions_go_where_there_is_most_room(cluster):
    add_node(cluster)
    a = new_session(cluster, user="a").json()  # local has more RAM free (12288 vs 10000)
    b = new_session(cluster, user="b").json()  # now local 8192 left, hermano 10000
    assert len(cluster.backend.containers) == 1 and len(cluster.node_backend.containers) == 1

    rtc = json.loads(next(iter(cluster.node_backend.containers.values()))["rtc_config"])
    assert [s["urls"][0] for s in rtc["iceServers"]] == ["turn:turn.cloudflare.com:3478?transport=udp"]  # no coturn

    routes = cluster.orch.settings.routes_dir
    conf = yaml.safe_load((routes / f"{b['id']}.yml").read_text())
    assert conf["http"]["services"][b["id"]]["loadBalancer"]["servers"] == [{"url": "http://100.64.0.7:32768"}]
    assert conf["tcp"]["routers"][b["id"]]["entryPoints"] == ["zenoh-1"]
    assert conf["tcp"]["services"][b["id"]]["loadBalancer"]["servers"] == [{"address": "100.64.0.7:32769"}]

    cluster.orch.tick()
    a = cluster.get(f"/v1/sessions/{a['id']}").json()
    b = cluster.get(f"/v1/sessions/{b['id']}").json()
    assert (a["status"], a["node"]) == ("running", "local") and (b["status"], b["node"]) == ("running", "hermano")
    assert b["ros"]["zenoh_endpoint"] == "tcp/10.0.0.5:41001"  # same address for users: the proxy forwards

    cluster.delete(f"/v1/sessions/{b['id']}")
    assert cluster.node_backend.containers == {}


def test_remote_nodes_need_cloudflare_turn(cluster):
    add_node(cluster)
    local_fits_one(cluster)
    cluster.orch.ice = IceConfig(Settings(api_token="x"))  # no Cloudflare key
    assert new_session(cluster, user="a").status_code == 201
    r = new_session(cluster, user="b")
    assert r.status_code == 503
    assert cluster.node_backend.containers == {}


def test_node_down_keeps_its_sessions(cluster):
    add_node(cluster)
    local_fits_one(cluster)
    b = new_session(cluster, user="b").json()  # hermano has more room (10 GB vs 4 GB)
    cluster.orch.tick()
    assert cluster.get(f"/v1/sessions/{b['id']}").json()["node"] == "hermano"

    node = cluster.orch.nodes["hermano"]
    working = node.backend.http
    node.backend.http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    node.refreshed_at = 0
    cluster.orch.tick()
    assert not node.online
    assert cluster.get(f"/v1/sessions/{b['id']}").json()["status"] == "running"  # not taken for crashed
    c = new_session(cluster, user="c")
    assert c.status_code == 201  # local still has room
    cluster.orch.tick()
    assert cluster.get(f"/v1/sessions/{c.json()['id']}").json()["node"] == "local"
    assert new_session(cluster, user="d").status_code == 503  # nowhere to put it now
    assert 'sim_node_up{node="hermano",remote="true"} 0' in TestClient(cluster.app).get("/metrics").text

    node.backend.http = working
    node.refreshed_at = 0
    cluster.orch.tick()
    assert node.online and cluster.get(f"/v1/sessions/{b['id']}").json()["status"] == "running"
    assert cluster.delete("/v1/nodes/hermano").status_code == 409  # still has a session

    r = cluster.put("/v1/nodes/hermano", json={"name": "hermano", "enabled": False})  # url and token kept
    assert r.status_code == 200 and not r.json()["enabled"] and r.json()["online"]
    assert new_session(cluster, user="e").status_code == 503  # local full, hermano takes no new ones



def test_offline_node_is_asked_less_often(cluster):
    """A node that does not answer (unplugged) stays listed as offline, is asked again only every
    node_offline_refresh_s, and GET /nodes does not wait for it."""
    add_node(cluster)
    node = cluster.orch.nodes["hermano"]
    working, asked = node.backend.http, []

    def down(request):
        asked.append(request.url.path)
        return httpx.Response(503)

    node.backend.http = httpx.Client(transport=httpx.MockTransport(down))
    node.refreshed_at = 0
    cluster.orch.tick()
    assert not node.online and len(asked) == 1

    node.refreshed_at -= cluster.orch.settings.node_refresh_s + 1  # an online node would be asked now
    cluster.orch.tick()
    items = {n["name"]: n for n in cluster.get("/v1/nodes").json()["items"]}
    assert len(asked) == 1  # neither the loop nor GET /nodes asked it again
    assert items["hermano"]["online"] is False and items["hermano"]["error"]

    node.backend.http = working  # plugged in again
    node.refreshed_at -= cluster.orch.settings.node_offline_refresh_s
    cluster.orch.tick()
    assert node.online and cluster.get("/v1/nodes").json()["items"][1]["online"]


def test_workspace_stays_on_its_node(cluster):
    add_node(cluster)
    local_fits_one(cluster)
    ws = {**LIMITS, "persistent_workspace": True}
    blocker = new_session(cluster, user="x").json()
    s = new_session(cluster, user="w", limits=ws).json()  # local is full: goes to hermano
    cluster.orch.tick()
    assert cluster.get(f"/v1/sessions/{s['id']}").json()["node"] == "hermano"
    assert cluster.node_backend.volumes
    cluster.delete(f"/v1/sessions/{s['id']}")
    cluster.delete(f"/v1/sessions/{blocker['id']}")
    cluster.orch.nodes["local"].memory_budget_mb = 20000
    # Local is free now and has more room, but the files are on hermano
    s2 = new_session(cluster, user="w", limits=ws).json()
    cluster.orch.tick()
    assert cluster.get(f"/v1/sessions/{s2['id']}").json()["node"] == "hermano"
