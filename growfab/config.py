"""GrowFAB 마스터 데이터.

반도체 양산관리에 대응하면 다음과 같다.

- VARIETIES     : 제품 마스터 (품종별 리드타임 = 공정 TAT, 표준 수율)
- TRAY_SLOTS    : 설비 Capa (재배 트레이 슬롯 수 — Lot을 물릴 수 있는 장비 수)
- MATERIALS/BOM : 자재 마스터와 Lot 1개당 자재 소요량
- WEEKLY_DEMAND : 수요 계획 (주간 수확 주문 — MPS의 입력)
- 원가 파라미터  : 전기/수도 단가 (g당 생산원가 = Wafer Cost 유사 지표 산출용)
"""

from dataclasses import dataclass

# ---------------------------------------------------------------------------
# 설비 Capa
# ---------------------------------------------------------------------------
TRAY_SLOTS = 4          # 재배 챔버의 트레이 슬롯 수
LED_POWER_W = 24        # 챔버 공용 LED 식물등 소비전력
PUMP_POWER_W = 5        # 급수 펌프 소비전력

ELEC_PRICE_PER_KWH = 130   # 평균 전력 단가 (원/kWh)
WATER_PRICE_PER_L = 0.7    # 수돗물 단가 (원/L)


# ---------------------------------------------------------------------------
# 제품(품종) 마스터
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Variety:
    key: str
    name: str
    lead_time_days: int      # 파종 → 수확 리드타임 (공정 TAT)
    germinate_days: int      # 발아 단계 기간 (진도 관리용)
    seed_g_per_tray: float   # 트레이당 씨앗 소요량 (BOM)
    expected_yield_g: float  # 트레이당 표준 수율
    photoperiod_h: int       # 광주기 (LED 점등 시간)
    waterings_per_day: int   # 일 급수 횟수
    water_ml: int            # 1회 급수량 (트레이당)
    market_price_100g: int   # 시중 소매가 (원/100g) — 경제성 비교용


VARIETIES: dict[str, Variety] = {
    "radish": Variety("radish", "무순", 7, 2, 15, 90, 12, 3, 150, 2500),
    "broccoli": Variety("broccoli", "브로콜리새싹", 6, 2, 12, 70, 12, 3, 120, 3800),
    "barley": Variety("barley", "보리새싹", 10, 3, 20, 120, 14, 3, 180, 3000),
}


# ---------------------------------------------------------------------------
# 자재 마스터 (씨앗 + 재배 배지)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Material:
    key: str
    name: str
    unit: str
    pack_size: float     # 1팩 수량
    pack_price: int      # 팩 단가 (원)
    lead_time_days: int  # 주문 → 입고 리드타임


MATERIALS: dict[str, Material] = {
    "seed_radish": Material("seed_radish", "무순 씨앗", "g", 500, 9000, 3),
    "seed_broccoli": Material("seed_broccoli", "브로콜리 씨앗", "g", 300, 13500, 3),
    "seed_barley": Material("seed_barley", "보리 씨앗", "g", 1000, 6000, 3),
    "medium_sheet": Material("medium_sheet", "재배 배지 시트", "장", 50, 5000, 3),
}

# Lot(트레이 1판) 1개당 자재 소요량 — 품종별 BOM
def bom_for(variety_key: str) -> dict[str, float]:
    v = VARIETIES[variety_key]
    return {f"seed_{variety_key}": v.seed_g_per_tray, "medium_sheet": 1}


INITIAL_STOCK: dict[str, float] = {
    "seed_radish": 155,
    "seed_broccoli": 94,   # 6주 소모 후 순소요 발생 → MRP의 PR 생성 대상
    "seed_barley": 200,
    "medium_sheet": 29,
}

# 안전재고: 향후 소요 대비 여유분 (판 단위 환산) — MRP에서 사용
SAFETY_TRAYS = 1


# ---------------------------------------------------------------------------
# 수요 계획 (주간 수확 주문) — 요일(0=월) 기준
# ---------------------------------------------------------------------------
WEEKLY_DEMAND: list[tuple[int, str, float]] = [
    (2, "radish", 90),     # 수요일: 무순 90g (샐러드용)
    (4, "broccoli", 70),   # 금요일: 브로콜리새싹 70g
    (6, "barley", 120),    # 일요일: 보리새싹 120g (주스용)
]


# ---------------------------------------------------------------------------
# 환경 관리 기준 (SPC 관리 한계는 실적 분포로 산출, 아래는 설계 목표치)
# ---------------------------------------------------------------------------
TARGET_TEMP_C = 21.0       # 발아·생육 적정 온도
TARGET_HUMIDITY = 65.0     # 적정 습도
