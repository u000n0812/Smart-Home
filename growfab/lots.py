"""Lot 진도 관리 — 재배 중인 Lot의 공정 단계와 지연 여부를 추적한다.

반도체의 Lot 진도 관리(공정 단계별 위치, 계획 대비 지연)를 그대로 축소:
파종 → 발아 → 생육 → 수확 임박의 단계를 경과 일수로 판정하고,
계획 수확일과 납기를 비교해 지연 리스크를 표시한다.
"""

from dataclasses import dataclass
from datetime import date

from . import db
from .config import VARIETIES


@dataclass
class LotProgress:
    lot_id: str
    variety: str
    variety_name: str
    tray: int
    sow_date: date
    plan_harvest: date
    due_date: date
    day: int          # 경과 일수 (D+n)
    lead_time: int
    stage: str        # 공정 단계
    progress_pct: int
    late: bool        # 계획 수확일 > 납기


def stage_of(variety_key: str, day: int) -> str:
    v = VARIETIES[variety_key]
    if day <= 0:
        return "파종"
    if day <= v.germinate_days:
        return "발아"
    if day < v.lead_time_days - 1:
        return "생육"
    return "수확 임박"


def active(today: date | None = None) -> list[LotProgress]:
    """재배 중인(미수확) Lot의 진도 현황."""
    today = today or date.today()
    conn = db.connect()
    rows = conn.execute(
        "SELECT * FROM lots WHERE harvest_date IS NULL ORDER BY tray").fetchall()
    conn.close()

    result = []
    for r in rows:
        v = VARIETIES[r["variety"]]
        sow = date.fromisoformat(r["sow_date"])
        plan = date.fromisoformat(r["plan_harvest"])
        due = date.fromisoformat(r["due_date"])
        day = (today - sow).days
        result.append(LotProgress(
            lot_id=r["id"], variety=r["variety"], variety_name=v.name,
            tray=r["tray"], sow_date=sow, plan_harvest=plan, due_date=due,
            day=day, lead_time=v.lead_time_days,
            stage=stage_of(r["variety"], day),
            progress_pct=min(round(day / v.lead_time_days * 100), 100),
            late=plan > due,
        ))
    return result


def harvested() -> list[dict]:
    """수확 완료 Lot 실적 (수율 분석용)."""
    conn = db.connect()
    rows = conn.execute(
        "SELECT * FROM lots WHERE yield_g IS NOT NULL ORDER BY harvest_date"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]
