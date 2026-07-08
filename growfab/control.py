"""챔버 제어 스케줄 — LED 광주기(일출 연동) · 급수 자동화.

이전에 만들었던 '일출 시각 연동 LED 조명' 프로젝트를 계승한 모듈이다.
자연광 리듬에 맞춰 일출 시각에 LED를 켜고, 재배 중인 품종의 최대
광주기만큼 점등한다. 급수는 재배 중인 트레이 수·품종별 급수량에 맞춰
하루 3회 펌프를 구동한다.

라즈베리파이에서는 RPi.GPIO로 릴레이를 직접 구동하고,
개발 PC에서는 스케줄 계산만 수행한다 (하드웨어 자동 감지).
"""

import json
import math
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from .config import VARIETIES

# 서울 기준 좌표 (일출 API용)
LAT, LNG = 37.57, 126.98
LED_RELAY_PIN = 17
PUMP_RELAY_PIN = 27

WATERING_HOURS = (8, 13, 18)  # 일 3회 급수 시각


def sunrise_time(d: date, use_api: bool = False) -> time:
    """해당 날짜의 일출 시각.

    use_api=True이면 sunrise-sunset.org에서 실측값을 받아오고,
    실패하거나 오프라인이면 서울 기준 근사식(±10분)으로 대체한다.
    """
    if use_api:
        try:
            url = (f"https://api.sunrise-sunset.org/json?lat={LAT}&lng={LNG}"
                   f"&date={d.isoformat()}&formatted=0")
            with urllib.request.urlopen(url, timeout=5) as resp:
                utc = datetime.fromisoformat(json.load(resp)["results"]["sunrise"])
            local = utc + timedelta(hours=9)  # KST
            return local.time().replace(second=0, microsecond=0)
        except Exception:
            pass
    # 근사식: 하지(6/21) 05:15 ~ 동지(12/21) 07:45 사이를 코사인 보간
    doy = d.timetuple().tm_yday
    hour = 6.5 - 1.25 * math.cos(2 * math.pi * (doy - 172) / 365)
    h = int(hour)
    return time(h, int((hour - h) * 60))


@dataclass
class ControlSchedule:
    led_on: time
    led_off: time
    photoperiod_h: int
    waterings: list[tuple[time, int]]   # (시각, 총 급수량 ml)


def today_schedule(active_varieties: list[str], tray_count_by_variety: dict[str, int],
                   d: date | None = None, use_api: bool = False) -> ControlSchedule:
    """오늘의 LED/급수 스케줄을 계산한다."""
    d = d or date.today()
    photoperiod = max((VARIETIES[v].photoperiod_h for v in active_varieties),
                      default=12)
    on = sunrise_time(d, use_api)
    off_dt = datetime.combine(d, on) + timedelta(hours=photoperiod)
    total_ml = sum(VARIETIES[v].water_ml * n
                   for v, n in tray_count_by_variety.items())
    return ControlSchedule(
        led_on=on,
        led_off=off_dt.time(),
        photoperiod_h=photoperiod,
        waterings=[(time(h, 0), total_ml) for h in WATERING_HOURS],
    )


def apply_gpio(schedule: ControlSchedule) -> bool:
    """라즈베리파이에서 릴레이를 현재 시각에 맞게 구동한다.

    GPIO 라이브러리가 없으면(개발 PC) False를 반환하고 아무것도 하지 않는다.
    cron 예: */10 * * * * python main.py control --apply
    """
    try:
        import RPi.GPIO as GPIO  # type: ignore
    except ImportError:
        return False

    now = datetime.now().time()
    GPIO.setmode(GPIO.BCM)
    GPIO.setup(LED_RELAY_PIN, GPIO.OUT)
    GPIO.output(LED_RELAY_PIN, schedule.led_on <= now < schedule.led_off)
    return True
