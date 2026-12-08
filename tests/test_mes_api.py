"""tileglaze MES API 冒烟。"""
from __future__ import annotations

import pytest

# 测试库隔离与会话级 client 由 tests/conftest.py 统一负责；
# 切勿在模块导入期建 TestClient 或删库——会与会话连接的生命周期打架。


@pytest.fixture(scope="module")
def token(client):
    r = client.post("/api/login", json={"username": "glaze01", "password": "glaze01"})
    assert r.status_code == 200
    return r.json()["token"]


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["line"] == "tileglaze"
    assert body["ui"]["theme"] == "kiln_green_dark"


def test_mes_runs_query(client, token):
    h = {"X-Token": token}
    r = client.get("/api/mes/runs?status=kiln_in", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert "items" in body
    assert isinstance(body["items"], list)


def test_mes_run_detail(client, token):
    h = {"X-Token": token}
    lst = client.get("/api/mes/runs", headers=h).json()["items"]
    assert lst
    rid = lst[0]["id"]
    d = client.get(f"/api/mes/runs/{rid}", headers=h)
    assert d.status_code == 200
    assert "run" in d.json()


def test_mes_cars(client, token):
    r = client.get("/api/mes/cars", headers={"X-Token": token})
    assert r.status_code == 200
    assert len(r.json()["items"]) >= 1


def test_mes_reclaim(client, token):
    r = client.get("/api/mes/reclaim", headers={"X-Token": token})
    assert r.status_code == 200
    assert "items" in r.json()


def test_stubs(client):
    r = client.get("/api/mes/stubs")
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 15
    # 切口 02（色差样未回禁盖章）与 07（同窑车双路抢章）已接通，其余 13 个仍是空桩
    by_module = {i["module"]: i for i in items}
    assert by_module["delta_sign_stub"]["implemented"] is True
    assert by_module["car_race_stub"]["implemented"] is True
    assert all(
        i.get("stub")
        for m, i in by_module.items()
        if m not in ("delta_sign_stub", "car_race_stub")
    )


def test_login_fail(client):
    r = client.post("/api/login", json={"username": "x", "password": "y"})
    assert r.status_code == 401
