"""tileglaze-02 五页联检 · 窑车灯/淋釉批次连坐/喷釉位枪位/回收釉桶号/席位权限。"""
from __future__ import annotations

from backend.mes import qc_delta, reclaim, shadow_hold, spray_booth
from tests.conftest import make_run, make_unreturned_sample


def test_full_flow_across_five_views(client, lead_token, viewer_token, conn):
    h_lead = {"X-Token": lead_token}
    h_view = {"X-Token": viewer_token}

    # 造批：K-08 挂一枚未回传色差样（题面复现）
    run = make_run(conn, "TG-F02-E2E-01", "K-08")
    sample = make_unreturned_sample(conn, "DE-F02-E2E-01", run["id"])

    # ① 窑车页：未回样时章灯非绿、印泥盒盖着
    cars = client.get("/api/mes/cars", headers=h_lead).json()["items"]
    k08 = next(c for c in cars if c["car_no"] == "K-08")
    assert k08["stamp_lamp"]["lamp"] in ("locked", "amber")
    assert k08["stamp_lamp"]["stamped"] is False

    # 班长按章 -> 423 锁抽屉，落影子扣留
    r = client.post(
        f"/api/mes/runs/{run['id']}/stamp",
        headers=h_lead,
        json={"car_no": "K-08", "glaze_code": "GZ-Amber-12"},
    )
    assert r.status_code == 423
    bin_id = r.json()["shadow_bin_id"]

    # 窑车灯转 amber（影子扣留），仍非绿
    cars = client.get("/api/mes/cars", headers=h_lead).json()["items"]
    k08 = next(c for c in cars if c["car_no"] == "K-08")
    assert k08["stamp_lamp"]["lamp"] == "amber"
    assert k08["stamp_lamp"]["shadow_pending"] is True

    # ② 淋釉批次明细：被章连坐显示影子扣留，正式章栏为 None
    detail = client.get(f"/api/mes/runs/{run['id']}", headers=h_lead).json()
    assert detail["formal_stamp"] is None
    assert len(detail["shadow_pending"]) == 1
    assert detail["shadow_pending"][0]["id"] == bin_id
    blocking = detail["panel_summary"]["blocking_codes"]
    assert "delta_pending" in blocking

    # ③ 喷釉位：只核枪位，盖章流程不得改写 gun_centered/holder
    before_booth = spray_booth.get_booth(conn, "SP-02")
    client.get("/api/mes/booths", headers=h_lead)
    after_booth = spray_booth.get_booth(conn, "SP-02")
    assert before_booth["gun_centered"] == after_booth["gun_centered"] == 1
    assert before_booth["holder"] == after_booth["holder"]

    # ④ 回收釉：只核桶号，盖章流程不碰回收桶
    reclaim.open_batch(conn, "RC-F02-E2E-01", run["id"], "PAIL-L1-77", "L1")
    pails = client.get("/api/mes/reclaim?q=PAIL-L1-77", headers=h_lead).json()["items"]
    assert len(pails) == 1 and pails[0]["pail_no"] == "PAIL-L1-77"

    # ⑤ 登录席位复看：只读质检席全程不能按章/升正
    denied = client.post(
        f"/api/mes/runs/{run['id']}/stamp",
        headers=h_view,
        json={"car_no": "K-08", "glaze_code": "GZ-Amber-12"},
    )
    assert denied.status_code == 401
    promote_denied = client.post(f"/api/mes/shadow/{bin_id}/promote", headers=h_view)
    assert promote_denied.status_code == 401

    # 色板回传 -> 班长原子升正 -> 灯转绿，明细正式章落库
    qc_delta.mark_returned(conn, sample["sample_no"])
    pr = client.post(f"/api/mes/shadow/{bin_id}/promote", headers=h_lead)
    assert pr.status_code == 200
    assert pr.json()["stamp"]["stamped"] == 1

    cars = client.get("/api/mes/cars", headers=h_lead).json()["items"]
    k08 = next(c for c in cars if c["car_no"] == "K-08")
    assert k08["stamp_lamp"]["lamp"] == "green"
    assert k08["stamp_lamp"]["glaze_code"] == "GZ-Amber-12"  # 章面釉号与车上釉号同行

    detail2 = client.get(f"/api/mes/runs/{run['id']}", headers=h_lead).json()
    assert detail2["formal_stamp"]["car_no"] == "K-08"
    assert detail2["shadow_pending"][0]["promoted"] == 1

    # 升正后喷釉位与回收釉仍保持原样（章不连坐改写它们）
    assert spray_booth.get_booth(conn, "SP-02")["gun_centered"] == 1
    assert reclaim.list_reclaim(conn, q="PAIL-L1-77")[0]["pail_no"] == "PAIL-L1-77"


def test_shadow_hold_helper_idempotent(conn):
    """同批重复按未回样章不刷影子行。"""
    run = make_run(conn, "TG-F02-E2E-02", "K-08")
    make_unreturned_sample(conn, "DE-F02-E2E-02", run["id"])
    first = shadow_hold.hold_delta_pending(
        conn, run["id"], "K-08", "GZ-Amber-12", "kiln01", sample_no="DE-F02-E2E-02"
    )
    second = shadow_hold.hold_delta_pending(
        conn, run["id"], "K-08", "GZ-Amber-12", "kiln01", sample_no="DE-F02-E2E-02"
    )
    assert first["id"] == second["id"]
    assert len(shadow_hold.list_bins(conn, "delta_pending")) == 1


def test_test_reset_endpoint_guarded(client, lead_token, viewer_token, monkeypatch):
    """清场端点：测试态班长可用、只读席 401；生产模式下此路 404。"""
    ok = client.post("/api/mes/test-reset/race-stamp", headers={"X-Token": lead_token})
    assert ok.status_code == 200 and ok.json()["ok"] is True
    denied = client.post("/api/mes/test-reset/race-stamp", headers={"X-Token": viewer_token})
    assert denied.status_code == 401

    import app as app_module

    monkeypatch.setenv("TILEGLAZE_TEST", "")
    # 端点内部直接读环境变量，模拟生产态：应返回 404 而非清场
    prod = client.post("/api/mes/test-reset/race-stamp", headers={"X-Token": lead_token})
    assert prod.status_code == 404
    monkeypatch.setenv("TILEGLAZE_TEST", "1")


def test_create_run_and_sample_api(client, lead_token, viewer_token):
    """建批/样件端点：写席位可造批与回样，只读席被拒。"""
    r = client.post(
        "/api/mes/runs",
        headers={"X-Token": lead_token},
        json={"run_no": "TG-F02-API-01", "car_no": "K-11", "glaze_code": "GZ-Jade-07"},
    )
    assert r.status_code == 200
    rid = r.json()["run"]["id"]
    s = client.post(
        f"/api/mes/runs/{rid}/delta-samples",
        headers={"X-Token": lead_token},
        json={"sample_no": "DE-F02-API-01", "returned": True},
    )
    assert s.status_code == 200 and s.json()["sample"]["returned"] == 1
    denied = client.post(
        "/api/mes/runs",
        headers={"X-Token": viewer_token},
        json={"run_no": "TG-F02-API-X", "car_no": "K-11"},
    )
    assert denied.status_code == 401
    dup = client.post(
        "/api/mes/runs",
        headers={"X-Token": lead_token},
        json={"run_no": "TG-F02-API-01", "car_no": "K-11", "glaze_code": "GZ-Jade-07"},
    )
    assert dup.status_code == 409  # 同号批次唯一约束冲突
