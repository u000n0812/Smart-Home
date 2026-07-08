"""가전 가동 스케줄러 — 가정판 생산계획 수립.

문제 정의 (FAB 스케줄링과 동일한 구조):
- Job   : 내일 가동해야 하는 가전 1회 가동 (= 1 Lot)
- 제약  : ① 가동 허용 시간대(소음 등 생활 제약 = 장비 가용 시간)
          ② 계약전력 한계(동시 부하 합계 = Capa 제약)
          ③ 선행 공정(세탁 → 건조 = 공정 순서 제약)
- 목적  : 시간대별 전력 단가(TOU) 기준 총 전기료 최소화 (= 원가 절감)

해법: 에너지 소비가 큰 Job부터, 제약을 만족하는 시작 시각 중 비용이
가장 낮은 슬롯에 배치하는 그리디 휴리스틱. 규모가 작아(가전 수 ≤ 10)
전역 최적과의 차이가 무시할 수준이며, 라즈베리파이에서도 즉시 돈다.
"""

from dataclasses import dataclass

from . import config
from .config import APPLIANCES, BASE_LOAD_KW, BASELINE_START, PEAK_LIMIT_KW


@dataclass
class ScheduledJob:
    appliance: str      # 가전 key
    start_hour: int
    duration_h: int
    power_kw: float
    cost_won: float     # 해당 배치의 전기료
    band: str           # 시작 시각의 부하 구간명


@dataclass
class ScheduleResult:
    jobs: list[ScheduledJob]
    hourly_load: list[float]   # 24시간 부하 프로파일 (기저 포함, kW)
    total_cost: float          # 스케줄 전기료 (기저 제외, 원)
    baseline_cost: float       # 관성 운전(저녁 몰아 돌리기) 전기료
    peak_kw: float             # 최대 동시 부하
    infeasible: list[str]      # 제약 위반으로 배치 못한 Job


def _run_cost(power_kw: float, start: int, duration: int) -> float:
    return sum(power_kw * config.rate_at((start + i) % 24) for i in range(duration))


def plan_day(job_keys: list[str] | None = None) -> ScheduleResult:
    """내일 가동할 가전 목록을 받아 최적 시작 시각을 배정한다.

    job_keys를 생략하면 매일 1회씩 도는 표준 Job Set(전 가전)을 사용한다.
    """
    job_keys = job_keys or list(APPLIANCES)
    load = [BASE_LOAD_KW] * 24
    scheduled: dict[str, ScheduledJob] = {}
    infeasible: list[str] = []

    # 에너지 소비가 큰 Job부터 배치하되, 선행 공정이 있는 Job은 뒤로 미룬다.
    order = sorted(job_keys,
                   key=lambda k: (APPLIANCES[k].after is not None,
                                  -APPLIANCES[k].power_kw * APPLIANCES[k].duration_h))

    for key in order:
        app = APPLIANCES[key]
        w_start, w_end = app.window
        earliest = w_start
        if app.after:
            prev = scheduled.get(app.after)
            if prev:  # 선행 공정 종료 이후에만 시작 가능
                earliest = max(earliest, prev.start_hour + prev.duration_h)

        best: tuple[float, int] | None = None
        for start in range(earliest, w_end - app.duration_h + 1):
            hours = [(start + i) % 24 for i in range(app.duration_h)]
            if any(load[h] + app.power_kw > PEAK_LIMIT_KW for h in hours):
                continue  # Capa(계약전력) 초과
            cost = _run_cost(app.power_kw, start, app.duration_h)
            if best is None or cost < best[0]:
                best = (cost, start)

        if best is None:
            infeasible.append(key)
            continue
        cost, start = best
        for i in range(app.duration_h):
            load[(start + i) % 24] += app.power_kw
        scheduled[key] = ScheduledJob(key, start, app.duration_h,
                                      app.power_kw, cost, config.band_at(start))

    baseline = sum(
        _run_cost(APPLIANCES[k].power_kw, BASELINE_START[k], APPLIANCES[k].duration_h)
        for k in job_keys)
    return ScheduleResult(
        jobs=sorted(scheduled.values(), key=lambda j: j.start_hour),
        hourly_load=[round(v, 3) for v in load],
        total_cost=round(sum(j.cost_won for j in scheduled.values()), 1),
        baseline_cost=round(baseline, 1),
        peak_kw=round(max(load), 3),
        infeasible=infeasible,
    )
