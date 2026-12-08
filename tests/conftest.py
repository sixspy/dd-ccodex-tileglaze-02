"""tileglaze 测试公共夹具：独立测试库、三席位令牌、造批/造样辅助。

测试态关键隔离手段：
  1. TILEGLAZE_TEST=1 走 data/test_tileglaze.db，绝不碰正式库；
  2. 应用全局连接与夹具连接归一（SQLite 多连接在 WAL 下各持读快照，会造成
     “夹具已清库、应用仍见旧章”的假绿假象）；
  3. 每个测试前清掉所有可变痕迹，保证 K-08 起点无章无扣留。
"""
from __future__ import annotations

import os
from pathlib import Path

# 必须在 import app 之前生效：测试态走 data/test_tileglaze.db，绝不碰正式库
os.environ["TILEGLAZE_TEST"] = "1"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app as app_module  # noqa: E402
from app import app  # noqa: E402
from backend.bootstrap import db as db_boot  # noqa: E402
from backend.mes import glaze_line, qc_delta  # noqa: E402

TEST_DB = Path(__file__).resolve().parents[1] / "data" / "test_tileglaze.db"
TABLES = (
    "run_events", "stamp_rows", "shadow_bins", "mutex_marks",
    "delta_e_samples", "align_pairs", "reclaim_batches",
)


def _reset_database(c) -> None:
    for table in TABLES:
        c.execute(f"DELETE FROM {table}")
    c.execute("DELETE FROM glaze_runs WHERE run_no LIKE 'TG-F02-%' OR run_no LIKE 'TG-DBG%'")
    c.commit()


@pytest.fixture(scope="session")
def client():
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(TEST_DB) + suffix)
        if p.exists():
            p.unlink()
    # 应用启动时建立全局连接；夹具统一复用这一条，杜绝跨连接快照不一致
    with TestClient(app) as c:
        yield c
    app_module._conn = None
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(TEST_DB) + suffix)
        if p.exists():
            p.unlink()


def _login(client: TestClient, username: str) -> str:
    r = client.post("/api/login", json={"username": username, "password": username})
    assert r.status_code == 200, r.text
    return r.json()["token"]


@pytest.fixture()
def lead_token(client):
    """窑操班长席（lead），唯一允许按章的席位。"""
    return _login(client, "kiln01")


@pytest.fixture()
def operator_token(client):
    """淋釉甲班（operator），普通写入席，不可按窑后章。"""
    return _login(client, "glaze01")


@pytest.fixture()
def viewer_token(client):
    """只读质检席（viewer），不能碰印泥。"""
    return _login(client, "view01")


@pytest.fixture()
def conn(client):
    # 与应用共用同一条连接：夹具写入对 API 立即可见，API 写入夹具也立即可断言
    c = app_module._conn
    _reset_database(c)
    yield c
    c.commit()


def make_run(conn, run_no: str, car_no: str, glaze_code: str = "GZ-Amber-12") -> dict:
    """挂在指定窑车上的新批次。"""
    return glaze_line.create_run(
        conn,
        run_no=run_no,
        car_no=car_no,
        glaze_code=glaze_code,
        viscosity_cp=42.5,
        wet_g=1280.0,
        status="kiln_out",
        spray_booth="SP-02",
        note="tileglaze-02 测试批",
    )


def make_unreturned_sample(conn, sample_no: str, run_id: int, de: float = 0.8) -> dict:
    """登记一枚未回传色差样（化验室色板还晾着）。"""
    return qc_delta.register_sample(conn, sample_no, run_id, de)
