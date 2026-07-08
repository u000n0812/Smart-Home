"""HomeFAB 마스터 데이터.

반도체 생산관리에 대응하면 다음과 같다.

- APPLIANCES        : 설비 마스터 (장비 스펙, 가동 가능 시간대 = 장비 제약)
- TOU_RATES         : 시간대별 원가 테이블 (경부하/중간부하/최대부하)
- PEAK_LIMIT_KW     : Capa 제약 (계약전력 — FAB의 유틸리티/장비 Capa 한계)
- CONSUMABLES       : 자재 마스터 (Lead Time, 포장 단위, 단가)
- BOM               : 가전 1회 가동(=1 Lot)당 소모되는 자재 소요량
"""

from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# 시간대별 전기요금 (주택용 계시별 요금제 근사치, 원/kWh)
# FAB 관점: 시간대별로 달라지는 '가공 원가' — 저원가 구간에 부하를 배치해
# Wafer Cost를 낮추는 것과 동일한 문제 구조.
# ---------------------------------------------------------------------------
TOU_RATES: list[tuple[str, range, int]] = [
    ("경부하", range(23, 24), 94),
    ("경부하", range(0, 9), 94),
    ("중간부하", range(9, 17), 148),
    ("최대부하", range(17, 23), 229),
]


def rate_at(hour: int) -> int:
    """해당 시각(0~23)의 전력 단가(원/kWh)."""
    for _, hours, won in TOU_RATES:
        if hour in hours:
            return won
    raise ValueError(f"invalid hour: {hour}")


def band_at(hour: int) -> str:
    """해당 시각의 부하 구간명 (경부하/중간부하/최대부하)."""
    for name, hours, _ in TOU_RATES:
        if hour in hours:
            return name
    raise ValueError(f"invalid hour: {hour}")


# 계약전력 한계 (kW) — 이 값을 넘지 않는 범위에서만 동시 가동 허용 (Capa 제약)
PEAK_LIMIT_KW = 3.0

# 상시 기저 부하 (냉장고, 공유기, 대기전력 등, kW)
BASE_LOAD_KW = 0.15


# ---------------------------------------------------------------------------
# 설비(가전) 마스터
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Appliance:
    key: str
    name: str
    power_kw: float          # 가동 중 소비전력
    duration_h: int          # 1회 가동 시간 (시간 단위 슬롯)
    window: tuple[int, int]  # 가동 허용 시간대 [시작, 끝) — 소음/생활 제약
    after: str | None = None  # 선행 공정 (이 설비 가동이 끝난 뒤에만 시작 가능)


APPLIANCES: dict[str, Appliance] = {
    "washer": Appliance("washer", "세탁기", 0.7, 2, (7, 23)),
    "dryer": Appliance("dryer", "건조기", 1.8, 2, (7, 23), after="washer"),
    "dishwasher": Appliance("dishwasher", "식기세척기", 1.1, 2, (0, 24)),
    "vacuum": Appliance("vacuum", "로봇청소기", 0.05, 1, (9, 18)),
}

# 관성 운전 기준 (스케줄링하지 않을 때 실제로 돌리던 시간대) — 절감 효과 비교용
BASELINE_START: dict[str, int] = {
    "washer": 19,
    "dryer": 21,
    "dishwasher": 20,
    "vacuum": 10,
}

# 주간 가동 횟수 (수요 계획의 입력값)
WEEKLY_CYCLES: dict[str, int] = {
    "washer": 5,
    "dryer": 4,
    "dishwasher": 7,
    "vacuum": 7,
}


# ---------------------------------------------------------------------------
# 자재(생활 소모품) 마스터
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Consumable:
    key: str
    name: str
    unit: str            # 관리 단위
    pack_size: float     # 1회 구매(1팩) 수량
    pack_price: int      # 팩 단가 (원)
    lead_time_days: int  # 주문 → 입고 리드타임
    order_cost: int = 3000   # 1회 주문 고정비 (배송비 등) — EOQ의 S
    holding_rate: float = 0.20  # 연간 재고유지비율 — EOQ의 H 산출용


CONSUMABLES: dict[str, Consumable] = {
    "detergent": Consumable("detergent", "세탁세제", "ml", 2000, 15900, 3),
    "softener": Consumable("softener", "섬유유연제", "ml", 1500, 8900, 3),
    "dw_tab": Consumable("dw_tab", "식기세척기 세제(탭)", "개", 60, 21900, 3),
    "dust_bag": Consumable("dust_bag", "청소기 먼지봉투", "개", 6, 12900, 5),
    "water_filter": Consumable("water_filter", "정수기 필터", "개", 1, 32000, 7),
}

# BOM: 가전 1회 가동당 자재 소요량
BOM: dict[str, dict[str, float]] = {
    "washer": {"detergent": 40, "softener": 25},
    "dishwasher": {"dw_tab": 1},
    "vacuum": {"dust_bag": 0.07},   # 봉투 1개로 약 14회 사용
}

# 가동과 무관하게 시간이 지나면 소모되는 자재 (개/일)
TIME_BASED_USAGE: dict[str, float] = {
    "water_filter": 1 / 90,  # 90일 주기 교체
}

# 초기 보유 재고
INITIAL_STOCK: dict[str, float] = {
    "detergent": 1150,
    "softener": 800,
    "dw_tab": 32,
    "dust_bag": 3,
    "water_filter": 1.0,
}

# 안전재고 서비스 수준에 대응하는 z값 (95%)
SAFETY_Z = 1.65
