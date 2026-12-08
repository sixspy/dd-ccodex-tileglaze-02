"""错釉影子扣留只读册（题面「整车退回或影子扣留择一」参照）。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def list_bins(conn: sqlite3.Connection, kind: str | None = None) -> list[dict[str, Any]]:
    if kind:
        cur = conn.execute(
            "SELECT * FROM shadow_bins WHERE kind=? ORDER BY id DESC", (kind,)
        )
    else:
        cur = conn.execute("SELECT * FROM shadow_bins ORDER BY id DESC LIMIT 100")
    out = []
    for row in cur.fetchall():
        item = dict(row)
        try:
            item["payload_obj"] = json.loads(row["payload"] or "{}")
        except json.JSONDecodeError:
            item["payload_obj"] = {}
        out.append(item)
    return out


def describe_mis_glaze(conn: sqlite3.Connection, run_no: str) -> dict[str, Any]:
    cur = conn.execute("SELECT id FROM glaze_runs WHERE run_no=?", (run_no,))
    run = cur.fetchone()
    if not run:
        return {"run_no": run_no, "found": False}
    bins = conn.execute(
        "SELECT * FROM shadow_bins WHERE kind='mis_glaze' AND payload LIKE ?",
        (f"%{run_no}%",),
    ).fetchall()
    return {
        "run_no": run_no,
        "found": True,
        "shadow_count": len(bins),
        "items": [dict(b) for b in bins],
        "note": "正式退回或影子扣留写路径在 mis_glaze 空桩择一",
    }


def seed_demo_bin(conn: sqlite3.Connection, run_no: str) -> dict[str, Any]:
    payload = json.dumps({"run_no": run_no, "reason": "demo_shadow", "at": _now()})
    conn.execute(
        "INSERT INTO shadow_bins(kind, payload, promoted) VALUES (?,?,0)",
        ("mis_glaze", payload),
    )
    conn.commit()
    return list_bins(conn, "mis_glaze")[0]


def hold_delta_pending(
    conn: sqlite3.Connection,
    run_id: int,
    car_no: str,
    glaze_code: str,
    operator: str,
    sample_no: str | None = None,
) -> dict[str, Any]:
    """乙写法：未回色差样的盖章请求只进影子扣留匣，正式合格栏保持空白。

    同车同批已有未升正扣留时复用一条，避免重复按章刷影子行。
    """
    run = conn.execute(
        "SELECT run_no FROM glaze_runs WHERE id=?", (run_id,)
    ).fetchone()
    run_no = run["run_no"] if run else None
    existing = conn.execute(
        """SELECT id FROM shadow_bins
        WHERE kind='delta_pending' AND promoted=0 AND payload LIKE ?
        ORDER BY id DESC LIMIT 1""",
        (f'%"run_id": {run_id}%',),
    ).fetchone()
    if existing:
        return next(b for b in list_bins(conn, "delta_pending") if b["id"] == existing["id"])

    payload = json.dumps(
        {
            "reason": "delta_sample_not_returned",
            "run_id": run_id,
            "run_no": run_no,
            "car_no": car_no,
            "glaze_code": glaze_code,
            "sample_no": sample_no,
            "operator": operator,
            "at": _now(),
        },
        ensure_ascii=False,
    )
    cur = conn.execute(
        "INSERT INTO shadow_bins(kind, payload, promoted) VALUES (?,?,0)",
        ("delta_pending", payload),
    )
    conn.commit()
    return next(b for b in list_bins(conn, "delta_pending") if b["id"] == cur.lastrowid)


def mark_promoted(conn: sqlite3.Connection, bin_id: int) -> None:
    """原子升正的影子侧半步：与正式章同事务调用，不得自行 commit。"""
    conn.execute("UPDATE shadow_bins SET promoted=1 WHERE id=?", (bin_id,))


def get_bin(conn: sqlite3.Connection, bin_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM shadow_bins WHERE id=?", (bin_id,)).fetchone()
    if not row:
        raise KeyError(f"影子扣留匣#{bin_id}不存在")
    item = dict(row)
    try:
        item["payload_obj"] = json.loads(row["payload"] or "{}")
    except json.JSONDecodeError:
        item["payload_obj"] = {}
    return item