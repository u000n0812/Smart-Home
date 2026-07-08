"""SQLite 기반의 얇은 데이터 계층.

FAB의 MES(생산정보시스템)가 하는 일 — 센서 이력, 설비 가동 실적,
자재 수불 실적을 한 곳에 기록하고 조회하는 역할 — 의 축소판이다.
"""

import sqlite3
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "homefab.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS sensor_readings (      -- 센서 이력 (온도/습도/전력)
    ts     TEXT NOT NULL,                          -- ISO8601, 시간 단위
    metric TEXT NOT NULL,                          -- temp_c / humidity / power_kw
    value  REAL NOT NULL,
    PRIMARY KEY (ts, metric)
);
CREATE TABLE IF NOT EXISTS appliance_runs (       -- 설비 가동 실적
    date       TEXT NOT NULL,
    appliance  TEXT NOT NULL,
    start_hour INTEGER NOT NULL,
    duration_h INTEGER NOT NULL,
    energy_kwh REAL NOT NULL,
    cost_won   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS consumption_log (      -- 자재 사용 실적 (수불)
    date TEXT NOT NULL,
    item TEXT NOT NULL,
    qty  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS stock (                -- 현재고
    item TEXT PRIMARY KEY,
    qty  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS anomalies (            -- 이상 감지 이력 (Risk/Issue)
    ts       TEXT NOT NULL,
    metric   TEXT NOT NULL,
    value    REAL NOT NULL,
    zscore   REAL NOT NULL,
    severity TEXT NOT NULL,
    note     TEXT NOT NULL,
    PRIMARY KEY (ts, metric)
);
"""


def connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def reset(db_path: Path = DB_PATH) -> None:
    """시뮬레이션 재실행 시 기존 데이터를 비운다."""
    if db_path.exists():
        db_path.unlink()
