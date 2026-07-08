"""자재 소요량 전개(MRP) — 파종 계획에서 자재 수급 계획으로.

파종 계획(계획 Lot)을 품종별 BOM으로 전개해 향후 소요량을 계산하고,
현재고·안전재고와 비교해 순소요량(net requirement)을 산출한 뒤,
자재 리드타임을 역산한 발주 기한과 함께 구매요청(PR)을 생성한다.

반도체 자재관리의 "수급 계획 수립 → PR → 조달 Risk 관리" 흐름과 동일하다.
"""

import math
from dataclasses import dataclass
from datetime import date, timedelta

from . import db
from .config import MATERIALS, SAFETY_TRAYS, VARIETIES, bom_for
from .planner import PlannedLot


@dataclass
class MrpLine:
    item: str
    name: str
    unit: str
    gross: float          # 계획 소요량 (기간 내)
    safety: float         # 안전재고
    stock: float          # 현재고
    net: float            # 순소요량
    order_packs: int      # 발주량 (팩)
    order_amount: int     # 발주 금액 (원)
    first_need: date | None   # 최초 소요일 (파종일)
    order_by: date | None     # 발주 기한 (소요일 - 자재 리드타임)
    urgent: bool          # 발주 기한 임박/경과


def current_stock() -> dict[str, float]:
    conn = db.connect()
    rows = conn.execute("SELECT item, qty FROM stock").fetchall()
    conn.close()
    return {r["item"]: r["qty"] for r in rows}


def _safety_qty(item: str) -> float:
    """안전재고: 트레이 SAFETY_TRAYS판 분량의 해당 자재."""
    if item == "medium_sheet":
        return float(SAFETY_TRAYS)
    variety = item.removeprefix("seed_")
    if variety in VARIETIES:
        return VARIETIES[variety].seed_g_per_tray * SAFETY_TRAYS
    return 0.0


def run(planned: list[PlannedLot], today: date) -> list[MrpLine]:
    """계획 Lot 목록에 대해 자재 소요를 전개하고 PR 대상을 판정한다."""
    gross: dict[str, float] = {}
    first_need: dict[str, date] = {}
    for lot in planned:
        for item, qty in bom_for(lot.variety).items():
            gross[item] = gross.get(item, 0) + qty
            if item not in first_need or lot.sow_date < first_need[item]:
                first_need[item] = lot.sow_date

    stock = current_stock()
    lines: list[MrpLine] = []
    for key, mat in MATERIALS.items():
        g = gross.get(key, 0.0)
        safety = _safety_qty(key)
        cur = stock.get(key, 0.0)
        net = max(0.0, g + safety - cur)
        packs = math.ceil(net / mat.pack_size) if net > 0 else 0
        need = first_need.get(key)
        order_by = (need - timedelta(days=mat.lead_time_days)) if need and packs else None
        lines.append(MrpLine(
            item=key, name=mat.name, unit=mat.unit,
            gross=round(g, 1), safety=round(safety, 1), stock=round(cur, 1),
            net=round(net, 1), order_packs=packs,
            order_amount=packs * mat.pack_price,
            first_need=need, order_by=order_by,
            urgent=bool(order_by and order_by <= today),
        ))
    # 발주 필요 → 소요 임박 순으로 정렬
    return sorted(lines, key=lambda l: (l.order_packs == 0,
                                        l.order_by or date.max))
