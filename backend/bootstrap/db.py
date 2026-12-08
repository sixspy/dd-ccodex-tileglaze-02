"""SQLite 引导 · 瓷砖施釉窑台。"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
DB_PATH = DATA / "tileglaze.db"
TEST_DB_PATH = DATA / "test_tileglaze.db"
FIXTURES = ROOT / "fixtures" / "seed.json"


def active_db_path() -> Path:
    """测试态（TILEGLAZE_TEST=1）走独立测试库，不碰正式库。"""
    return TEST_DB_PATH if os.environ.get("TILEGLAZE_TEST") == "1" else DB_PATH

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY,
        username TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        role TEXT NOT NULL,
        display_name TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS glaze_runs (
        id INTEGER PRIMARY KEY,
        run_no TEXT UNIQUE NOT NULL,
        car_no TEXT,
        glaze_code TEXT,
        viscosity_cp REAL,
        wet_g REAL,
        reclaim_g REAL,
        status TEXT NOT NULL DEFAULT 'draft',
        trial_flag INTEGER DEFAULT 0,
        spray_booth TEXT,
        kiln_zone TEXT,
        note TEXT,
        created_at TEXT,
        updated_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS kiln_cars (
        id INTEGER PRIMARY KEY,
        car_no TEXT UNIQUE NOT NULL,
        cleaned INTEGER DEFAULT 0,
        pressure_ok INTEGER DEFAULT 1,
        last_run_id INTEGER,
        load_status TEXT DEFAULT 'idle',
        sweep_note TEXT,
        updated_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS spray_booths (
        id INTEGER PRIMARY KEY,
        booth_code TEXT UNIQUE NOT NULL,
        gun_centered INTEGER DEFAULT 0,
        holder TEXT,
        formal INTEGER DEFAULT 0,
        last_token TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS delta_e_samples (
        id INTEGER PRIMARY KEY,
        sample_no TEXT UNIQUE NOT NULL,
        run_id INTEGER,
        returned INTEGER DEFAULT 0,
        de_value REAL,
        prefill_blocked INTEGER DEFAULT 1,
        stamped INTEGER DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS recipe_points (
        id INTEGER PRIMARY KEY,
        car_id INTEGER NOT NULL,
        glaze_pt TEXT NOT NULL,
        sealed INTEGER DEFAULT 0,
        line_code TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS reclaim_batches (
        id INTEGER PRIMARY KEY,
        batch_no TEXT UNIQUE NOT NULL,
        run_id INTEGER,
        reclaim_g REAL,
        wet_g REAL,
        aligned INTEGER DEFAULT 0,
        pail_no TEXT,
        line_code TEXT,
        status TEXT DEFAULT 'open'
    )""",
    """CREATE TABLE IF NOT EXISTS align_pairs (
        id INTEGER PRIMARY KEY,
        run_id INTEGER,
        wet_g REAL,
        reclaim_g REAL,
        aligned INTEGER DEFAULT 0,
        written_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS mutex_marks (
        id INTEGER PRIMARY KEY,
        lock_name TEXT,
        winner TEXT,
        loser TEXT,
        created_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS shadow_bins (
        id INTEGER PRIMARY KEY,
        kind TEXT,
        payload TEXT,
        promoted INTEGER DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS stamp_rows (
        id INTEGER PRIMARY KEY,
        run_id INTEGER,
        car_no TEXT,
        glaze_code TEXT,
        viscosity_ok INTEGER DEFAULT 0,
        delta_ok INTEGER DEFAULT 0,
        stamped INTEGER DEFAULT 0,
        lane_winner TEXT,
        created_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS run_events (
        id INTEGER PRIMARY KEY,
        run_id INTEGER,
        event_type TEXT,
        detail TEXT,
        created_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_runs_status ON glaze_runs(status)",
    "CREATE INDEX IF NOT EXISTS idx_runs_car ON glaze_runs(car_no)",
    "CREATE INDEX IF NOT EXISTS idx_runs_no ON glaze_runs(run_no)",
    # 同车正式合格章至多一枚（影子行 stamped=0 不受约束）——互斥车道的数据库兜底
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_stamp_formal_car ON stamp_rows(car_no) WHERE stamped=1",
]


def _migrate(conn: sqlite3.Connection) -> None:
    """旧库补列（CREATE TABLE IF NOT EXISTS 不会改既有表）。"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(stamp_rows)").fetchall()}
    for name, ddl in (
        ("car_no", "ALTER TABLE stamp_rows ADD COLUMN car_no TEXT"),
        ("glaze_code", "ALTER TABLE stamp_rows ADD COLUMN glaze_code TEXT"),
        ("lane_winner", "ALTER TABLE stamp_rows ADD COLUMN lane_winner TEXT"),
        ("created_at", "ALTER TABLE stamp_rows ADD COLUMN created_at TEXT"),
    ):
        if name not in cols:
            conn.execute(ddl)


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(active_db_path(), check_same_thread=False, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    # 测试态用回滚日志：单写者拿写锁即决，避免 WAL 多连接各持读快照造成的
    # “已提交数据不可见”，也避免测试线程在 WAL 写锁上互相等满 busy_timeout。
    mode = "DELETE" if os.environ.get("TILEGLAZE_TEST") == "1" else "WAL"
    conn.execute(f"PRAGMA journal_mode={mode}")
    return conn


def bootstrap() -> sqlite3.Connection:
    conn = connect()
    for sql in SCHEMA:
        conn.execute(sql)
    _migrate(conn)
    conn.commit()
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        seed(conn)
    return conn


def seed(conn: sqlite3.Connection) -> None:
    raw = json.loads(FIXTURES.read_text(encoding="utf-8"))
    for u in raw.get("users", []):
        conn.execute(
            "INSERT OR IGNORE INTO users(username, password, role, display_name) VALUES (?,?,?,?)",
            (u["username"], u["password"], u["role"], u.get("display_name", u["username"])),
        )
    for row in raw.get("rows", []):
        table = row["table"]
        data = row["data"]
        cols = ",".join(data.keys())
        ph = ",".join("?" for _ in data)
        conn.execute(
            f"INSERT OR IGNORE INTO {table} ({cols}) VALUES ({ph})",
            list(data.values()),
        )
    conn.commit()


def table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    out: dict[str, int] = {}
    cur = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    for (name,) in cur.fetchall():
        if name.startswith("sqlite_"):
            continue
        n = conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
        out[name] = n
    return out
