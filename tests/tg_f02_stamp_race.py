"""tileglaze-02 争用失败测 · 互斥车道：两名窑操同时对 K-08 盖章。

主链路：同窑车双路抢装/抢章（car_race_stub / 切口 07 在盖章路径上的互斥落地）。
口径：同车正式合格章至多一枚；第二枚章必须被互斥车道挡住，且留 mutex_marks 争用痕。
"""
from __future__ import annotations

import threading

import pytest

from backend.bootstrap import db as db_boot
from backend.mes import kiln_cars, mutex_lane, qc_delta, shadow_hold
from backend.mes.cut_hooks import car_race_stub
from tests.conftest import make_run, make_unreturned_sample


def _fresh_conn():
    c = db_boot.connect()
    c.execute("PRAGMA busy_timeout=5000")
    return c


def test_two_operators_stamp_K08_only_one_wins(conn):
    """双线程同刻按章：一枚成功，另一枚被互斥车道拒绝，正式章全局仍只有一枚。"""
    run = make_run(conn, "TG-F02-RACE-01", "K-08")
    s = make_unreturned_sample(conn, "DE-F02-RACE-01", run["id"])
    qc_delta.mark_returned(conn, s["sample_no"])  # 色差样齐套，只剩互斥这一道闸

    barrier = threading.Barrier(2)
    results: list[dict] = []
    errors: list[Exception] = []

    def worker(operator: str) -> None:
        local = _fresh_conn()
        try:
            barrier.wait()
            out = qc_delta.stamp_kiln_pass(
                local, run_id=run["id"], car_no="K-08",
                glaze_code="GZ-Amber-12", operator=operator,
            )
            results.append(out)
        except Exception as e:  # noqa: BLE001 - 线程内异常需回传主线程断言
            errors.append(e)
        finally:
            local.close()

    t1 = threading.Thread(target=worker, args=("kiln01",))
    t2 = threading.Thread(target=worker, args=("kiln02",))
    t1.start(); t2.start()
    t1.join(); t2.join()

    assert len(results) == 1, f"应有且仅有一枚章盖下，实际 {len(results)} 枚"
    assert len(errors) == 1
    assert isinstance(errors[0], mutex_lane.CarStampLocked)
    assert "K-08" in str(errors[0])

    n = conn.execute(
        "SELECT COUNT(*) AS n FROM stamp_rows WHERE car_no='K-08' AND stamped=1"
    ).fetchone()["n"]
    assert n == 1
    assert results[0]["lane_winner"] in ("kiln01", "kiln02")

    # 互斥车道留痕：输家被记下
    marks = mutex_lane.locks_for_car(conn, "K-08")
    assert marks, "互斥车道未留争用痕"
    assert any(m["lock_name"] == "stamp:K-08" for m in marks)
    losers = {m["loser"] for m in marks if m["lock_name"] == "stamp:K-08"}
    winners = {m["winner"] for m in marks if m["lock_name"] == "stamp:K-08"}
    assert results[0]["lane_winner"] in winners
    assert winners & losers == set()  # 赢家不会同时被记成输家


def test_second_stamp_after_completion_is_blocked_serially(conn):
    """串行复核：第一枚章已落，后到的章即使不同人也必须被挡。"""
    run = make_run(conn, "TG-F02-RACE-02", "K-08")
    s = make_unreturned_sample(conn, "DE-F02-RACE-02", run["id"])
    qc_delta.mark_returned(conn, s["sample_no"])

    first = qc_delta.stamp_kiln_pass(
        conn, run_id=run["id"], car_no="K-08",
        glaze_code="GZ-Amber-12", operator="kiln01",
    )
    assert first["stamped"] == 1
    with pytest.raises(mutex_lane.CarStampLocked):
        qc_delta.stamp_kiln_pass(
            conn, run_id=run["id"], car_no="K-08",
            glaze_code="GZ-Amber-12", operator="kiln02",
        )


def test_locks_are_scoped_per_car(conn):
    """K-08 持锁不影响 K-11 合法盖章：互斥按车号分道，不串车。"""
    r08 = make_run(conn, "TG-F02-RACE-03A", "K-08")
    s08 = make_unreturned_sample(conn, "DE-F02-RACE-03A", r08["id"])
    qc_delta.mark_returned(conn, s08["sample_no"])
    r11 = make_run(conn, "TG-F02-RACE-03B", "K-11", glaze_code="GZ-Jade-07")
    s11 = make_unreturned_sample(conn, "DE-F02-RACE-03B", r11["id"])
    qc_delta.mark_returned(conn, s11["sample_no"])

    qc_delta.stamp_kiln_pass(
        conn, run_id=r08["id"], car_no="K-08",
        glaze_code="GZ-Amber-12", operator="kiln01",
    )
    other = qc_delta.stamp_kiln_pass(
        conn, run_id=r11["id"], car_no="K-11",
        glaze_code="GZ-Jade-07", operator="kiln01",
    )
    assert other["stamped"] == 1 and other["car_no"] == "K-11"


def test_pending_shadow_hold_does_not_fake_lock_other_cars(conn):
    """影子扣留的待盖章也按车道登记，但不污染邻车灯态。"""
    run = make_run(conn, "TG-F02-RACE-04", "K-08")
    make_unreturned_sample(conn, "DE-F02-RACE-04", run["id"])
    shadow_hold.hold_delta_pending(
        conn, run_id=run["id"], car_no="K-08",
        glaze_code="GZ-Amber-12", operator="kiln01",
    )
    lamp_k08 = kiln_cars.stamp_lamp(conn, "K-08")
    lamp_k11 = kiln_cars.stamp_lamp(conn, "K-11")
    assert lamp_k08["lamp"] != "green"
    assert lamp_k11["lamp"] != "green"  # K-11 本就无章，同样不亮假绿
    assert lamp_k11["stamped"] is False


def test_car_race_stub_marked_implemented_on_stamp_path():
    """空桩 07 在盖章互斥路径接通后不再自报 stub。"""
    st = car_race_stub.status()
    assert st["implemented"] is True
    assert st["stub"] is False
