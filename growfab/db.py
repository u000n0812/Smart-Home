"""SQLite 기반의 얇은 데이터 계층 — 미니 MES.

Lot 이력, 센서 이력, 자재 수불, 이상 감지 이력을 한 곳에 기록한다.
시뮬레이션과 실측(라즈베리파이)이 같은 스키마를 사용한다.
"""

import sqlite3
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "growfab.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS lots (                 -- 생산 Lot (트레이 1판)
    id           TEXT PRIMARY KEY,                 -- 예: L2607-03
    variety      TEXT NOT NULL,
    tray         INTEGER NOT NULL,                 -- 배정 트레이 슬롯 (1~4)
    sow_date     TEXT NOT NULL,                    -- 파종일
    plan_harvest TEXT NOT NULL,                    -- 계획 수확일
    due_date     TEXT NOT NULL,                    -- 수요(주문) 납기
    harvest_date TEXT,                             -- 실제 수확일 (NULL = 재배 중)
    yield_g      REAL                              -- 실제 수확량
);
CREATE TABLE IF NOT EXISTS sensor_readings (      -- 챔버 환경 센서 이력
    ts     TEXT NOT NULL,
    metric TEXT NOT NULL,                          -- temp_c / humidity
    value  REAL NOT NULL,
    PRIMARY KEY (ts, metric)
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
CREATE TABLE IF NOT EXISTS anomalies (            -- 환경 이상 감지 이력 (SPC)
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
    if db_path.exists():
        db_path.unlink()
