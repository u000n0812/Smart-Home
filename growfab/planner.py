"""파종 계획 수립 — 수요 기반 역산 스케줄링(MPS) + Capa 제약.

문제 정의 (반도체 양산 계획과 동일한 구조):
- 수요   : "수요일에 무순 90g" 같은 주간 수확 주문 (납기 + 수량)
- 역산   : 납기 - 품종 리드타임 = 파종일 (backward scheduling)
- Capa   : 트레이 슬롯 4개 — 같은 기간에 물릴 수 있는 Lot 수의 한계
- 조정   : 이상적 파종일에 트레이가 없으면 조기/지연 파종을 탐색하고,
           납기 지연이 불가피하면 지연일수를 계획 단계에서 가시화

산출물: Lot 단위 파종 계획 (트레이 배정, 파종/수확 예정일, 납기 준수 여부)
"""

import math
from dataclasses import dataclass
from datetime import date, timedelta

from .config import TRAY_SLOTS, VARIETIES, WEEKLY_DEMAND

MAX_EARLY_DAYS = 2   # 납기보다 일찍 수확(냉장 보관)을 허용하는 한도
MAX_LATE_DAYS = 7    # 지연 파종 탐색 한도


@dataclass
class Order:
    due: date
    variety: str
    qty_g: float


@dataclass
class PlannedLot:
    lot_id: str
    variety: str
    tray: int
    sow_date: date
    harvest_date: date
    due_date: date
    delay_days: int      # 양수 = 납기 지연


class TrayCalendar:
    """트레이별 점유 일자를 관리하는 Capa 캘린더."""

    def __init__(self) -> None:
        self._busy: dict[int, set[date]] = {t: set() for t in range(1, TRAY_SLOTS + 1)}

    def find_free(self, sow: date, days: int) -> int | None:
        """[sow, sow+days) 기간이 비어 있는 트레이 번호 (없으면 None)."""
        span = {sow + timedelta(days=i) for i in range(days)}
        for tray, busy in self._busy.items():
            if not busy & span:
                return tray
        return None

    def book(self, tray: int, sow: date, days: int) -> None:
        self._busy[tray] |= {sow + timedelta(days=i) for i in range(days)}

    def occupied_on(self, d: date) -> int:
        return sum(1 for busy in self._busy.values() if d in busy)


def weekly_orders(week_monday: date) -> list[Order]:
    """주간 수요 계획(WEEKLY_DEMAND)을 해당 주의 주문 목록으로 전개한다."""
    return [Order(week_monday + timedelta(days=wd), var, qty)
            for wd, var, qty in WEEKLY_DEMAND]


def plan(orders: list[Order], calendar: TrayCalendar | None = None,
         not_before: date | None = None) -> list[PlannedLot]:
    """주문 목록을 받아 트레이 Capa 안에서 파종 계획을 수립한다.

    calendar에 기존 재배 중인 Lot의 점유를 미리 등록해 두면
    잔여 Capa 안에서만 신규 Lot을 배치한다 (재계획/롤링 플랜).
    """
    calendar = calendar or TrayCalendar()
    planned: list[PlannedLot] = []
    seq: dict[str, int] = {}

    for order in sorted(orders, key=lambda o: o.due):
        v = VARIETIES[order.variety]
        n_trays = math.ceil(order.qty_g / v.expected_yield_g)

        for _ in range(n_trays):
            ideal_sow = order.due - timedelta(days=v.lead_time_days)
            best: tuple[int, int, date, int] | None = None  # (|shift|, delay, sow, tray)

            # 이상적 파종일부터 조기(-)/지연(+) 순으로 빈 트레이 탐색
            for shift in sorted(range(-MAX_EARLY_DAYS, MAX_LATE_DAYS + 1), key=abs):
                sow = ideal_sow + timedelta(days=shift)
                if not_before and sow < not_before:
                    continue
                tray = calendar.find_free(sow, v.lead_time_days)
                if tray is None:
                    continue
                delay = max(shift, 0)
                cand = (abs(shift), delay, sow, tray)
                if best is None or cand[:2] < best[:2]:
                    best = cand
                if shift == 0:
                    break  # 이상적 슬롯 확보 — 더 볼 필요 없음

            if best is None:
                continue  # 탐색 한도 내 배치 불가 — Capa 부족 (호출부에서 식별)
            _, delay, sow, tray = best
            calendar.book(tray, sow, v.lead_time_days)
            key = sow.strftime("%y%m%d")
            seq[key] = seq.get(key, 0) + 1
            planned.append(PlannedLot(
                lot_id=f"L{key}-{seq[key]}",
                variety=order.variety,
                tray=tray,
                sow_date=sow,
                harvest_date=sow + timedelta(days=v.lead_time_days),
                due_date=order.due,
                delay_days=delay,
            ))
    return planned
