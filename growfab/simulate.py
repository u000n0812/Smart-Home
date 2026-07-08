"""6주 운영 시뮬레이션 — 실물 재배 전에 전체 시스템을 검증하는 가상 라인.

수요 계획 → 파종 계획 → Lot 실행(파종/수확) → 자재 수불 → 환경 센서
이력까지 실제 운영과 동일한 데이터 흐름을 생성해 DB에 적재한다.

의도적으로 주입하는 이상 이벤트 2건:
- 히터 전원 이탈(야간 저온) → SPC 검출 대상 + 당시 생육 중이던 Lot의
  수율 저하로 연결 (환경 이상 ↔ 수율의 인과를 데이터로 재현)
- 가습기 물통 소진(습도 급락) → SPC 검출 대상

시뮬레이션과 실측이 같은 스키마를 쓰므로, 실물 전환 시 이 모듈만
사용하지 않으면 된다.
"""

import math
import random
from datetime import date, datetime, timedelta

from . import db
from .config import INITIAL_STOCK, VARIETIES, bom_for
from .planner import TrayCalendar, plan, weekly_orders

RNG_SEED = 7
SIM_DAYS = 42

# 이상 이벤트 (오늘 기준 상대 일자)
COLD_EVENT_OFFSETS = (-15, -14)   # D-15 22시 ~ D-14 05시: 히터 전원 이탈
COLD_HOURS = {(-15, h) for h in (22, 23)} | {(-14, h) for h in range(0, 6)}
DRY_EVENT = (-6, range(13, 17))   # D-6 13~16시: 가습기 물통 소진
COLD_YIELD_PENALTY = 0.74


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def run(today: date | None = None) -> None:
    rng = random.Random(RNG_SEED)
    today = today or date.today()
    start = today - timedelta(days=SIM_DAYS)

    db.reset()
    conn = db.connect()
    stock = dict(INITIAL_STOCK)

    # --- 1) 시뮬레이션 기간 전체의 수요 → 파종 계획 ------------------------
    # 첫 주 수요는 이상적 파종일이 시뮬레이션 시작 이전이므로 제외 (램프업)
    orders = []
    w = _monday(start) + timedelta(days=7)
    while w <= today:
        orders.extend(weekly_orders(w))
        w += timedelta(days=7)
    planned = plan(orders, TrayCalendar(), not_before=start)

    # --- 2) 계획 실행: 파종(자재 불출) → 수확(수율 실적) -------------------
    cold_days = {today + timedelta(days=o) for o in COLD_EVENT_OFFSETS}
    for lot in planned:
        if lot.sow_date > today:
            continue  # 미래 계획은 리포트 시점에 롤링 재수립
        for item, qty in bom_for(lot.variety).items():
            stock[item] = stock.get(item, 0) - qty
            conn.execute("INSERT INTO consumption_log VALUES (?,?,?)",
                         (lot.sow_date.isoformat(), item, qty))
        harvest_date = yield_g = None
        if lot.harvest_date <= today:
            v = VARIETIES[lot.variety]
            grow_window = {lot.sow_date + timedelta(days=i)
                           for i in range(v.lead_time_days)}
            factor = rng.gauss(1.0, 0.06)
            if grow_window & cold_days:
                factor *= COLD_YIELD_PENALTY  # 저온 이벤트 → 생장 저하
            harvest_date = lot.harvest_date.isoformat()
            yield_g = round(v.expected_yield_g * factor, 1)
        conn.execute(
            "INSERT INTO lots VALUES (?,?,?,?,?,?,?,?)",
            (lot.lot_id, lot.variety, lot.tray, lot.sow_date.isoformat(),
             lot.harvest_date.isoformat(), lot.due_date.isoformat(),
             harvest_date, yield_g))

    # --- 3) 챔버 환경 센서 이력 (시간 단위) --------------------------------
    for day_off in range(-SIM_DAYS, 1):
        d = today + timedelta(days=day_off)
        for hour in range(24):
            if day_off == 0 and hour > 12:
                break  # 오늘은 정오까지 수집된 상태로 재현
            ts = datetime(d.year, d.month, d.day, hour).isoformat()
            diurnal = math.sin((hour - 9) / 24 * 2 * math.pi)
            temp = 21.0 + 1.2 * diurnal + rng.gauss(0, 0.45)
            hum = 65.0 + 4.0 * diurnal + rng.gauss(0, 1.4)
            if (day_off, hour) in COLD_HOURS:
                temp -= 5.5
            if day_off == DRY_EVENT[0] and hour in DRY_EVENT[1]:
                hum -= 22.0
            conn.execute("INSERT OR REPLACE INTO sensor_readings VALUES (?,?,?)",
                         (ts, "temp_c", round(temp, 2)))
            conn.execute("INSERT OR REPLACE INTO sensor_readings VALUES (?,?,?)",
                         (ts, "humidity", round(hum, 2)))

    # --- 4) 기말 재고 -------------------------------------------------------
    for item, qty in stock.items():
        conn.execute("INSERT OR REPLACE INTO stock VALUES (?,?)",
                     (item, round(qty, 2)))
    conn.commit()
    conn.close()
