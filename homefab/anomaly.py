"""센서 이상 감지 — 가정판 Risk/Issue 관리 (SPC).

반도체 라인의 FDC/SPC가 하는 일과 동일하게, 각 센서 지표를
'같은 시각대의 과거 분포'와 비교해 3σ를 벗어나는 관측치를 검출한다.
(온습도·전력은 하루 주기성이 강하므로, 전체 평균이 아니라
 시각대별(hour-of-day) 관리도를 쓰는 것이 오탐을 크게 줄인다.)

검출 결과는 anomalies 테이블에 적재되어 대시보드의 알람 목록과
센서 차트의 마커로 표시된다.
"""

import math
from dataclasses import dataclass
from datetime import datetime

from . import db

Z_WARNING = 3.0    # 3σ 초과 → 경고
Z_CRITICAL = 4.5   # 4.5σ 초과 → 심각 (즉시 조치)

METRIC_NAMES = {"temp_c": "실내 온도", "humidity": "실내 습도", "power_kw": "소비 전력"}


@dataclass
class Anomaly:
    ts: str
    metric: str
    value: float
    zscore: float
    severity: str   # warning / critical
    note: str


def detect() -> list[Anomaly]:
    """전체 센서 이력을 시각대별 관리도로 검사하고 결과를 DB에 적재한다."""
    conn = db.connect()
    rows = conn.execute(
        "SELECT ts, metric, value FROM sensor_readings ORDER BY ts").fetchall()

    # (metric, hour-of-day)별 분포 수집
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
