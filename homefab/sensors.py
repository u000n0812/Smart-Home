"""실물 센서 연동 계층 (라즈베리파이 확장용).

시뮬레이션 없이 실제 집에서 운영할 때 사용하는 수집기다.
- 온습도: DHT22 (adafruit-circuitpython-dht 설치 시 자동 사용)
- 전력  : 스마트플러그(예: 타스모타/Tuya 로컬 API) HTTP 폴링 훅

라이브러리나 장비가 없으면 None을 반환하므로, 상위 로직은 하드웨어
유무와 무관하게 동일하게 동작한다. cron 등으로 매시 `collect_once()`를
실행하면 시뮬레이션 데이터와 같은 스키마로 적재된다.
"""

from datetime import datetime

from . import db


def read_dht22(pin: int = 4) -> tuple[float, float] | None:
    """DHT22에서 (온도, 습도)를 읽는다. 라이브러리/장비 미보유 시 None."""
    try:
        import adafruit_dht  # type: ignore
        import board  # type: ignore
    except ImportError:
        return None
    try:
        sensor = adafruit_dht.DHT22(getattr(board, f"D{pin}"))
        return float(sensor.temperature), float(sensor.humidity)
    except Exception:
        return None  # DHT 계열은 read 실패가 잦다 — 다음 주기에 재시도


def read_smart_plug(host: str | None = None) -> float | None:
    """타스모타 스마트플러그의 순시 전력(kW)을 읽는다. 미설정 시 None."""
    if not host:
        return None
    import json
    import urllib.request
    try:
        with urllib.request.urlopen(
                f"http://{host}/cm?cmnd=Status%208", timeout=5) as resp:
            data = json.load(resp)
        watts = data["StatusSNS"]["ENERGY"]["Power"]
        return float(watts) / 1000
    except Exception:
        return None


def collect_once(plug_host: str | None = None) -> dict[str, float]:
    """센서를 한 차례 읽어 DB에 적재하고, 수집된 값을 돌려준다."""
    ts = datetime.now().replace(minute=0, second=0, microsecond=0).isoformat()
    collected: dict[str, float] = {}

    dht = read_dht22()
    if dht:
        collected["temp_c"], collected["humidity"] = dht
    power = read_smart_plug(plug_host)
    if power is not None:
        collected["power_kw"] = power

    if collected:
        conn = db.connect()
        for metric, value in collected.items():
            conn.execute(
                "INSERT OR REPLACE INTO sensor_readings VALUES (?,?,?)",
                (ts, metric, round(value, 3)))
        conn.commit()
        conn.close()
    return collected
