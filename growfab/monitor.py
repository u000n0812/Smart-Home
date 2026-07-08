"""재배 챔버 환경 SPC 모니터링 — Risk/Issue 관리.

온도·습도를 시각대별(hour-of-day) 3σ 관리도로 감시한다.
발아·생육 환경의 이상(히터 고장, 가습 급수 소진 등)은 수율 저하로
직결되므로, 반도체 라인의 FDC/SPC처럼 이탈을 조기에 검출해 알람을 남긴다.

실물 센서(DHT22) 수집 훅도 이 모듈에 둔다 — 시뮬레이션과 실측이
같은 테이블(sensor_readings)을 쓰므로 상위 로직은 동일하게 동작한다.
"""

import math
from dataclasses import dataclass
from datetime import datetime

from . import db

Z_WARNING = 3.0
Z_CRITICAL = 4.5

METRIC_NAMES = {"temp_c": "챔버 온도", "humidity": "챔버 습도"}


@dataclass
class Anomaly:
    ts: str
    metric: str
    value: float
    zscore: float
    severity: str
    note: str


def detect() -> list[Anomaly]:
    """전체 센서 이력을 시각대별 관리도로 검사하고 결과를 DB에 적재한다."""
    conn = db.connect()
    rows = conn.execute(
        "SELECT ts, metric, value FROM sensor_readings ORDER BY ts").fetchall()

    groups: dict[tuple[str, int], list[float]] = {}
    for r in rows:
        hour = datetime.fromisoformat(r["ts"]).hour
        groups.setdefault((r["metric"], hour), []).append(r["value"])

    stats: dict[tuple[str, int], tuple[float, float]] = {}
    for key, values in groups.items():
        n = len(values)
        mean = sum(values) / n
        std = math.sqrt(sum((v - mean) ** 2 for v in values) / max(n - 1, 1))
        stats[key] = (mean, max(std, 1e-6))

    found: list[Anomaly] = []
    for r in rows:
        hour = datetime.fromisoformat(r["ts"]).hour
        mean, std = stats[(r["metric"], hour)]
        z = (r["value"] - mean) / std
        if abs(z) < Z_WARNING:
            continue
        severity = "critical" if abs(z) >= Z_CRITICAL else "warning"
        note = (f"{METRIC_NAMES[r['metric']]} {r['value']:g} — "
                f"동시간대 평균 {mean:.1f} 대비 {z:+.1f}σ")
        found.append(Anomaly(r["ts"], r["metric"], r["value"],
                             round(z, 2), severity, note))

    conn.execute("DELETE FROM anomalies")
    conn.executemany(
        "INSERT OR REPLACE INTO anomalies VALUES (?,?,?,?,?,?)",
        [(a.ts, a.metric, a.value, a.zscore, a.severity, a.note) for a in found])
    conn.commit()
    conn.close()
    return found


def collect_once() -> dict[str, float]:
    """DHT22 센서를 1회 읽어 적재한다 (라즈베리파이 실운영용).

    라이브러리/장비가 없으면 빈 dict를 반환하므로 어디서든 안전하게 호출 가능.
    cron 예: 0 * * * * python main.py collect
    """
    try:
        import adafruit_dht  # type: ignore
        import board  # type: ignore
        sensor = adafruit_dht.DHT22(board.D4)
        readings = {"temp_c": float(sensor.temperature),
                    "humidity": float(sensor.humidity)}
    except Exception:
        return {}

    ts = datetime.now().replace(minute=0, second=0, microsecond=0).isoformat()
    conn = db.connect()
    for metric, value in readings.items():
        conn.execute("INSERT OR REPLACE INTO sensor_readings VALUES (?,?,?)",
                     (ts, metric, round(value, 2)))
    conn.commit()
    conn.close()
    return readings
