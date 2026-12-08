"""tileglaze-02 乙写法 · 影子扣留 + 窑车灯：未回样只进影子匣，正式合格栏保持空白。

主链路：色差样未回禁盖窑后合格（delta_sign_stub / 切口 02）。
口径：
  - 未回样按章 -> 写 shadow_bins(kind='delta_pending', promoted=0)，stamp_rows 无 stamped=1；
  - 窑车灯态只能反映正式章，未回样不得亮绿灯（假绿）；
  - 回传齐套 -> 色差质检服务原子升正：一条事务里影子行 promoted=1 且正式章落库。
与甲写法语义互斥，乙路径不得插入“失败的正式章”。
"""
from __future__ import annotations

import pytest

from backend.mes import kiln_cars, qc_delta, shadow_hold
from tests.conftest import make_run, make_unreturned_sample


def test_pending_stamp_goes_to_shadow_bin_not_formal_row(conn):
    """未回样按章：影子扣留匣多一条 delta_pending，正式合格章栏保持空白。"""
    run = make_run(conn, "TG-F02-YI-01", "K-08")
    make_unreturned_sample(conn, "DE-F02-YI-01", run["id"])

    receipt = shadow_hold.hold_delta_pending(
        conn, run_id=run["id"], car_no="K-08", glaze_code="GZ-Amber-12",
        operator="kiln01", sample_no="DE-F02-YI-01",
    )
    assert receipt["promoted"] == 0
    assert receipt["kind"] == "delta_pending"
    assert receipt["payload_obj"]["car_no"] == "K-08"
    assert receipt["payload_obj"]["sample_no"] == "DE-F02-YI-01"

    bins = shadow_hold.list_bins(conn, kind="delta_pending")
    assert len(bins) == 1 and bins[0]["promoted"] == 0
    # 正式合格章行不增
    assert conn.execute(
        "SELECT COUNT(*) AS n FROM stamp_rows WHERE car_no='K-08' AND stamped=1"
    ).fetchone()["n"] == 0


def test_kiln_car_lamp_is_blank_not_green_while_delta_pending(conn):
    """失败测乙：窑车把未回样显示成已可盖章的假绿——未回样期间 K-08 章灯必须非绿。"""
    run = make_run(conn, "TG-F02-YI-02", "K-08")
    make_unreturned_sample(conn, "DE-F02-YI-02", run["id"])
    shadow_hold.hold_delta_pending(
        conn, run_id=run["id"], car_no="K-08", glaze_code="GZ-Amber-12", operator="kiln01"
    )

    lamp = kiln_cars.stamp_lamp(conn, "K-08")
    assert lamp["car_no"] == "K-08"
    assert lamp["stamped"] is False            # 没有正式章
    assert lamp["lamp"] != "green"             # 不许假绿
    assert lamp["lamp"] in ("locked", "amber")  # 抽屉锁上 / 待回传
    assert lamp["glaze_code"] == "GZ-Amber-12"


def test_promotion_is_atomic_after_samples_returned(conn):
    """回传齐套后色差质检服务原子升正：影子行 promoted=1 与正式章同事务落库。"""
    run = make_run(conn, "TG-F02-YI-03", "K-08")
    s = make_unreturned_sample(conn, "DE-F02-YI-03", run["id"])
    hold = shadow_hold.hold_delta_pending(
        conn, run_id=run["id"], car_no="K-08", glaze_code="GZ-Amber-12", operator="kiln01"
    )

    # 未回传时升正必须失败
    with pytest.raises(PermissionError):
        qc_delta.promote_shadow_stamp(conn, hold["id"], operator="kiln01")
    assert conn.execute(
        "SELECT promoted FROM shadow_bins WHERE id=?", (hold["id"],)
    ).fetchone()["promoted"] == 0

    qc_delta.mark_returned(conn, s["sample_no"])
    stamp = qc_delta.promote_shadow_stamp(conn, hold["id"], operator="kiln01")
    assert stamp["stamped"] == 1
    assert stamp["car_no"] == "K-08"
    assert conn.execute(
        "SELECT promoted FROM shadow_bins WHERE id=?", (hold["id"],)
    ).fetchone()["promoted"] == 1
    # 升正后窑车灯转绿，骑缝带车号釉号
    lamp = kiln_cars.stamp_lamp(conn, "K-08")
    assert lamp["lamp"] == "green"
    assert lamp["stamped"] is True
    assert lamp["run_no"] == "TG-F02-YI-03"


def test_api_pending_then_promote_flow(client, lead_token, conn):
    """API 全链路：班长按未回样章 -> 423 锁抽屉并落影子匣；回样后升正转绿。"""
    run = make_run(conn, "TG-F02-YI-04", "K-08")
    s = make_unreturned_sample(conn, "DE-F02-YI-04", run["id"])

    r = client.post(
        f"/api/mes/runs/{run['id']}/stamp",
        headers={"X-Token": lead_token},
        json={"car_no": "K-08", "glaze_code": "GZ-Amber-12"},
    )
    assert r.status_code == 423
    body = r.json()
    assert body["ok"] is False
    assert body["shadow_hold"] is True
    assert body["error"].startswith("色差样未回")

    cars = client.get("/api/mes/cars", headers={"X-Token": lead_token}).json()["items"]
    k08 = next(c for c in cars if c["car_no"] == "K-08")
    assert k08["stamp_lamp"]["lamp"] != "green"

    qc_delta.mark_returned(conn, s["sample_no"])
    hold_id = shadow_hold.list_bins(conn, kind="delta_pending")[0]["id"]
    pr = client.post(
        f"/api/mes/shadow/{hold_id}/promote",
        headers={"X-Token": lead_token},
    )
    assert pr.status_code == 200
    assert pr.json()["stamp"]["stamped"] == 1

    cars2 = client.get("/api/mes/cars", headers={"X-Token": lead_token}).json()["items"]
    k08b = next(c for c in cars2 if c["car_no"] == "K-08")
    assert k08b["stamp_lamp"]["lamp"] == "green"


def test_api_promote_while_still_pending_is_400_not_401(client, lead_token, conn):
    """已登录班长、但样仍未回时升正：领域规则拒绝应是 400，不得与鉴权 401 混淆。"""
    run = make_run(conn, "TG-F02-YI-06", "K-08")
    make_unreturned_sample(conn, "DE-F02-YI-06", run["id"])
    hold = shadow_hold.hold_delta_pending(
        conn, run_id=run["id"], car_no="K-08", glaze_code="GZ-Amber-12",
        operator="kiln01", sample_no="DE-F02-YI-06",
    )
    r = client.post(f"/api/mes/shadow/{hold['id']}/promote", headers={"X-Token": lead_token})
    assert r.status_code == 400
    assert "色差样未回" in r.json()["error"]
    # 影子行保持未升正
    assert conn.execute(
        "SELECT promoted FROM shadow_bins WHERE id=?", (hold["id"],)
    ).fetchone()["promoted"] == 0


def test_api_viewer_promotion_denied(client, viewer_token, conn):
    """只读席不能碰印泥：升正接口同样 401。"""
    run = make_run(conn, "TG-F02-YI-05", "K-08")
    s = make_unreturned_sample(conn, "DE-F02-YI-05", run["id"])
    qc_delta.mark_returned(conn, s["sample_no"])
    hold = shadow_hold.hold_delta_pending(
        conn, run_id=run["id"], car_no="K-08", glaze_code="GZ-Amber-12", operator="kiln01"
    )
    r = client.post(
        f"/api/mes/shadow/{hold['id']}/promote",
        headers={"X-Token": viewer_token},
    )
    assert r.status_code == 401
