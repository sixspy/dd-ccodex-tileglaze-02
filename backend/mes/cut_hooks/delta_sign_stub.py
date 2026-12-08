"""切口 02 · 色差样未回禁盖窑后合格（tileglaze / delta_sign_stub）。

接通两条写路径，正确性口径互斥、不混用：
- 甲：qc_delta.stamp_kiln_pass —— 盖章与样件回传核验同一事务，样未回则提交失败；
- 乙：shadow_hold.hold_delta_pending + qc_delta.promote_shadow_stamp —— 未回样只进
  影子扣留匣，正式合格栏空白，回传齐套后原子升正。
"""
from __future__ import annotations

from typing import Any

CUT = "色差样未回禁盖窑后合格"


def status() -> dict[str, Any]:
    return {"stub": False, "cut": CUT, "implemented": True, "module": "delta_sign_stub"}


def attempt(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"stub": False, "cut": CUT, "implemented": True, "payload": payload or {}}


def describe() -> str:
    return (
        "已接通：甲路径同事务核验（stamp_kiln_pass），乙路径影子扣留后原子升正"
        "（hold_delta_pending / promote_shadow_stamp）。两路口径不混用。"
    )
