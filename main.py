"""HomeFAB CLI — 스마트홈 생산관리 파이프라인 실행 진입점.

사용법:
    python main.py simulate    # 30일 가상 운영 데이터 생성 (센서 없이 검증)
    python main.py collect     # 실물 센서(DHT22/스마트플러그) 1회 수집
    python main.py plan        # 내일 가동 스케줄 + 자재 수급 계획 산출
    python main.py detect      # 센서 이상 감지(SPC) 실행
    python main.py report      # HTML 운영 대시보드 생성
    python main.py all         # simulate → detect → plan → report 일괄 실행
"""

import argparse
import sys

from homefab import anomaly, dashboard, inventory, kpi, scheduler, simulate
from homefab.config import APPLIANCES


def cmd_simulate(days: int) -> None:
    simulate.run(days=days)
    print(f"[simulate] {days}일치 센서/가동/수불 데이터 생성 완료 → data/homefab.db")


def cmd_collect(plug_host: str | None) -> None:
    from homefab import sensors
    got = sensors.collect_once(plug_host)
    if got:
        print(f"[collect] 수집: {got}")
    else:
        print("[collect] 사용 가능한 실물 센서가 없습니다. "
              "(라즈베리파이 + DHT22 / 스마트플러그 연결 시 자동 인식)")


def cmd_detect() -> None:
    found = anomaly.detect()
    print(f"[detect] 이상 감지 {len(found)}건")
    for a in found:
        print(f"  - [{a.severity:8s}] {a.ts}  {a.note}")


def cmd_plan() -> None:
    result = scheduler.plan_day()
    print("[plan] 내일 가동 스케줄 (전기료 최소화, 계약전력/선행공정 제약)")
    for j in result.jobs:
        name = APPLIANCES[j.appliance].name
        print(f"  - {name:6s} {j.start_hour:2d}시–{j.start_hour + j.duration_h:2d}시 "
              f"({j.band}) {j.cost_won:,.0f}원")
    saving = result.baseline_cost - result.total_cost
    print(f"  계획 {result.total_cost:,.0f}원 / 관성 운전 {result.baseline_cost:,.0f}원 "
          f"→ 절감 {saving:,.0f}원 ({saving / result.baseline_cost * 100:.1f}%)")
    print(f"  최대 동시 부하 {result.peak_kw:g} kW")
    if result.infeasible:
        print(f"  !! 배치 불가 Job: {result.infeasible}")

    print("[plan] 자재 수급 현황")
    items = inventory.analyze()
    for s in items:
        flag = " ⚠ 발주 필요" if s.order_now else ""
        dos = "90일+" if s.days_of_supply > 90 else f"{s.days_of_supply:g}일"
        print(f"  - {s.name}: 잔여 {dos} (재고 {s.stock:g}{s.unit}, "
              f"발주점 {s.rop:g}{s.unit}){flag}")
    for pr in inventory.purchase_requests(items):
        urgent = " [긴급]" if pr["긴급"] else ""
        print(f"  → PR{urgent}: {pr['품목']} {pr['권장 발주량']} "
              f"({pr['발주 금액']:,}원, LT {pr['리드타임']})")


def cmd_report() -> None:
    schedule = scheduler.plan_day()
    items = inventory.analyze()
    kpis = kpi.compute(schedule, items)
    path = dashboard.render(schedule, items, kpis)
    print(f"[report] 대시보드 생성 완료 → {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="HomeFAB — 스마트홈 생산관리 시스템")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_sim = sub.add_parser("simulate", help="가상 운영 데이터 생성")
    p_sim.add_argument("--days", type=int, default=30)
    p_col = sub.add_parser("collect", help="실물 센서 1회 수집")
    p_col.add_argument("--plug-host", default=None, help="스마트플러그 IP")
    sub.add_parser("detect", help="이상 감지 실행")
    sub.add_parser("plan", help="가동 스케줄/자재 계획 산출")
    sub.add_parser("report", help="HTML 대시보드 생성")
    sub.add_parser("all", help="simulate→detect→plan→report 일괄 실행")
    args = parser.parse_args()

    if args.cmd == "simulate":
        cmd_simulate(args.days)
    elif args.cmd == "collect":
        cmd_collect(args.plug_host)
    elif args.cmd == "detect":
        cmd_detect()
    elif args.cmd == "plan":
        cmd_plan()
    elif args.cmd == "report":
        cmd_report()
    elif args.cmd == "all":
        cmd_simulate(30)
        cmd_detect()
        cmd_plan()
        cmd_report()


if __name__ == "__main__":
    sys.exit(main())
