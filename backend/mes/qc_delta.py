"""色差样与窑后双戳。"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from backend.mes import mutex_lane, shadow_hold


class DeltaRuleError(PermissionError):
    """色差质检领域规则拒绝（区别于席位鉴权的 401）：样未回/骑缝不符等，HTTP 400。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def list_samples(conn: sqlite3.Connection, run_id: int | None = None) -> list[dict[str, Any]]:
    if run_id:
        cur = conn.execute(
            "SELECT * FROM delta_e_samples WHERE run_id=? ORDER BY id DESC", (run_id,)
        )
    else:
        cur = conn.execute("SELECT * FROM delta_e_samples ORDER BY id DESC LIMIT 100")
    return [dict(r) for r in cur.fetchall()]


def register_sample(conn: sqlite3.Connection, sample_no: str, run_id: int, de: float) -> dict[str, Any]:
    conn.execute(
        """INSERT INTO delta_e_samples(sample_no, run_id, de_value, returned, prefill_blocked)
        VALUES (?,?,?,0,1)""",
        (sample_no, run_id, de),
    )
    conn.commit()
    cur = conn.execute("SELECT * FROM delta_e_samples WHERE sample_no=?", (sample_no,))
    return dict(cur.fetchone())


def mark_returned(conn: sqlite3.Connection, sample_no: str) -> dict[str, Any]:
    conn.execute(
        "UPDATE delta_e_samples SET returned=1, prefill_blocked=0 WHERE sample_no=?",
        (sample_no,),
    )
    conn.commit()
    cur = conn.execute("SELECT * FROM delta_e_samples WHERE sample_no=?", (sample_no,))
    return dict(cur.fetchone())


def stamp_row(conn: sqlite3.Connection, run_id: int, viscosity_ok: bool, delta_ok: bool) -> dict[str, Any]:
    """底层落账（保留旧签名）。新写路径请走 stamp_kiln_pass 的同事务核验。"""
    conn.execute(
        """INSERT INTO stamp_rows(run_id, viscosity_ok, delta_ok, stamped)
        VALUES (?,?,?,?)""",
        (run_id, 1 if viscosity_ok else 0, 1 if delta_ok else 0, 1 if viscosity_ok and delta_ok else 0),
    )
    conn.commit()
    cur = conn.execute(
        "SELECT * FROM stamp_rows WHERE run_id=? ORDER BY id DESC LIMIT 1", (run_id,)
    )
    return dict(cur.fetchone())


def _load_run(conn: sqlite3.Connection, run_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM glaze_runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        raise KeyError(f"批次#{run_id}不存在")
    return dict(row)


def _pending_samples(conn: sqlite3.Connection, run_id: int) -> list[dict[str, Any]]:
    """只认本批次名下的色差样；邻车/邻批的样不算数。"""
    rows = conn.execute(
        "SELECT * FROM delta_e_samples WHERE run_id=? ORDER BY id", (run_id,)
    ).fetchall()
    return [dict(r) for r in rows if not r["returned"]]


def _assert_stampable(conn: sqlite3.Connection, run: dict[str, Any], car_no: str, glaze_code: str) -> list[dict[str, Any]]:
    """盖章前置核验：车号骑缝、釉号同行、色差样齐套。任一不过即拒。"""
    if run.get("car_no") != car_no:
        raise DeltaRuleError(f"骑缝对不上：批次挂在{run.get('car_no')}，章台车号为{car_no}")
    if run.get("glaze_code") != glaze_code:
        raise ValueError(f"章面釉号{glaze_code}与车上釉号{run.get('glaze_code')}不在同一行")
    samples = conn.execute(
        "SELECT * FROM delta_e_samples WHERE run_id=? ORDER BY id", (run["id"],)
    ).fetchall()
    if not samples:
        raise DeltaRuleError("色差样未登记，窑尾章台抽屉锁上")
    pending = [dict(s) for s in samples if not s["returned"]]
    if pending:
        nos = "、".join(s["sample_no"] for s in pending)
        raise DeltaRuleError(f"色差样未回（{nos}），窑尾章台抽屉锁上，禁盖窑后合格")
    return [dict(s) for s in samples]


def _insert_formal_stamp(
    conn: sqlite3.Connection,
    run: dict[str, Any],
    operator: str,
    samples: list[dict[str, Any]],
) -> dict[str, Any]:
    """在已持互斥车道的事务内写正式合格章（调用方负责事务边界）。"""
    de_ok = all((s.get("de_value") is not None) for s in samples)
    viscosity_ok = bool(run.get("viscosity_cp"))
    delta_ok = bool(samples) and de_ok
    cur = conn.execute(
        """INSERT INTO stamp_rows
        (run_id, car_no, glaze_code, viscosity_ok, delta_ok, stamped, lane_winner, created_at)
        VALUES (?,?,?,?,?,1,?,?)""",
        (
            run["id"], run["car_no"], run["glaze_code"],
            1 if viscosity_ok else 0, 1 if delta_ok else 0,
            operator, _now(),
        ),
    )
    conn.execute(
        "UPDATE delta_e_samples SET stamped=1 WHERE run_id=?", (run["id"],)
    )
    return dict(conn.execute("SELECT * FROM stamp_rows WHERE id=?", (cur.lastrowid,)).fetchone())


def stamp_kiln_pass(
    conn: sqlite3.Connection,
    run_id: int,
    car_no: str,
    glaze_code: str,
    operator: str,
) -> dict[str, Any]:
    """甲写法：盖章与样件回传核验在同一数据库事务。

    样未回 -> 抛 PermissionError 并回滚，stamp_rows 正式合格章行不增。
    同车第二枚章 -> 互斥车道抛 CarStampLocked。
    """
    run = _load_run(conn, run_id)
    with mutex_lane.car_stamp_lock(conn, car_no, operator):
        samples = _assert_stampable(conn, run, car_no, glaze_code)
        row = _insert_formal_stamp(conn, run, operator, samples)
        conn.commit()
    return row


def promote_shadow_stamp(
    conn: sqlite3.Connection, bin_id: int, operator: str
) -> dict[str, Any]:
    """乙写法：回传齐套后色差质检服务原子升正。

    一条事务内：影子扣留行 promoted=1 + 正式合格章落库；
    样仍未回则整笔回滚，影子行保持 promoted=0。
    """
    hold = shadow_hold.get_bin(conn, bin_id)
    if hold["kind"] != "delta_pending":
        raise ValueError(f"影子匣#{bin_id}不是色差待回扣留，不能升正")
    if hold["promoted"]:
        raise DeltaRuleError(f"影子匣#{bin_id}已升正，禁止重复盖章")
    payload = hold["payload_obj"]
    run = _load_run(conn, int(payload["run_id"]))
    car_no = payload["car_no"]
    glaze_code = payload["glaze_code"]

    with mutex_lane.car_stamp_lock(conn, car_no, operator):
        samples = _assert_stampable(conn, run, car_no, glaze_code)
        row = _insert_formal_stamp(conn, run, operator, samples)
        shadow_hold.mark_promoted(conn, bin_id)
        conn.commit()
    return row

def delta_hint_0(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #0，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 0, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def sample_hint_1(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #1，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 1, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def stamp_hint_2(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #2，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 2, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def color_hint_3(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #3，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 3, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def delta_hint_4(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #4，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 4, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def sample_hint_5(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #5，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 5, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def stamp_hint_6(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #6，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 6, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def color_hint_7(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #7，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 7, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def delta_hint_8(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #8，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 8, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def sample_hint_9(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #9，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 9, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def stamp_hint_10(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #10，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 10, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def color_hint_11(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #11，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 11, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def delta_hint_12(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #12，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 12, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def sample_hint_13(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #13，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 13, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def stamp_hint_14(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #14，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 14, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def color_hint_15(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #15，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 15, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def delta_hint_16(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #16，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 16, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def sample_hint_17(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #17，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 17, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def stamp_hint_18(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #18，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 18, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def color_hint_19(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #19，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 19, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def delta_hint_20(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #20，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 20, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def sample_hint_21(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #21，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 21, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def stamp_hint_22(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #22，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 22, "ctx_keys": list(base.keys()), "domain": "tileglaze"}


def color_hint_23(ctx: dict[str, object] | None = None) -> dict[str, object]:
    """qc_delta 领域提示 #23，供 policy/总览引用。"""
    base = ctx or {}
    return {"module": "qc_delta", "hint": 23, "ctx_keys": list(base.keys()), "domain": "tileglaze"}
