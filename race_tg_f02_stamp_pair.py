#!/usr/bin/env python3
"""tileglaze-02 并发双请求脚本：两名窑操同时对 K-08 送窑后合格章。

用法：
    python3 -I race_tg_f02_stamp_pair.py            # 服务层双线程直打 SQLite
    python3 -I race_tg_f02_stamp_pair.py --http     # 经 uvicorn 双 HTTP 请求（需先起服务）

正确口径：恰好一枚章成功（stamped=1），第二枚被互斥车道挡下（CarStampLocked / HTTP 409），
stamp_rows 中 K-08 正式合格章始终只有一枚，mutex_marks 留有 stamp:K-08 争用痕。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("TILEGLAZE_TEST", "1")

from backend.bootstrap import db as db_boot  # noqa: E402
from backend.mes import glaze_line, mutex_lane, qc_delta  # noqa: E402

CAR = "K-08"
RUN_NO = "TG-F02-RACEPAIR-01"
SAMPLE_NO = "DE-F02-RACEPAIR-01"
GLAZE = "GZ-Amber-12"


def _reset_service() -> int:
    """服务层模式：直连测试库备料（无外部服务进程占用该文件，安全）。"""
    conn = db_boot.bootstrap()
    conn.execute("DELETE FROM run_events")
    conn.execute("DELETE FROM stamp_rows WHERE car_no=?", (CAR,))
    conn.execute("DELETE FROM shadow_bins WHERE payload LIKE ?", (f'%"car_no": "{CAR}"%',))
    conn.execute("DELETE FROM mutex_marks WHERE lock_name=?", (mutex_lane.stamp_lock_name(CAR),))
    conn.execute("DELETE FROM delta_e_samples WHERE sample_no LIKE 'DE-F02-RACEPAIR%'")
    conn.execute("DELETE FROM glaze_runs WHERE run_no=?", (RUN_NO,))
    conn.commit()
    run = glaze_line.create_run(
        conn, run_no=RUN_NO, car_no=CAR, glaze_code=GLAZE,
        viscosity_cp=42.5, wet_g=1280.0, status="kiln_out", spray_booth="SP-02",
    )
    sample = qc_delta.register_sample(conn, SAMPLE_NO, run["id"], 0.8)
    qc_delta.mark_returned(conn, sample["sample_no"])  # 色差样齐套，只剩互斥这道闸
    conn.close()
    return run["id"]


def run_service_pair(run_id: int) -> int:
    barrier = threading.Barrier(2)
    outcomes: list[dict] = []

    def worker(operator: str) -> None:
        conn = db_boot.connect()
        try:
            barrier.wait()
            row = qc_delta.stamp_kiln_pass(
                conn, run_id=run_id, car_no=CAR, glaze_code=GLAZE, operator=operator
            )
            outcomes.append({"operator": operator, "ok": True, "stamp_id": row["id"]})
        except mutex_lane.CarStampLocked as e:
            outcomes.append({"operator": operator, "ok": False, "blocked": str(e)})
        except Exception as e:  # noqa: BLE001 - 线程内异常需回传主线程断言
            outcomes.append({"operator": operator, "ok": False, "error": repr(e)})
        finally:
            conn.close()

    threads = [
        threading.Thread(target=worker, args=("kiln01",)),
        threading.Thread(target=worker, args=("kiln02",)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    conn = db_boot.bootstrap()
    formal = conn.execute(
        "SELECT COUNT(*) AS n FROM stamp_rows WHERE car_no=? AND stamped=1", (CAR,)
    ).fetchone()["n"]
    marks = conn.execute(
        "SELECT winner, loser FROM mutex_marks WHERE lock_name=?",
        (mutex_lane.stamp_lock_name(CAR),),
    ).fetchall()
    conn.close()

    print(json.dumps({"outcomes": outcomes}, ensure_ascii=False, indent=2))
    print(f"K-08 正式合格章数：{formal}（期望 1）")
    print(f"互斥车道争用痕：{[dict(m) for m in marks]}")
    ok = (
        sum(1 for o in outcomes if o["ok"]) == 1
        and sum(1 for o in outcomes if o.get("blocked")) == 1
        and formal == 1
        and bool(marks)
    )
    print("结果：", "互斥车道挡下第二枚章 ✅" if ok else "互斥失效，双章抢入 ❌")
    return 0 if ok else 1


def run_http_pair(base: str = "http://127.0.0.1:13811") -> int:
    import urllib.error
    import urllib.request

    def _post(path: str, body: dict, token: str | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode()
        req = urllib.request.Request(base + path, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("X-Token", token)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            raw = e.read().decode()
            try:
                return e.code, json.loads(raw)
            except json.JSONDecodeError:
                return e.code, {"raw": raw or "(空响应)"}
        except urllib.error.URLError as e:
            return 0, {"transport_error": str(e)}

    # 全程走 API 备料，绝不直连服务占用的库文件（DELETE 日志下跨进程写会毒化服务连接）
    _, login = _post("/api/login", {"username": "kiln01", "password": "kiln01"})
    token = login.get("token")
    if not token:
        print("登录失败，服务是否已在", base, "启动？")
        return 1

    # 纳秒序号跨进程唯一，避开 run_no/sample_no 唯一约束，脚本可反复执行
    seq = time.time_ns()
    run_no = f"{RUN_NO}-{seq}"
    sample_no = f"{SAMPLE_NO}-{seq}"

    # 清掉 K-08 上一轮的正式章/争用痕，保证这一轮是“两名窑操同时抢第一枚章”
    reset_code, reset_body = _post("/api/mes/test-reset/race-stamp", {}, token=token)
    if reset_code != 200:
        print("K-08 清场失败（", reset_code, reset_body, "）；若在生产环境该端点本就不存在")
        return 1

    _, created = _post(
        "/api/mes/runs",
        {"run_no": run_no, "car_no": CAR, "glaze_code": GLAZE},
        token=token,
    )
    if "run" not in created:
        print("造批失败：", created)
        return 1
    run_id = created["run"]["id"]
    _, sample_resp = _post(
        f"/api/mes/runs/{run_id}/delta-samples",
        {"sample_no": sample_no, "de": 0.8, "returned": True},  # 色板已回，只剩互斥这道闸
        token=token,
    )
    if not sample_resp.get("ok"):
        print("色差样登记失败：", sample_resp)
        return 1

    barrier = threading.Barrier(2)
    responses: list[dict] = []

    def call(op: str) -> None:
        barrier.wait()
        status, body = _post(
            f"/api/mes/runs/{run_id}/stamp",
            {"car_no": CAR, "glaze_code": GLAZE},
            token=token,
        )
        responses.append({"operator": op, "status": status, "body": body})

    threads = [threading.Thread(target=call, args=(o,)) for o in ("kiln01", "kiln02")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    print(json.dumps(responses, ensure_ascii=False, indent=2))
    statuses = sorted(r["status"] for r in responses)
    ok = statuses == [200, 409]
    print("结果：", "HTTP 双请求一胜一挡 ✅" if ok else f"HTTP 争用口径异常（{statuses}）❌")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="K-08 双窑操同时盖章争用脚本")
    parser.add_argument("--http", action="store_true", help="走 HTTP 双请求而非服务层双线程")
    parser.add_argument("--base", default="http://127.0.0.1:13811", help="HTTP 模式服务地址")
    args = parser.parse_args()
    if args.http:
        print(f"两名窑操经 {args.base} 同时对 {CAR} 盖章 …")
        return run_http_pair(args.base)
    run_id = _reset_service()
    print(f"批次 {RUN_NO}（#{run_id}）色差样已齐套，两名窑操同时对 {CAR} 盖章 …")
    return run_service_pair(run_id)


if __name__ == "__main__":
    sys.exit(main())
