"""운영 KPI 집계 — 생산성 지표 수립/분석 관리에 대응.

- 납기 준수율(OTD), 수율 달성률, 생산원가(원/100g) vs 시중가,
  Capa 가동률, 자재 발주 현황, 환경 이상 건수
"""

from dataclasses import dataclass
from datetime import date, timedelta

from . import db, lots
from .config import (ELEC_PRICE_PER_KWH, LED_POWER_W, MATERIALS, TRAY_SLOTS,
                     VARIETIES, WATER_PRICE_PER_L, bom_for)
from .mrp import MrpLine
from .planner import PlannedLot

CAPA_WINDOW_DAYS = 28


@dataclass
class Kpis:
    week_harvest_g: float     # 향후 7일 수확 계획량
    otd_pct: float            # 납기 준수율
    yield_ach_pct: float      # 평균 수율 달성률 (실적/표준)
    cost_per_100g: float      # 평균 생산원가 (원/100g)
    market_saving_pct: float  # 시중가 대비 절감률
    capa_util_pct: float      # 최근 28일 트레이 가동률
    order_items: int          # 발주 필요 자재 수
    urgent_items: int         # 발주 기한 임박/경과 자재 수
    anomaly_count: int
    critical_anomalies: int


def lot_cost(variety_key: str) -> float:
    """Lot(트레이 1판) 1개의 생산원가: 자재 + 물 + 전기(챔버 공용 배분)."""
    v = VARIETIES[variety_key]
    material = sum(qty * MATERIALS[item].pack_price / MATERIALS[item].pack_size
                   for item, qty in bom_for(variety_key).items())
    water_l = v.lead_time_days * v.waterings_per_day * v.water_ml / 1000
    elec_kwh_per_day = LED_POWER_W * v.photoperiod_h / 1000
    elec = v.lead_time_days * elec_kwh_per_day * ELEC_PRICE_PER_KWH / TRAY_SLOTS
    return material + water_l * WATER_PRICE_PER_L + elec


def compute(planned_next: list[PlannedLot], mrp_lines: list[MrpLine],
            today: date | None = None) -> Kpis:
    today = today or date.today()
    harvested = lots.harvested()
    active = lots.active(today)

    otd = (sum(1 for h in harvested if h["harvest_date"] <= h["due_date"])
           / len(harvested) * 100) if harvested else 100.0
    ach = (sum(h["yield_g"] / VARIETIES[h["variety"]].expected_yield_g
               for h in harvested) / len(harvested) * 100) if harvested else 0.0

    total_cost = sum(lot_cost(h["variety"]) for h in harvested)
    total_yield = sum(h["yield_g"] for h in harvested)
    cost100 = total_cost / total_yield * 100 if total_yield else 0.0
    market100 = (sum(VARIETIES[h["variety"]].market_price_100g * h["yield_g"]
                     for h in harvested) / total_yield) if total_yield else 0.0

    # Capa 가동률: 최근 28일 동안 Lot이 점유한 트레이-일 / 총 트레이-일
    window_start = today - timedelta(days=CAPA_WINDOW_DAYS)
    conn = db.connect()
    rows = conn.execute("SELECT sow_date, plan_harvest FROM lots").fetchall()
    anomalies = {r["severity"]: r["n"] for r in conn.execute(
        "SELECT severity, COUNT(*) AS n FROM anomalies GROUP BY severity")}
    conn.close()
    occupied = 0
    for r in rows:
        sow = date.fromisoformat(r["sow_date"])
        end = date.fromisoformat(r["plan_harvest"])
        overlap_start = max(sow, window_start)
        overlap_end = min(end, today)
        occupied += max((overlap_end - overlap_start).days, 0)
    capa_util = occupied / (CAPA_WINDOW_DAYS * TRAY_SLOTS) * 100

    week_end = today + timedelta(days=7)
    week_g = sum(VARIETIES[l.variety].expected_yield_g for l in active
                 if today <= l.plan_harvest < week_end)
    week_g += sum(VARIETIES[p.variety].expected_yield_g for p in planned_next
                  if today <= p.harvest_date < week_end)

    return Kpis(
        week_harvest_g=round(week_g),
        otd_pct=round(otd, 1),
        yield_ach_pct=round(ach, 1),
        cost_per_100g=round(cost100),
        market_saving_pct=round((1 - cost100 / market100) * 100, 1) if market100 else 0.0,
        capa_util_pct=round(capa_util, 1),
        order_items=sum(1 for l in mrp_lines if l.order_packs > 0),
        urgent_items=sum(1 for l in mrp_lines if l.urgent),
        anomaly_count=sum(anomalies.values()),
        critical_anomalies=anomalies.get("critical", 0),
    )
