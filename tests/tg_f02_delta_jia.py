"""tileglaze-02 甲写法 · 色差质检服务：盖章与样件回传核验同一数据库事务。

主链路：色差样未回禁盖窑后合格（delta_sign_stub / 切口 02）。
口径：样未回 -> 事务提交失败 -> stamp_rows 正式合格章行（stamped=1）不增。
"""
from __future__ import annotations

import pytest

from backend.mes import qc_delta, shadow_hold
from backend.mes.cut_hooks import delta_sign_stub
from tests.conftest import make_run, make_unreturned_sample


def _formal_stamp_count(conn, car_no: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM stamp_rows WHERE car_no=? AND stamped=1",
        (car_no,),
    ).fetchone()
    return row["n"]


def test_unreturned_delta_sample_blocks_formal_stamp(conn):
    """复现题面：未回传色差样挂在 TG-2026-1204-01 同款批次上，窑后合格章必须盖不下。"""
    run = make_run(conn, "TG-F02-JIA-01", "K-08")
    make_unreturned_sample(conn, "DE-F02-JIA-01", run["id"])
    before = _formal_stamp_count(conn, "K-08")

    with pytest.raises(PermissionError) as ei:
        qc_delta.stamp_kiln_pass(
            conn, run_id=run["id"], car_no="K-08", glaze_code="GZ-Amber-12", operator="kiln01"
        )
    assert "色差样未回" in str(ei.value)

    conn.rollback()
    assert _formal_stamp_count(conn, "K-08") == before  # 正式合格章行不增
    # 甲写法不往影子匣落任何东西：扣留匣保持空
    assert shadow_hold.list_bins(conn, kind="delta_pending") == []


def test_stamp_commits_only_after_all_samples_returned(conn):
    """回传齐套后同事务提交，正式合格章行恰好增一枚，且记下车号釉号骑缝。"""
    run = make_run(conn, "TG-F02-JIA-02", "K-08")
    make_unreturned_sample(conn, "DE-F02-JIA-02A", run["id"])
    make_unreturned_sample(conn, "DE-F02-JIA-02B", run["id"])

    with pytest.raises(PermissionError):
        qc_delta.stamp_kiln_pass(
            conn, run_id=run["id"], car_no="K-08", glaze_code="GZ-Amber-12", operator="kiln01"
        )

    qc_delta.mark_returned(conn, "DE-F02-JIA-02A")
    with pytest.raises(PermissionError):  # 只回一枚仍不行
        qc_delta.stamp_kiln_pass(
            conn, run_id=run["id"], car_no="K-08", glaze_code="GZ-Amber-12", operator="kiln01"
        )

    qc_delta.mark_returned(conn, "DE-F02-JIA-02B")
    out = qc_delta.stamp_kiln_pass(
        conn, run_id=run["id"], car_no="K-08", glaze_code="GZ-Amber-12", operator="kiln01"
    )
    assert out["stamped"] == 1
    assert out["car_no"] == "K-08"
    assert out["glaze_code"] == "GZ-Amber-12"  # 章面釉号与车上釉号同一行
    assert _formal_stamp_count(conn, "K-08") == 1


def test_neighbor_car_sample_cannot_stamp_K08(conn):
    """邻车 K-11 的样不许挪给 K-08：样件 run 与盖章车号对不上即拒。"""
    run_k08 = make_run(conn, "TG-F02-JIA-03", "K-08")
    run_k11 = make_run(conn, "TG-F02-JIA-03N", "K-11", glaze_code="GZ-Jade-07")
    s = make_unreturned_sample(conn, "DE-F02-JIA-03N", run_k11["id"])
    qc_delta.mark_returned(conn, s["sample_no"])  # K-11 的样回了

    with pytest.raises(PermissionError) as ei:
        qc_delta.stamp_kiln_pass(
            conn, run_id=run_k08["id"], car_no="K-08",
            glaze_code="GZ-Amber-12", operator="kiln01",
        )
    assert "色差样" in str(ei.value)
    assert _formal_stamp_count(conn, "K-08") == 0


def test_stamp_glaze_code_must_match_run_row(conn):
    """章面釉号要与车上釉号同一行：釉号不符拒绝盖章。"""
    run = make_run(conn, "TG-F02-JIA-04", "K-08", glaze_code="GZ-Amber-12")
    s = make_unreturned_sample(conn, "DE-F02-JIA-04", run["id"])
    qc_delta.mark_returned(conn, s["sample_no"])

    with pytest.raises(ValueError) as ei:
        qc_delta.stamp_kiln_pass(
            conn, run_id=run["id"], car_no="K-08",
            glaze_code="GZ-Jade-07", operator="kiln01",
        )
    assert "釉号" in str(ei.value)
    assert _formal_stamp_count(conn, "K-08") == 0


def test_api_viewer_cannot_touch_inkpad(client, viewer_token):
    """只读质检席不能代按章：HTTP 401，库里无正式章。"""
    r = client.post(
        "/api/mes/runs/1/stamp",
        headers={"X-Token": viewer_token},
        json={"car_no": "K-08", "glaze_code": "GZ-Amber-12"},
    )
    assert r.status_code == 401


def test_api_lead_stamp_rejected_when_delta_pending(client, lead_token, conn):
    """窑操班长席复看：未回样时按章被 400 挡回，正式合格章行不增。"""
    run = make_run(conn, "TG-F02-JIA-05", "K-08")
    make_unreturned_sample(conn, "DE-F02-JIA-05", run["id"])
    before = _formal_stamp_count(conn, "K-08")

    r = client.post(
        f"/api/mes/runs/{run['id']}/stamp",
        headers={"X-Token": lead_token},
        json={"car_no": "K-08", "glaze_code": "GZ-Amber-12"},
    )
    assert r.status_code in (400, 423)  # 甲：事务拒绝；乙：423 锁抽屉落影子匣，均不得出正式章
    assert "色差样未回" in r.json()["error"]
    assert _formal_stamp_count(conn, "K-08") == before


def test_delta_sign_stub_marked_implemented_after_jia_path():
    """空桩 02 接通后不再自报 stub。"""
    st = delta_sign_stub.status()
    assert st["implemented"] is True
    assert st["stub"] is False
