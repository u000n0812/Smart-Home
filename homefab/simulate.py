"""30일치 가상 운영 데이터 생성기.

실제 센서(라즈베리파이 + DHT22, 스마트플러그)가 없어도 전체 파이프라인을
검증할 수 있도록, 다음을 시뮬레이션해 DB에 적재한다.

- 시간 단위 온도/습도/전력 센서값 (일 주기 패턴 + 노이즈)
- 가전 가동 실적 (주간 가동 횟수 기반 확률 발생)
- 가동 실적에 연동된 자재 소모 (BOM 전개)
- 의도적으로 주입한 이상치 3건 → 이상 감지 모듈의 검출 대상

FAB 관점: 양산 라인의 FDC 센서 로그 / 설비 가동 실적 / 자재 수불 데이터를
축소한 형태다.
"""

import math
import random
from datetime import date, datetime, timedelta

from . import config, db

RNG_SEED = 42

# 주입 이상치: (경과일, 시각, metric, 추가량, 원인 메모)
INJECTED_ANOMALIES = [
    (11, 4, "power_kw", +0.95, "냉장고 컴프레서 과부하(도어 밀폐 불량)"),
    (19, 3, "humidity", +34.0, "욕실 배관 누수 의심"),
    (26, 14, "temp_c", +7.5, "직사광선에 의한 센서 오지시"),
]


def _sensor_value(metric: str, day_idx: int, hour: int, rng: random.Random) -> float:
    """일 주기(사인파) + 노이즈로 구성한 센서 기저값."""
    if metric == "temp_c":
        return 24.5 + 2.5 * math.sin((hour - 14) / 24 * 2 * math.pi) + rng.gauss(0, 0.3)
    if metric == "humidity":
        return 52 + 8 * math.sin((hour - 4) / 24 * 2 * math.pi) + rng.gauss(0, 1.5)
    if metric == "power_kw":
        # 기저 부하 + 아침/저녁 생활 부하
        base = config.BASE_LOAD_KW + rng.gauss(0, 0.01)
        if 7 <= hour <= 9 or 18 <= hour <= 22:
            base += 0.25 + rng.gauss(0, 0.05)
        return max(base, 0.05)
    raise ValueError(metric)


def run(days: int = 30, end: date | None = None) -> None:
    """오늘 기준 과거 `days`일의 운영 데이터를 생성해 DB에 적재한다."""
    rng = random.Random(RNG_SEED)
    end = end or date.today()
    start = end - timedelta(days=days)

    db.reset()
    conn = db.connect()
    stock = dict(config.INITIAL_STOCK)

    for day_idx in range(days):
        d = start + timedelta(days=day_idx)

        # --- 1) 가전 가동 실적: 주간 횟수를 일 확률로 환산해 발생시킨다 ----
        runs_today: list[tuple[str, int]] = []
        for key, per_week in config.WEEKLY_CYCLES.items():
            if rng.random() < per_week / 7:
                app = config.APPLIANCES[key]
                start_h = config.BASELINE_START[key] + rng.choice([-1, 0, 0, 1])
                start_h = min(max(start_h, app.window[0]),
                              max(app.window[0], app.window[1] - app.duration_h))
                runs_today.append((key, start_h))

        for key, start_h in runs_today:
            app = config.APPLIANCES[key]
            energy = app.power_kw * app.duration_h
            cost = sum(app.power_kw * config.rate_at((start_h + i) % 24)
                       for i in range(app.duration_h))
            conn.execute(
                "INSERT INTO appliance_runs VALUES (?,?,?,?,?,?)",
                (d.isoformat(), key, start_h, app.duration_h, energy, cost),
            )
            # BOM 전개 → 자재 소모 기록
            for item, qty in config.BOM.get(key, {}).items():
                stock[item] = stock.get(item, 0) - qty
                conn.execute("INSERT INTO consumption_log VALUES (?,?,?)",
                             (d.isoformat(), item, qty))

        # 시간 경과형 자재 (정수기 필터 등)
        for item, per_day in config.TIME_BASED_USAGE.items():
            stock[item] = stock.get(item, 0) - per_day
            conn.execute("INSERT INTO consumption_log VALUES (?,?,?)",
                         (d.isoformat(), item, per_day))

        # --- 2) 시간 단위 센서값 ------------------------------------------
        run_hours = {(key, (s + i) % 24)
                     for key, s in runs_today
                     for i in range(config.APPLIANCES[key].duration_h)}
        for hour in range(24):
            ts = datetime(d.year, d.month, d.day, hour).isoformat()
            for metric in ("temp_c", "humidity", "power_kw"):
                v = _sensor_value(metric, day_idx, hour, rng)
                if metric == "power_kw":
                    # 가동 중 가전의 전력을 합산 → 전력 센서에 반영
                    v += sum(config.APPLIANCES[k].power_kw
                             for k, h in run_hours if h == hour)
                for a_day, a_hour, a_metric, delta, _ in INJECTED_ANOMALIES:
                    if day_idx == a_day and hour == a_hour and metric == a_metric:
                        v += delta
                conn.execute(
                    "INSERT OR REPLACE INTO sensor_readings VALUES (?,?,?)",
                    (ts, metric, round(v, 3)),
                )

    # --- 3) 기말 재고 반영 ------------------------------------------------
    for item, qty in stock.items():
        conn.execute("INSERT OR REPLACE INTO stock VALUES (?,?)",
                     (item, round(qty, 3)))
    conn.commit()
    conn.close()
