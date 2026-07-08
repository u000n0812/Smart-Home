"""GrowFAB CLI — 미니 스마트팜 양산관리 파이프라인 실행 진입점.

사용법:
    python main.py simulate    # 6주 가상 운영 데이터 생성 (실물 없이 전체 검증)
    python main.py plan        # 향후 2주 파종 계획(MPS) + 자재 소요(MRP) 산출
    python main.py detect      # 챔버 환경 이상 감지(SPC) 실행
    python main.py control     # 오늘의 LED/급수 스케줄 (--apply: GPIO 구동)
    python main.py collect     # DHT22 센서 1회 수집 (라즈베리파이)
    python main.py report      # HTML 운영 대시보드 생성
    python main.py all         # simulate → detect → plan → report 일괄 실행
"""

import argparse
import sys
from datetime import date, timedelta

from growfab import (control, dashboard, db, kpi, lots, monitor, mrp,
                     planner, simulate)
from growfab.config import VARIETIES


def _next_plan(today: date) -> list[planner.PlannedLot]:
    """향후 14일 수요 중 아직 Lot이 없는 주문을 롤링 계획한다."""
    conn = db.connect()
    covered = {(r["due_date"], r["variety"])
               for r in conn.execute("SELECT due_date, variety FROM lots")}
    conn.close()

    horizon_end = today + timedelta(days=14)
    orders = []
    w = today - timedelta(days=today.weekday())
    while w <= horizon_end:
        for o in planner.weekly_orders(w):
            if today < o.due <= horizon_end and (o.due.isoformat(), o.variety) not in covered:
                orders.append(o)
        w += timedelta(days=7)

    # 재배 중 Lot의 트레이 점유를 캘린더에 선반영 (잔여 Capa 계획)
    calendar = planner.TrayCalendar()
    for l in lots.active(today):
        remaining = (l.plan_harvest - today).days
        if remaining > 0:
            calendar.book(l.tray, today, remaining)
    return planner.plan(orders, calendar, not_before=today)


def cmd_plan(today: date) -> None:
    planned = _next_plan(today)
    print("[plan] 파종 계획 (납기 역산 · 트레이 Capa 제약)")
    for p in planned:
        v = VARIETIES[p.variety]
        late = f" — 납기 {p.delay_days}일 지연!" if p.delay_days else ""
        print(f"  - {p.lot_id} {v.name:7s} 트레이{p.tray} "
              f"파종 {p.sow_date} → 수확 {p.harvest_date} (납기 {p.due_date}){late}")
    print("[plan] 자재 소요 계획 (MRP)")
    for line in mrp.run(planned, today):
        if line.order_packs:
            urgent = " [기한 임박]" if line.urgent else ""
            print(f"  → PR{urgent}: {line.name} {line.order_packs}팩 "
                  f"({line.order_amount:,}원), 발주 기한 {line.order_by}")
        else:
            print(f"  - {line.name}: 소요 {line.gross:g}{line.unit} / "
                  f"재고 {line.stock:g}{line.unit} — 충분")


def cmd_control(apply: bool, use_api: bool, today: date) -> None:
    active = lots.active(today)
    varieties = [l.variety for l in active]
    counts: dict[str, int] = {}
    for l in active:
        counts[l.variety] = counts.get(l.variety, 0) + 1
    sched = control.today_schedule(varieties, counts, today, use_api=use_api)
    print(f"[control] LED {sched.led_on}–{sched.led_off} "
          f"(일출 연동, 광주기 {sched.photoperiod_h}h)")
    for t, ml in sched.waterings:
        print(f"[control] 급수 {t} — 총 {ml}ml ({len(active)}트레이)")
    if apply:
        ok = control.apply_gpio(sched)
        print("[control] GPIO 릴레이 구동 완료" if ok
              else "[control] GPIO 미탑재 환경 — 스케줄 계산만 수행")


def cmd_report(today: date) -> None:
    planned = _next_plan(today)
    mrp_lines = mrp.run(planned, today)
    kpis = kpi.compute(planned, mrp_lines, today)
    active = lots.active(today)
    counts: dict[str, int] = {}
    for l in active:
        counts[l.variety] = counts.get(l.variety, 0) + 1
    ctrl = control.today_schedule([l.variety for l in active], counts, today)
    path = dashboard.render(planned, mrp_lines, kpis, ctrl, today)
    print(f"[report] 대시보드 생성 완료 → {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="GrowFAB — 미니 스마트팜 양산관리")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("simulate", help="6주 가상 운영 데이터 생성")
    sub.add_parser("plan", help="파종 계획 + MRP 산출")
    sub.add_parser("detect", help="환경 이상 감지 (SPC)")
    p_ctrl = sub.add_parser("control", help="오늘의 LED/급수 스케줄")
    p_ctrl.add_argument("--apply", action="store_true", help="GPIO 릴레이 구동")
    p_ctrl.add_argument("--sunrise-api", action="store_true",
                        help="일출 시각을 API에서 조회 (기본: 근사식)")
    sub.add_parser("collect", help="DHT22 센서 1회 수집")
    sub.add_parser("report", help="HTML 대시보드 생성")
    sub.add_parser("all", help="simulate→detect→plan→report 일괄 실행")
    args = parser.parse_args()
    today = date.today()

    if args.cmd == "simulate":
        simulate.run(today)
        print("[simulate] 6주치 Lot/수불/센서 데이터 생성 완료 → data/growfab.db")
    elif args.cmd == "detect":
        found = monitor.detect()
        print(f"[detect] 환경 이상 감지 {len(found)}건")
        for a in found[:8]:
            print(f"  - [{a.severity:8s}] {a.ts}  {a.note}")
        if len(found) > 8:
            print(f"  ... 외 {len(found) - 8}건")
    elif args.cmd == "plan":
        cmd_plan(today)
    elif args.cmd == "control":
        cmd_control(args.apply, args.sunrise_api, today)
    elif args.cmd == "collect":
        got = monitor.collect_once()
        print(f"[collect] 수집: {got}" if got
              else "[collect] DHT22 미탑재 환경 — 라즈베리파이에서 실행하세요")
    elif args.cmd == "report":
        cmd_report(today)
    elif args.cmd == "all":
        simulate.run(today)
        print("[simulate] 6주치 Lot/수불/센서 데이터 생성 완료")
        found = monitor.detect()
        print(f"[detect] 환경 이상 감지 {len(found)}건")
        cmd_plan(today)
        cmd_report(today)


if __name__ == "__main__":
    sys.exit(main())
