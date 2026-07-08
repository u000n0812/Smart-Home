"""운영 KPI 집계 — 생산성 지표 수립/분석 관리에 대응.

대시보드 상단 스탯 타일에 올라가는 지표를 한곳에서 계산한다.
"""

from dataclasses import dataclass

from . import db
from .config import APPLIANCES, PEAK_LIMIT_KW
from .inventory import ItemStatus
from .scheduler import ScheduleResult


@dataclass
class Kpis:
    plan_cost: float        # 내일 계획 전기료 (원)
    baseline_cost: float    # 관성 운전 시 전기료 (원)
    saving_pct: float       # 절감률 (%)
    peak_util_pct: float    # 피크 부하율 = 최대 동시부하 / 계약전력 (%)
    utilization_pct: float  # 설비 가동률 = 가동시간 / 허용시간 (%)
    order_items: int        # 발주 필요 품목 수
    urgent_items: int       # 리드타임 내 결품 위험 품목 수
    anomaly_count: int      # 최근 30일 이상 감지 건수
    critical_anomalies: int


def compute(schedule: ScheduleResult, items: list[ItemStatus]) -> Kpis:
    conn = db.connect()
    anomalies = conn.execute(
        "SELECT severity, COUNT(*) AS n FROM anomalies GROUP BY severity"
    ).fetchall()
    conn.close()
    by_sev = {r["severity"]: r["n"] for r in anomalies}

    saving = schedule.baseline_cost - schedule.total_cost
    window_hours = sum(a.window[1] - a.window[0] for a in APPLIANCES.values())
    run_hours = sum(j.duration_h for j in schedule.jobs)

    return Kpis(
        plan_cost=schedule.total_cost,
        baseline_cost=schedule.baseline_cost,
        saving_pct=round(saving / schedule.baseline_cost * 100, 1)
        if schedule.baseline_cost else 0.0,
        peak_util_pct=round(schedule.peak_kw / PEAK_LIMIT_KW * 100, 1),
        utilization_pct=round(run_hours / window_hours * 100, 1),
        order_items=sum(1 for s in items if s.order_now),
        urgent_items=sum(1 for s in items if s.stockout_risk),
        anomaly_count=sum(by_sev.values()),
        critical_anomalies=by_sev.get("critical", 0),
    )
