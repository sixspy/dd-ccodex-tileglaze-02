"""装车/喷釉位争用痕（只读列出 + 盖章互斥车道 + race 记录）。"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator


class CarStampLocked(PermissionError):
    """同窑车正式合格章已被另一路抢走，第二枚章必须被挡下。"""


# 应用用单条 check_same_thread=False 连接；写事务须串行，避免同连接并发 BEGIN 嵌套。
_write_guard = threading.RLock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def stamp_lock_name(car_no: str) -> str:
    return f"stamp:{car_no}"


@contextmanager
def car_stamp_lock(
    conn: sqlite3.Connection, car_no: str, operator: str
) -> Iterator[None]:
    """以 stamp:<车号> 为道岔的互斥车道。

    SQLite 写事务在同库上串行化：BEGIN IMMEDIATE 先拿库级写锁，
    再查同车正式章，存在即抛 CarStampLocked 并留争用痕。
    若连接已在事务中（嵌套调用），复用外层事务、不擅自提交/回滚。
    """
    lock_name = stamp_lock_name(car_no)
    with _write_guard:
        nested = conn.in_transaction
        if not nested:
            conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute(
                "SELECT lane_winner FROM stamp_rows WHERE car_no=? AND stamped=1 LIMIT 1",
                (car_no,),
            ).fetchone()
            if row is not None:
                winner = row["lane_winner"] or "unknown"
                conn.execute(
                    """INSERT INTO mutex_marks(lock_name, winner, loser, created_at)
                    VALUES (?,?,?,?)""",
                    (lock_name, winner, operator, _now()),
                )
                if not nested:
                    conn.commit()
                raise CarStampLocked(
                    f"窑车{car_no}已盖正式合格章（持章：{winner}），第二枚章被互斥车道挡下"
                )
            yield
            if not nested:
                conn.commit()
        except CarStampLocked:
            raise
        except Exception:
            if not nested:
                conn.rollback()
            raise


def record_race(
    conn: sqlite3.Connection, lock_name: str, winner: str, loser: str
) -> dict[str, Any]:
    conn.execute(
        """INSERT INTO mutex_marks(lock_name, winner, loser, created_at)
        VALUES (?,?,?,?)""",
        (lock_name, winner, loser, _now()),
    )
    conn.commit()
    return {"lock": lock_name, "winner": winner, "loser": loser, "recorded": True}


def recent(conn: sqlite3.Connection, limit: int = 50) -> list[dict[str, Any]]:
    cur = conn.execute(
        "SELECT * FROM mutex_marks ORDER BY id DESC LIMIT ?", (limit,)
    )
    return [dict(r) for r in cur.fetchall()]


def locks_for_car(conn: sqlite3.Connection, car_no: str) -> list[dict[str, Any]]:
    like = f"%{car_no}%"
    cur = conn.execute(
        "SELECT * FROM mutex_marks WHERE lock_name LIKE ? ORDER BY id DESC LIMIT 20",
        (like,),
    )
    return [dict(r) for r in cur.fetchall()]


def locks_for_booth(conn: sqlite3.Connection, booth: str) -> list[dict[str, Any]]:
    like = f"%{booth}%"
    cur = conn.execute(
        "SELECT * FROM mutex_marks WHERE lock_name LIKE ? ORDER BY id DESC LIMIT 20",
        (like,),
    )
    return [dict(r) for r in cur.fetchall()]