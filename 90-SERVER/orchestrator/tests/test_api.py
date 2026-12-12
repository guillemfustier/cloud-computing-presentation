import json

from fastapi.testclient import TestClient

from orchestrator.db import EventRow
from orchestrator.webhooks import sign

from conftest import LIMITS, new_session


def events(client):
    with client.orch.db() as db:
        return [e.payload for e in db.query(EventRow).order_by(EventRow.created_at)]


def test_health_needs_no_token(client):
    r = TestClient(client.app).get("/v1/health")
    assert r.status_code == 200 and r.json()["backend"] == "mock"


def test_token_required(client):
    r = TestClient(client.app).get("/v1/environments")
    assert r.status_code == 401 and r.json()["code"] == "unauthorized"
    r = TestClient(client.app, headers={"Authorization": "Bearer wrong"}).get("/v1/environments")
    assert r.status_code == 401


def test_catalogue_hides_runtime(client):
    items = client.get("/v1/environments").json()["items"]
    ids = {e["id"] for e in items}
    assert {"gazebo-diff-drive", "unitree-go2-park"} <= ids
    assert all("runtime" not in e for e in items)
    assert client.get("/v1/environments/nope").status_code == 404


def test_full_lifecycle(client):
    r = new_session(client, metadata={"plan": "free"})
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["status"] == "starting" and s["desktop"] is None

    client.orch.tick()
    s = client.get(f"/v1/sessions/{s['id']}").json()
    assert s["status"] == "running"
    assert s["desktop"] == {"url": "https://10.0.0.5/"}  # no password: opened with an access token
    ros = s["ros"]
    assert ros["zenoh_endpoint"] == "tcp/10.0.0.5:41000"
    assert ros["username"] == s["id"] and len(ros["password"]) > 16
    assert ros["zenoh_config_override"] == (
        f'mode="client";connect/endpoints=["tcp/10.0.0.5:41000"];'
        f'transport/auth/usrpwd/user="{s["id"]}";transport/auth/usrpwd/password="{ros["password"]}"'
    )
    assert s["expires_at"].startswith("2026-01-01T13:00:00")

    client.clock.advance(minutes=10)
    u = client.get(f"/v1/sessions/{s['id']}/usage").json()
    assert u["wall_minutes"] == 10 and u["gpu_minutes"] == 10

    r = client.delete(f"/v1/sessions/{s['id']}")
    assert r.status_code == 202 and r.json()["status"] == "stopped" and r.json()["stop_reason"] == "user"
    assert client.backend.containers == {}

    types = [e["type"] for e in events(client)]
    assert types == ["session.running", "usage.tick", "session.stopped"]  # last tick, then the stop
    stopped = events(client)[-1]
    assert stopped["usage"]["wall_minutes"] == 10 and stopped["metadata"] == {"plan": "free"}


def test_second_session_gets_next_slot(client):
    a = new_session(client, user="a").json()
    b = new_session(client, user="b").json()
    client.orch.tick()
    a = client.get(f"/v1/sessions/{a['id']}").json()
    b = client.get(f"/v1/sessions/{b['id']}").json()
    assert {a["ros"]["zenoh_endpoint"], b["ros"]["zenoh_endpoint"]} == {"tcp/10.0.0.5:41000", "tcp/10.0.0.5:41001"}
    assert a["ros"]["password"] != b["ros"]["password"]


def test_concurrent_limit(client):
    assert new_session(client).status_code == 201
    r = new_session(client)
    assert r.status_code == 409 and r.json()["code"] == "concurrent_limit"


def test_unknown_environment_and_bad_body(client):
    assert new_session(client, env="nope").status_code == 404
    r = client.post("/v1/sessions", json={"user_id": "u", "environment_id": "gazebo-shapes", "limits": {}})
    assert r.status_code == 400 and r.json()["code"] == "invalid_request"


def test_idempotency_key(client):
    h = {"Idempotency-Key": "abc"}
    body = {"user_id": "u1", "environment_id": "gazebo-shapes", "limits": LIMITS}
    a = client.post("/v1/sessions", json=body, headers=h).json()
    b = client.post("/v1/sessions", json=body, headers=h).json()
    assert a["id"] == b["id"]


def test_expiry_warning_and_extend(client):
    s = new_session(client).json()
    client.orch.tick()
    client.clock.advance(minutes=56)
    client.orch.tick()
    assert "session.expiring" in [e["type"] for e in events(client)]

    s = client.post(f"/v1/sessions/{s['id']}/extend", json={"minutes": 30}).json()
    assert s["expires_at"].startswith("2026-01-01T13:30:00")

    client.clock.advance(minutes=35)
    client.orch.tick()
    s = client.get(f"/v1/sessions/{s['id']}").json()
    assert s["status"] == "stopped" and s["stop_reason"] == "expired"
    assert client.post(f"/v1/sessions/{s['id']}/extend", json={"minutes": 5}).status_code == 409


def test_no_capacity_rejects_or_queues(make_client):
    client = make_client(slots=1)
    first = new_session(client, user="a").json()
    r = new_session(client, user="b")
    assert r.status_code == 503 and r.json()["code"] == "no_capacity"

    r = new_session(client, user="b", queue_if_full=True)
    assert r.status_code == 202
    queued = r.json()
    assert queued["status"] == "queued" and queued["queue_position"] == 1

    client.delete(f"/v1/sessions/{first['id']}")
    client.orch.tick()  # queued one starts
    client.orch.tick()  # and becomes ready
    assert client.get(f"/v1/sessions/{queued['id']}").json()["status"] == "running"


def test_vram_admission(make_client):
    client = make_client(vram_margin_mb=11500)  # 12288 - 11500 = 788 MiB usable
    assert new_session(client, user="a", env="unitree-go2-park").status_code == 503  # needs 800
    assert new_session(client, user="a", env="gazebo-shapes").status_code == 201  # needs 500
    # the shapes session is still starting: its estimate is reserved, so 600 more does not fit
    assert new_session(client, user="b", env="gazebo-diff-drive").status_code == 503


def test_crash_and_startup_failure(client):
    s = new_session(client).json()
    client.orch.tick()
    cid = next(iter(client.backend.containers))
    client.backend.kill(cid)
    client.orch.tick()
    s = client.get(f"/v1/sessions/{s['id']}").json()
    assert s["status"] == "stopped" and s["stop_reason"] == "error"

    b = new_session(client, user="x", env="broken").json()
    client.orch.tick()
    b = client.get(f"/v1/sessions/{b['id']}").json()
    assert b["status"] == "failed" and b["stop_reason"] == "error"
    assert events(client)[-1]["type"] == "session.failed"


def test_startup_timeout(client):
    client.backend.startup_s = 10_000
    s = new_session(client).json()
    client.clock.advance(seconds=181)
    client.orch.tick()
    assert client.get(f"/v1/sessions/{s['id']}").json()["status"] == "failed"
    assert client.backend.containers == {}


def test_orphan_containers_removed(client):
    client.backend.containers["ghost"] = {"session_id": "ses_ghost", "t0": 0, "vram": 0, "state": "running"}
    client.orch.tick()
    assert "ghost" not in client.backend.containers


def test_list_filters_and_pagination(client):
    for u in ("a", "b", "c"):
        new_session(client, user=u)
        client.clock.advance(seconds=1)
    r = client.get("/v1/sessions", params={"limit": 2}).json()
    assert [s["user_id"] for s in r["items"]] == ["c", "b"] and r["next_cursor"] == "2"
    r = client.get("/v1/sessions", params={"limit": 2, "cursor": r["next_cursor"]}).json()
    assert [s["user_id"] for s in r["items"]] == ["a"] and r["next_cursor"] is None
    assert len(client.get("/v1/sessions", params={"user_id": "b"}).json()["items"]) == 1
    assert client.get("/v1/sessions", params={"status": "running"}).json()["items"] == []


def test_user_usage_window(client):
    s = new_session(client).json()
    client.orch.tick()  # running at 12:00
    client.clock.advance(minutes=30)
    client.delete(f"/v1/sessions/{s['id']}")
    r = client.get(
        "/v1/usage",
        params={"user_id": "u1", "from": "2026-01-01T12:10:00Z", "to": "2026-01-01T13:00:00Z"},
    ).json()
    assert r["total"]["wall_minutes"] == 20 and len(r["sessions"]) == 1 and "from" in r


def test_capacity(client):
    c = client.get("/v1/capacity").json()
    assert c["slots_free"] == 8 and c["gpus"][0]["vram_total_mb"] == 12288
    assert "gazebo-diff-drive" in c["environments_available"]
    new_session(client)
    c = client.get("/v1/capacity").json()
    assert c["slots_free"] == 7 and c["cpus_free"] == 9


def proxy(client):
    """The browser side: what reaches /_sim/ through the reverse proxy (no service token)."""
    return TestClient(client.app, base_url="https://10.0.0.5", follow_redirects=False)


def test_access_token_opens_desktop(client):
    s = new_session(client).json()
    assert client.post(f"/v1/sessions/{s['id']}/access-token").json()["code"] == "not_running"
    client.orch.tick()

    t = client.post(f"/v1/sessions/{s['id']}/access-token").json()
    assert t["url"] == f"https://10.0.0.5/_sim/enter?token={t['token']}"
    assert t["expires_at"].startswith("2026-01-01T12:02:00")

    browser = proxy(client)
    assert browser.get("/_sim/auth").status_code == 401  # no cookie yet
    r = browser.get("/_sim/enter", params={"token": t["token"]})
    assert r.status_code == 303 and r.headers["location"] == "/"
    set_cookie = r.headers["set-cookie"]
    assert set_cookie.startswith(f"sim_session={s['id']}.")
    assert "HttpOnly" in set_cookie and "Secure" in set_cookie
    assert browser.get("/_sim/auth").status_code == 200

    # the link works once
    assert proxy(client).get("/_sim/enter", params={"token": t["token"]}).status_code == 401

    # stopping the session closes the desktop for that cookie too
    client.delete(f"/v1/sessions/{s['id']}")
    assert browser.get("/_sim/auth").status_code == 401


def test_access_token_expires_and_cookie_is_checked(client):
    s = new_session(client).json()
    client.orch.tick()
    t = client.post(f"/v1/sessions/{s['id']}/access-token").json()
    client.clock.advance(seconds=121)
    assert proxy(client).get("/_sim/enter", params={"token": t["token"]}).status_code == 401

    b = new_session(client, user="b").json()
    client.orch.tick()
    browser = proxy(client)
    tb = client.post(f"/v1/sessions/{b['id']}/access-token").json()
    browser.get("/_sim/enter", params={"token": tb["token"]})
    genuine = browser.cookies["sim_session"]
    # someone else's session id with b's signature: rejected
    forged = genuine.replace(b["id"], s["id"])
    assert proxy(client).get("/_sim/auth", headers={"Cookie": f"sim_session={forged}"}).status_code == 401
    assert proxy(client).get("/_sim/auth", headers={"Cookie": f"sim_session={genuine}"}).status_code == 200
    assert proxy(client).get("/_sim/enter", params={"token": "garbage"}).status_code == 401


def test_no_session_page(client):
    r = proxy(client).get("/_sim/no-session")
    assert r.status_code == 404 and "platform" in r.text


def test_proxy_routes_follow_sessions(client, tmp_path):
    import yaml

    routes = tmp_path / "routes"
    base = yaml.safe_load((routes / "_base.yml").read_text())
    assert base["http"]["middlewares"]["sim-auth"]["forwardAuth"]["address"] == "http://sim-orchestrator:8000/_sim/auth"

    s = new_session(client).json()
    sid = s["id"]
    conf = yaml.safe_load((routes / f"{sid}.yml").read_text())["http"]
    router = conf["routers"][sid]
    assert router["rule"] == f"HeaderRegexp(`Cookie`, `(^|;\\s*)sim_session={sid}\\.`)"
    assert router["middlewares"] == ["sim-auth@file", f"{sid}-login"]
    assert conf["services"][sid]["loadBalancer"]["servers"] == [{"url": f"http://sim-{sid}:8080"}]
    assert conf["middlewares"][f"{sid}-login"]["headers"]["customRequestHeaders"]["Authorization"].startswith("Basic ")
    tcp = yaml.safe_load((routes / f"{sid}.yml").read_text())["tcp"]  # Zenoh of slot 0, through the proxy
    assert tcp["routers"][sid] == {"entryPoints": ["zenoh-0"], "rule": "HostSNI(`*`)", "service": sid}
    assert tcp["services"][sid]["loadBalancer"]["servers"] == [{"address": f"sim-{sid}:7447"}]

    client.delete(f"/v1/sessions/{sid}")
    assert not (routes / f"{sid}.yml").exists()

    (routes / "ses_0000dead.yml").write_text("http: {}")  # left over, e.g. after a crash
    client.orch.tick()
    assert not (routes / "ses_0000dead.yml").exists()


def test_tokens_unit():
    from orchestrator.tokens import make_cookie, make_jwt, read_cookie, read_jwt

    k = b"key"
    t = make_jwt(k, {"sid": "ses_1", "exp": 100})
    assert read_jwt(k, t, now=99)["sid"] == "ses_1"
    assert read_jwt(k, t, now=100) is None
    assert read_jwt(b"other", t, now=0) is None
    c = make_cookie(k, "ses_1", 100)
    assert read_cookie(k, c, now=50) == "ses_1"
    assert read_cookie(k, c, now=101) is None
    assert read_cookie(k, c + "x", now=50) is None


def test_webhook_delivery_and_signature(make_client, monkeypatch):
    client = make_client(webhook_url="http://platform.test/hooks", webhook_secret="s3cret")
    sent = []

    class FakeClient:
        def __init__(self, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def post(self, url, content, headers):
            sent.append((url, content, headers))
            import httpx

            return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr("orchestrator.webhooks.httpx.Client", FakeClient)
    new_session(client)
    client.orch.tick()
    assert len(sent) == 1
    url, body, headers = sent[0]
    assert json.loads(body)["type"] == "session.running"
    assert headers["X-Signature"] == sign(body, "s3cret")
    client.orch.tick()
    assert len(sent) == 1  # not sent twice


def test_simulator_watch(client):
    s = new_session(client).json()
    client.orch.tick()  # ready, and Gazebo is looked at in the same pass
    s = client.get(f"/v1/sessions/{s['id']}").json()
    assert s["simulator"] == {"state": "ok", "since": "2026-01-01T12:00:00Z", "oom_kills": 0}

    cid = next(iter(client.backend.containers))
    client.backend.kill_process(cid, oom=True)
    client.orch.tick()  # probed less than probe_interval_s ago: nothing seen yet
    assert client.get(f"/v1/sessions/{s['id']}").json()["simulator"]["state"] == "ok"

    client.clock.advance(seconds=15)
    client.orch.tick()
    s = client.get(f"/v1/sessions/{s['id']}").json()
    assert s["status"] == "running"  # the session is kept: the user can start Gazebo again
    assert s["simulator"]["state"] == "down" and s["simulator"]["oom_kills"] == 1
    down = events(client)[-1]
    assert down["type"] == "session.simulator_down"
    assert down["simulator"] == {"state": "down", "oom_kills": 1, "cause": "out_of_memory"}

    client.clock.advance(seconds=15)
    client.orch.tick()
    assert [e["type"] for e in events(client)].count("session.simulator_down") == 1  # once

    client.backend.revive_process(cid)
    client.clock.advance(seconds=15)
    client.orch.tick()
    assert client.get(f"/v1/sessions/{s['id']}").json()["simulator"]["state"] == "ok"
    assert events(client)[-1]["type"] == "session.simulator_up"


def test_simulator_never_started(client):
    s = new_session(client).json()
    client.backend.kill_process(next(iter(client.backend.containers)))  # Gazebo not up yet
    client.orch.tick()  # ready
    assert client.get(f"/v1/sessions/{s['id']}").json()["simulator"]["state"] == "starting"
    client.clock.advance(seconds=60)
    client.orch.tick()  # still within the start grace
    assert client.get(f"/v1/sessions/{s['id']}").json()["simulator"]["state"] == "starting"
    client.clock.advance(seconds=60)
    client.orch.tick()
    assert client.get(f"/v1/sessions/{s['id']}").json()["simulator"]["state"] == "down"
    assert events(client)[-1]["simulator"]["cause"] == "never_started"


def test_no_simulator_to_watch(client):
    s = new_session(client, env="broken").json()
    assert client.get(f"/v1/sessions/{s['id']}").json()["simulator"] is None


def test_new_columns_added_to_old_database(tmp_path):
    import sqlite3

    from orchestrator.db import make_sessionmaker

    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE sessions (id VARCHAR(32) PRIMARY KEY)")
    con.commit()
    con.close()
    make_sessionmaker(f"sqlite:///{path}")
    cols = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(sessions)")}
    assert {"sim_state", "sim_state_since", "oom_kills", "user_id"} <= cols


def test_idle_session_is_warned_then_stopped(client):
    s = new_session(client).json()  # idle_timeout_minutes = 15
    client.orch.tick()
    cid = next(iter(client.backend.containers))
    assert client.get(f"/v1/sessions/{s['id']}").json()["connections"] == {"desktop": True, "ros": 0}

    client.backend.set_users(cid, desktop=False)  # the user closes the tab
    for _ in range(10 * 4):  # 10 minutes, one look every 15 s
        client.clock.advance(seconds=15)
        client.orch.tick()
    warn = [e for e in events(client) if e["type"] == "session.idle_warning"]
    assert len(warn) == 1 and warn[0]["stops_at"].startswith("2026-01-01T12:15:00")

    client.backend.set_users(cid, desktop=False, ros=2)  # ROS 2 nodes connect: in use again
    client.clock.advance(seconds=15)
    client.orch.tick()
    s = client.get(f"/v1/sessions/{s['id']}").json()
    assert s["status"] == "running" and s["connections"] == {"desktop": False, "ros": 2}

    client.backend.set_users(cid, desktop=False, ros=0)
    for _ in range(15 * 4):
        client.clock.advance(seconds=15)
        client.orch.tick()
    s = client.get(f"/v1/sessions/{s['id']}").json()
    assert s["status"] == "stopped" and s["stop_reason"] == "idle"
    assert [e["type"] for e in events(client)].count("session.idle_warning") == 2  # once per idle spell


def test_idle_not_decided_without_fresh_information(client):
    s = new_session(client).json()
    client.orch.tick()
    client.backend.set_users(next(iter(client.backend.containers)), desktop=False)
    client.orch.backend.probe = lambda *a: None  # container cannot be looked at
    client.clock.advance(minutes=30)
    client.orch.tick()
    assert client.get(f"/v1/sessions/{s['id']}").json()["status"] == "running"


def test_usage_ticks_add_up_to_the_total(client):
    s = new_session(client).json()
    client.orch.tick()  # running at 12:00
    for _ in range(12):
        client.clock.advance(minutes=1)
        client.orch.tick()
    client.clock.advance(seconds=30)
    client.delete(f"/v1/sessions/{s['id']}")  # 12.5 minutes in all

    evs = events(client)
    ticks = [e for e in evs if e["type"] == "usage.tick"]
    assert [t["usage"]["wall_minutes"] for t in ticks] == [5, 5, 2.5]
    assert ticks[0]["usage"]["started_at"].startswith("2026-01-01T12:00:00")
    assert ticks[0]["usage"]["stopped_at"].startswith("2026-01-01T12:05:00")
    assert sum(t["usage"]["gpu_minutes"] for t in ticks) == 12.5
    stopped = evs[-1]
    assert stopped["type"] == "session.stopped" and stopped["usage"]["wall_minutes"] == 12.5


def test_metrics(client):
    s = new_session(client).json()
    client.orch.tick()
    text = TestClient(client.app).get("/metrics").text  # no token needed
    assert 'sim_sessions{status="running"} 1' in text
    assert "sim_slots_used 1" in text
    assert f'sim_session_info{{session_id="{s["id"]}",user_id="u1",environment_id="gazebo-diff-drive",node="local"}} 1' in text
    assert f'sim_session_desktop_connected{{session_id="{s["id"]}"}} 1' in text
    assert 'sim_gpu_memory_total_bytes{node="local",gpu="0",name="Mock GPU"}' in text
    assert 'sim_node_up{node="local",remote="false"} 1' in text
    assert f'sim_session_vram_bytes{{session_id="{s["id"]}",user_id="u1"}} ' in text
    assert 'sim_usage_minutes_total{user_id="u1",environment_id="gazebo-diff-drive"} ' in text


def ws_limits(**extra):
    return {**LIMITS, "persistent_workspace": True, "workspace_quota_mb": 100, **extra}


def test_workspace_survives_between_sessions(client):
    assert client.get("/v1/users/u1/workspace").status_code == 404
    s = client.post("/v1/sessions", json={"user_id": "u1", "environment_id": "gazebo-shapes", "limits": ws_limits()}).json()
    client.orch.tick()
    vol = client.orch.volume_name("u1")
    assert vol in client.backend.volumes
    cid = next(iter(client.backend.containers))
    assert client.backend.containers[cid]["volume"] == vol

    s = client.get(f"/v1/sessions/{s['id']}").json()
    assert s["workspace"]["path"] == "/home/ubuntu/workspace" and s["workspace"]["quota_mb"] == 100
    w = client.get("/v1/users/u1/workspace").json()
    assert w["in_use"] is True and w["over_quota"] is False
    assert client.delete("/v1/users/u1/workspace").json()["code"] == "workspace_in_use"

    client.backend.volumes[vol]["size_mb"] = 42  # the user writes files
    client.delete(f"/v1/sessions/{s['id']}")  # measured at stop
    w = client.get("/v1/users/u1/workspace").json()
    assert w["size_mb"] == 42 and w["in_use"] is False

    # next session of the same user: same volume, files still there
    s2 = client.post("/v1/sessions", json={"user_id": "u1", "environment_id": "gazebo-diff-drive", "limits": ws_limits()}).json()
    cid2 = next(iter(client.backend.containers))
    assert client.backend.containers[cid2]["volume"] == vol and client.backend.volumes[vol]["size_mb"] == 42
    client.delete(f"/v1/sessions/{s2['id']}")

    assert client.delete("/v1/users/u1/workspace").status_code == 204
    assert vol not in client.backend.volumes
    assert client.get("/v1/users/u1/workspace").status_code == 404


def test_no_workspace_unless_asked(client):
    new_session(client)  # LIMITS has no persistent_workspace
    client.orch.tick()
    assert client.backend.volumes == {}
    assert next(iter(client.backend.containers.values()))["volume"] is None


def test_workspace_over_quota_event(client):
    s = client.post("/v1/sessions", json={"user_id": "u1", "environment_id": "gazebo-shapes", "limits": ws_limits()}).json()
    client.orch.tick()
    client.backend.volumes[client.orch.volume_name("u1")]["size_mb"] = 150
    client.clock.advance(minutes=5)
    client.orch.tick()
    over = [e for e in events(client) if e["type"] == "workspace.over_quota"]
    assert len(over) == 1 and over[0]["workspace"] == {"size_mb": 150, "quota_mb": 100}
    assert client.get("/v1/users/u1/workspace").json()["over_quota"] is True
    client.clock.advance(minutes=5)
    client.orch.tick()
    assert len([e for e in events(client) if e["type"] == "workspace.over_quota"]) == 1  # once
    assert client.get(f"/v1/sessions/{s['id']}").json()["status"] == "running"  # soft quota


def test_workspace_names_are_safe(client):
    name = client.orch.volume_name("ana@uji.es / weird ☃")
    assert name.startswith("sim-ws-") and name.replace("sim-ws-", "").isalnum()
    assert client.orch.volume_name("a") != client.orch.volume_name("b")


def test_environment_image_missing(client):
    client.backend.missing_images.add("sim-desktop:0.5")
    items = {e["id"]: e for e in client.get("/v1/environments").json()["items"]}
    assert items["gazebo-shapes"]["available"] is False and items["broken"]["available"] is True
    r = new_session(client, env="gazebo-shapes")
    assert r.status_code == 503 and r.json()["code"] == "environment_unavailable"
    assert "gazebo-shapes" not in client.get("/v1/capacity").json()["environments_available"]


def test_reload_catalogue(client, envs_dir):
    (envs_dir / "new-world.yaml").write_text(
        "id: new-world\nname: New\nresources: {cpus: 1, memory_mb: 512}\nruntime: {image: x, profile: plain, gpu: false}\n"
    )
    assert client.get("/v1/environments/new-world").status_code == 404
    ids = {e["id"] for e in client.post("/v1/environments/reload").json()["items"]}
    assert "new-world" in ids
    (envs_dir / "bad.yaml").write_text("id: BAD ID\n")
    r = client.post("/v1/environments/reload")
    assert r.status_code == 400 and r.json()["code"] == "invalid_catalogue"
    assert client.get("/v1/environments/new-world").status_code == 200  # previous catalogue kept


def test_turn_servers_per_session(make_client):
    import httpx

    from orchestrator.ice import IceConfig

    client = make_client(turn_secret="s3cret", cf_turn_key_id="key1", cf_turn_key_token="tok", ros_tunnel_host="ros-{slot}.example.com", desktop_url="https://desktop.example.com/")
    calls = []

    def cloudflare(request: httpx.Request):
        calls.append((request.url.path, request.headers["authorization"], request.content))
        if request.url.path.endswith("/generate-ice-servers"):
            return httpx.Response(201, json={"iceServers": [
                {"urls": ["stun:stun.cloudflare.com:3478"]},
                {"urls": ["turn:turn.cloudflare.com:3478?transport=udp", "turn:turn.cloudflare.com:80?transport=tcp", "turns:turn.cloudflare.com:443?transport=tcp"],
                 "username": "cfuser", "credential": "cfpass"},
            ]})
        return httpx.Response(204)

    client.orch.ice = IceConfig(client.orch.settings, http=httpx.Client(transport=httpx.MockTransport(cloudflare)))
    s = new_session(client).json()
    rtc = json.loads(next(iter(client.backend.containers.values()))["rtc_config"])
    coturn, cf = rtc["iceServers"]
    assert coturn["urls"] == ["turn:10.0.0.5:3478?transport=tcp"] and coturn["username"].endswith(":" + s["id"])
    assert cf == {"urls": ["turn:turn.cloudflare.com:3478?transport=udp", "turns:turn.cloudflare.com:443?transport=tcp"], "username": "cfuser", "credential": "cfpass"}
    assert calls[0][0] == "/v1/turn/keys/key1/credentials/generate-ice-servers" and calls[0][1] == "Bearer tok"
    assert json.loads(calls[0][2]) == {"ttl": 48 * 3600}

    client.orch.tick()
    s = client.get(f"/v1/sessions/{s['id']}").json()
    assert s["desktop"]["url"] == "https://desktop.example.com/"
    assert client.post(f"/v1/sessions/{s['id']}/access-token").json()["url"].startswith("https://desktop.example.com/_sim/enter?token=")
    tunnel = s["ros"]["tunnel"]
    assert tunnel["hostname"] == "ros-0.example.com" and tunnel["zenoh_endpoint"] == "tcp/127.0.0.1:7447"
    assert "cloudflared access tcp --hostname ros-0.example.com" in tunnel["command"]

    client.delete(f"/v1/sessions/{s['id']}")
    assert calls[-1][0] == "/v1/turn/keys/key1/credentials/cfuser/revoke"


def test_cloudflare_down_keeps_lan_turn(make_client):
    import httpx

    from orchestrator.ice import IceConfig

    client = make_client(turn_secret="s3cret", cf_turn_key_id="key1", cf_turn_key_token="tok")
    client.orch.ice = IceConfig(client.orch.settings, http=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    s = new_session(client).json()
    rtc = json.loads(next(iter(client.backend.containers.values()))["rtc_config"])
    assert len(rtc["iceServers"]) == 1
    client.orch.tick()
    assert client.get(f"/v1/sessions/{s['id']}").json()["ros"]["tunnel"] is None
