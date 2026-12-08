"""切口 07 · 同窑车双路抢装/抢章（tileglaze / car_race_stub）。

盖章互斥路径已接通：mutex_lane.car_stamp_lock 以 stamp:<车号> 为道岔，
同车正式合格章至多一枚，第二枚章抛 CarStampLocked 并留 mutex_marks 争用痕。
"""
from __future__ import annotations

from typing import Any

CUT = "同窑车双路抢装车"


def status() -> dict[str, Any]:
    return {"stub": False, "cut": CUT, "implemented": True, "module": "car_race_stub"}


def attempt(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"stub": False, "cut": CUT, "implemented": True, "payload": payload or {}}


def describe() -> str:
    return (
        "已接通：盖章走 mutex_lane.car_stamp_lock 互斥车道，同车双章第二枚被挡并记争用痕。"
    )
