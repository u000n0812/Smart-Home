"""자재(생활 소모품) 수급 관리 — 가정판 자재관리.

수불 실적으로부터 품목별 일평균 사용량과 변동성을 산출하고,

- 발주점 ROP = 평균수요 × 리드타임 + z·σ·√리드타임  (안전재고 포함)
- 경제적 주문량 EOQ = √(2DS / H)                     (포장 단위로 올림)

을 계산해, 현재고가 ROP 아래로 내려간 품목의 구매요청(PR) 리스트를
자동 생성한다. FAB 자재관리의 수급 계획 수립 / PR / 조달 Risk 관리에
대응한다.
"""

import math
from dataclasses import dataclass

from . import config, db
from .config import CONSUMABLES, SAFETY_Z


@dataclass
class ItemStatus:
    key: str
    name: str
    unit: str
    stock: float             # 현재고
    daily_use: float         # 일평균 사용량
    days_of_supply: float    # 재고 소진까지 남은 일수
    rop: float               # 발주점 (수량)
    rop_days: float          # 발주점을 일수로 환산 (리드타임 + 안전재고 일수)
    eoq_packs: int           # 권장 발주량 (팩 단위)
    order_now: bool          # PR 발행 대상 여부
    stockout_risk: bool      # 리드타임 내 결품 예상 (긴급)


def analyze() -> list[ItemStatus]:
    conn = db.connect()
    rows = conn.execute(
        "SELECT item, date, SUM(qty) AS qty FROM consumption_log "
        "GROUP BY item, date").fetchall()
    stock = {r["item"]: r["qty"] for r in conn.execute("SELECT * FROM stock")}
    n_days = conn.execute(
        "SELECT COUNT(DISTINCT date) FROM consumption_log").fetchone()[0] or 1
    conn.close()

    daily: dict[str, list[float]] = {}
    for r in rows:
        daily.setdefault(r["item"], []).append(r["qty"])

    result = []
    for key, spec in CONSUMABLES.items():
        uses = daily.get(key, [])
        # 사용이 없던 날도 수요 0으로 집계해 평균/표준편차를 구한다
        series = uses + [0.0] * (n_days - len(uses))
        mean = sum(series) / n_days
        var = sum((x - mean) ** 2 for x in series) / max(n_days - 1, 1)
        std = math.sqrt(var)

        lt = spec.lead_time_days
        safety = SAFETY_Z * std * math.sqrt(lt)
        rop = mean * lt + safety

        annual_demand = mean * 365
        unit_price = spec.pack_price / spec.pack_size
        holding = unit_price * spec.holding_rate
        eoq_units = (math.sqrt(2 * annual_demand * spec.order_cost / holding)
                     if annual_demand > 0 and holding > 0 else spec.pack_size)
        eoq_packs = max(1, math.ceil(eoq_units / spec.pack_size))

        cur = stock.get(key, 0.0)
        dos = cur / mean if mean > 0 else float("inf")
        result.append(ItemStatus(
            key=key, name=spec.name, unit=spec.unit,
            stock=round(cur, 1), daily_use=round(mean, 2),
            days_of_supply=round(dos, 1),
            rop=round(rop, 1),
            rop_days=round(rop / mean, 1) if mean > 0 else float(lt),
            eoq_packs=eoq_packs,
            order_now=cur <= rop,
            stockout_risk=dos <= lt,
        ))
    # 위험한 품목이 위로 오도록 정렬
    return sorted(result, key=lambda s: s.days_of_supply)


def purchase_requests(statuses: list[ItemStatus] | None = None) -> list[dict]:
    """PR(구매요청) 리스트: 발주 대상 품목과 권장 수량/금액."""
    statuses = statuses or analyze()
    prs = []
    for s in statuses:
        if not s.order_now:
            continue
        spec = CONSUMABLES[s.key]
        prs.append({
            "품목": s.name,
            "현재고": f"{s.stock:g} {s.unit}",
            "발주점": f"{s.rop:g} {s.unit}",
            "권장 발주량": f"{s.eoq_packs}팩 ({s.eoq_packs * spec.pack_size:g} {s.unit})",
            "발주 금액": s.eoq_packs * spec.pack_price,
            "리드타임": f"{spec.lead_time_days}일",
            "긴급": s.stockout_risk,
        })
    return prs
