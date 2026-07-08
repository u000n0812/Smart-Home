"""운영 대시보드(HTML) 생성 — 시스템 기반 생산체계 구축에 대응.

외부 라이브러리 없이 인라인 SVG로 차트를 그려 단일 HTML 파일을 만든다.
(라즈베리파이에서 생성해 공유기 없는 환경에서도 파일 하나로 열람 가능)

구성:
- KPI 스탯 타일 (전기료 절감 / 피크 부하율 / 가동률 / 발주 / 이상감지)
- 내일 가동 스케줄 간트차트 (TOU 요금 구간 배경)
- 시간대별 부하 프로파일 (계약전력 한계선)
- 최근 7일 센서 추이 + 이상 감지 마커 (온도 / 습도 소형 다중 패널)
- 자재 잔여 일수 vs 발주점, PR(구매요청) 리스트
- 이상 감지 알람 테이블
"""

import html
from datetime import date, datetime, timedelta
from pathlib import Path
from string import Template

from . import db
from .config import APPLIANCES, CONSUMABLES, PEAK_LIMIT_KW, TOU_RATES
from .inventory import ItemStatus, purchase_requests
from .kpi import Kpis
from .scheduler import ScheduleResult

OUT_DIR = Path(__file__).resolve().parent.parent / "output"

# 카테고리 팔레트 (dataviz 검증 팔레트, 슬롯 순서 고정)
SERIES_LIGHT = ["#2a78d6", "#1baf7a", "#eda100", "#008300"]
SERIES_DARK = ["#3987e5", "#199e70", "#c98500", "#008300"]
STATUS = {"warning": "#fab219", "critical": "#d03b3b"}

APPLIANCE_ORDER = ["washer", "dryer", "dishwasher", "vacuum"]  # 슬롯 배정 고정


def _fmt_won(v: float) -> str:
    return f"{v:,.0f}원"


# ---------------------------------------------------------------------------
# SVG 헬퍼
# ---------------------------------------------------------------------------
def _tou_bands(x0: float, per_hour: float, y0: float, y1: float) -> str:
    """TOU 요금 구간을 배경 워시(단일 색상 농도 단계)로 표현."""
    opacity = {"경부하": 0.05, "중간부하": 0.11, "최대부하": 0.18}
    parts = []
    for name, hours, won in TOU_RATES:
        h0, h1 = hours.start, hours.stop
        x = x0 + h0 * per_hour
        w = (h1 - h0) * per_hour
        parts.append(
            f'<rect x="{x:.1f}" y="{y0}" width="{w:.1f}" height="{y1 - y0}" '
            f'fill="var(--series-1)" opacity="{opacity[name]}"/>')
        if h1 - h0 >= 6:  # 넓은 구간에만 라벨
            parts.append(
                f'<text x="{x + w / 2:.1f}" y="{y0 + 14}" text-anchor="middle" '
                f'class="muted small">{name} {won}원/kWh</text>')
    return "".join(parts)


def _hour_axis(x0: float, per_hour: float, y: float) -> str:
    ticks = []
    for h in range(0, 25, 3):
        ticks.append(f'<text x="{x0 + h * per_hour:.1f}" y="{y}" '
                     f'text-anchor="middle" class="muted small">{h}시</text>')
    return "".join(ticks)


def _gantt_svg(schedule: ScheduleResult) -> str:
    x0, per_hour = 120, 34
    row_h, top = 42, 34
    n = len(APPLIANCE_ORDER)
    height = top + n * row_h + 30
    parts = [f'<svg viewBox="0 0 960 {height}" role="img" '
             f'aria-label="내일 가전 가동 스케줄 간트차트">']
    parts.append(_tou_bands(x0, per_hour, top - 6, top + n * row_h + 6))

    jobs = {j.appliance: j for j in schedule.jobs}
    for i, key in enumerate(APPLIANCE_ORDER):
        app = APPLIANCES[key]
        y = top + i * row_h
        parts.append(f'<text x="{x0 - 12}" y="{y + row_h / 2 + 4}" '
                     f'text-anchor="end" class="label">{app.name}</text>')
        # 가동 허용 시간대(장비 가용 시간)를 하어라인으로 표시
        wx = x0 + app.window[0] * per_hour
        ww = (app.window[1] - app.window[0]) * per_hour
        parts.append(f'<line x1="{wx:.1f}" y1="{y + row_h / 2}" '
                     f'x2="{wx + ww:.1f}" y2="{y + row_h / 2}" class="grid"/>')
        j = jobs.get(key)
        if not j:
            continue
        bx = x0 + j.start_hour * per_hour
        bw = j.duration_h * per_hour - 2  # 2px 서피스 갭
        tip = (f"{app.name} · {j.start_hour}시–{j.start_hour + j.duration_h}시 · "
               f"{j.band} · {_fmt_won(j.cost_won)}")
        parts.append(
            f'<rect class="tip" data-tip="{html.escape(tip)}" x="{bx:.1f}" '
            f'y="{y + (row_h - 24) / 2}" width="{bw:.1f}" height="24" rx="4" '
            f'fill="var(--series-{APPLIANCE_ORDER.index(key) + 1})"/>')
        parts.append(
            f'<text x="{bx + bw + 8:.1f}" y="{y + row_h / 2 + 4}" '
            f'class="secondary small">{j.start_hour}시 시작 · {_fmt_won(j.cost_won)}</text>')
    parts.append(_hour_axis(x0, per_hour, height - 8))
    parts.append("</svg>")
    return "".join(parts)


def _load_svg(schedule: ScheduleResult) -> str:
    x0, per_hour = 60, 36
    top, bottom, height = 26, 210, 246
    y_max = max(PEAK_LIMIT_KW * 1.15, max(schedule.hourly_load) * 1.1)

    def sy(v: float) -> float:
        return bottom - (v / y_max) * (bottom - top)

    parts = [f'<svg viewBox="0 0 960 {height}" role="img" '
             f'aria-label="시간대별 계획 부하 프로파일">']
    for g in (1, 2, 3):  # 그리드라인
        parts.append(f'<line x1="{x0}" y1="{sy(g):.1f}" x2="924" y2="{sy(g):.1f}" '
                     f'class="grid"/>'
                     f'<text x="{x0 - 8}" y="{sy(g) + 4:.1f}" text-anchor="end" '
                     f'class="muted small">{g}kW</text>')
    peak_hour = schedule.hourly_load.index(max(schedule.hourly_load))
    for h, v in enumerate(schedule.hourly_load):
        slot_x = x0 + h * per_hour
        bw = 22
        bx = slot_x + (per_hour - bw) / 2
        y = sy(v)
        tip = f"{h}시 · {v:.2f} kW"
        parts.append(
            f'<path class="tip" data-tip="{html.escape(tip)}" '
            f'd="M{bx:.1f},{bottom} V{y + 4:.1f} Q{bx:.1f},{y:.1f} {bx + 4:.1f},{y:.1f} '
            f'H{bx + bw - 4:.1f} Q{bx + bw:.1f},{y:.1f} {bx + bw:.1f},{y + 4:.1f} '
            f'V{bottom} Z" fill="var(--series-1)"/>')
        if h == peak_hour:  # 극값만 직접 라벨
            parts.append(f'<text x="{bx + bw / 2:.1f}" y="{y - 8:.1f}" '
                         f'text-anchor="middle" class="secondary small">{v:.2f}kW</text>')
    ply = sy(PEAK_LIMIT_KW)
    parts.append(f'<line x1="{x0}" y1="{ply:.1f}" x2="924" y2="{ply:.1f}" '
                 f'stroke="{STATUS["critical"]}" stroke-width="1.5"/>')
    parts.append(f'<text x="924" y="{ply - 6:.1f}" text-anchor="end" '
                 f'class="secondary small">계약전력 한계 {PEAK_LIMIT_KW:g} kW</text>')
    parts.append(f'<line x1="{x0}" y1="{bottom}" x2="924" y2="{bottom}" class="axis"/>')
    parts.append(_hour_axis(x0 + per_hour / 2, per_hour, height - 10))
    parts.append("</svg>")
    return "".join(parts)


def _sensor_panel(metric: str, title: str, unit: str, days: int = 7) -> str:
    conn = db.connect()
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = conn.execute(
        "SELECT ts, value FROM sensor_readings "
        "WHERE metric = ? AND ts >= ? ORDER BY ts", (metric, since)).fetchall()
    marks = conn.execute(
        "SELECT ts, value, severity, note FROM anomalies "
        "WHERE metric = ? AND ts >= ?", (metric, since)).fetchall()
    conn.close()
    if not rows:
        return ""

    x0, x1, top, bottom, height = 60, 924, 24, 140, 176
    values = [r["value"] for r in rows]
    vmin, vmax = min(values), max(values)
    pad = (vmax - vmin) * 0.15 or 1

    def sx(i: int) -> float:
        return x0 + i / max(len(rows) - 1, 1) * (x1 - x0)

    def sy(v: float) -> float:
        return bottom - (v - vmin + pad) / (vmax - vmin + 2 * pad) * (bottom - top)

    ts_index = {r["ts"]: i for i, r in enumerate(rows)}
    pts = " ".join(f"{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(values))

    parts = [f'<svg viewBox="0 0 960 {height}" role="img" aria-label="{title} 추이">']
    parts.append(f'<text x="{x0}" y="14" class="label">{title}</text>')
    for frac in (0.25, 0.75):  # 최소한의 그리드
        v = vmin + (vmax - vmin) * frac
        parts.append(f'<line x1="{x0}" y1="{sy(v):.1f}" x2="{x1}" y2="{sy(v):.1f}" '
                     f'class="grid"/>'
                     f'<text x="{x0 - 8}" y="{sy(v) + 4:.1f}" text-anchor="end" '
                     f'class="muted small">{v:.0f}{unit}</text>')
    parts.append(f'<polyline points="{pts}" fill="none" stroke="var(--series-1)" '
                 f'stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
    # 일자 눈금
    seen_days: set[str] = set()
    for i, r in enumerate(rows):
        d = r["ts"][:10]
        if d not in seen_days and r["ts"].endswith("T00:00:00"):
            seen_days.add(d)
            parts.append(f'<text x="{sx(i):.1f}" y="{height - 8}" '
                         f'text-anchor="middle" class="muted small">{d[5:].replace("-", "/")}</text>')
    # 이상 감지 마커 (상태색 + 아이콘/라벨 병기, 서피스 링 2px)
    for m in marks:
        i = ts_index.get(m["ts"])
        if i is None:
            continue
        cx, cy = sx(i), sy(m["value"])
        color = STATUS[m["severity"]]
        tip = f'{m["ts"][5:16].replace("T", " ")} · {m["note"]}'
        parts.append(
            f'<circle class="tip" data-tip="{html.escape(tip)}" cx="{cx:.1f}" '
            f'cy="{cy:.1f}" r="5" fill="{color}" stroke="var(--surface-1)" '
            f'stroke-width="2"/>')
        if m["severity"] == "critical":
            parts.append(f'<text x="{cx:.1f}" y="{cy - 10:.1f}" text-anchor="middle" '
                         f'class="secondary small">⚠ 이상</text>')
    parts.append("</svg>")
    return "".join(parts)


def _inventory_svg(items: list[ItemStatus]) -> str:
    x0, x1 = 170, 780
    row_h, top = 44, 16
    height = top + len(items) * row_h + 26
    finite = [min(s.days_of_supply, 90) for s in items] + [s.rop_days for s in items]
    v_max = max(finite) * 1.2

    def sx(v: float) -> float:
        return x0 + min(v, 90) / v_max * (x1 - x0)

    parts = [f'<svg viewBox="0 0 960 {height}" role="img" '
             f'aria-label="자재 잔여 일수와 발주점">']
    for s_i, s in enumerate(items):
        y = top + s_i * row_h
        cy = y + row_h / 2
        parts.append(f'<text x="{x0 - 12}" y="{cy + 4:.1f}" text-anchor="end" '
                     f'class="label">{s.name}</text>')
        bw = sx(s.days_of_supply) - x0
        dos_txt = "90일+" if s.days_of_supply > 90 else f"{s.days_of_supply:g}일"
        tip = (f"{s.name} · 잔여 {dos_txt} · 현재고 {s.stock:g}{s.unit} · "
               f"발주점 {s.rop:g}{s.unit}")
        parts.append(
            f'<path class="tip" data-tip="{html.escape(tip)}" '
            f'd="M{x0},{cy - 11:.1f} H{x0 + bw - 4:.1f} '
            f'Q{x0 + bw:.1f},{cy - 11:.1f} {x0 + bw:.1f},{cy - 7:.1f} '
            f'V{cy + 7:.1f} Q{x0 + bw:.1f},{cy + 11:.1f} {x0 + bw - 4:.1f},{cy + 11:.1f} '
            f'H{x0} Z" fill="var(--series-1)"/>')
        # 발주점(ROP) 기준선 틱
        rx = sx(s.rop_days)
        parts.append(f'<line x1="{rx:.1f}" y1="{cy - 15:.1f}" x2="{rx:.1f}" '
                     f'y2="{cy + 15:.1f}" class="axis" stroke-width="2"/>')
        label = f"{dos_txt}"
        if s.order_now:
            mark_color = STATUS["critical" if s.stockout_risk else "warning"]
            label += "  ·  발주 필요"
            parts.append(f'<circle cx="{x0 + bw + 12:.1f}" cy="{cy:.1f}" r="4" '
                         f'fill="{mark_color}"/>')
            parts.append(f'<text x="{x0 + bw + 22:.1f}" y="{cy + 4:.1f}" '
                         f'class="secondary small">⚠ {label}</text>')
        else:
            parts.append(f'<text x="{x0 + bw + 10:.1f}" y="{cy + 4:.1f}" '
                         f'class="secondary small">{label}</text>')
    parts.append(f'<text x="{x0}" y="{height - 6}" class="muted small">'
                 f'막대 = 잔여 사용가능 일수 · 세로선 = 발주점(리드타임+안전재고)</text>')
    parts.append("</svg>")
    return "".join(parts)


# ---------------------------------------------------------------------------
# HTML 조립
# ---------------------------------------------------------------------------
PAGE = Template("""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>HomeFAB 운영 대시보드</title>
<style>
:root{
  --surface-1:#fcfcfb; --page:#f9f9f7; --ink:#0b0b0b; --ink-2:#52514e;
  --muted:#898781; --grid:#e1e0d9; --axis:#c3c2b7;
  --series-1:#2a78d6; --series-2:#1baf7a; --series-3:#eda100; --series-4:#008300;
  --good:#006300; --border:rgba(11,11,11,.10);
}
@media (prefers-color-scheme: dark){
  :root{
    --surface-1:#1a1a19; --page:#0d0d0d; --ink:#ffffff; --ink-2:#c3c2b7;
    --muted:#898781; --grid:#2c2c2a; --axis:#383835;
    --series-1:#3987e5; --series-2:#199e70; --series-3:#c98500; --series-4:#008300;
    --good:#0ca30c; --border:rgba(255,255,255,.10);
  }
}
*{box-sizing:border-box;margin:0}
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;
     background:var(--page);color:var(--ink);padding:28px 16px 60px}
main{max-width:1060px;margin:0 auto}
h1{font-size:22px;font-weight:650}
h2{font-size:15px;font-weight:600;margin-bottom:4px}
.sub{color:var(--ink-2);font-size:13px;margin-top:4px}
.card{background:var(--surface-1);border:1px solid var(--border);
      border-radius:12px;padding:18px 20px;margin-top:16px;overflow-x:auto}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));
       gap:12px;margin-top:20px}
.tile{background:var(--surface-1);border:1px solid var(--border);
      border-radius:12px;padding:14px 16px}
.tile .k{font-size:12.5px;color:var(--ink-2)}
.tile .v{font-size:26px;font-weight:600;margin-top:4px}
.tile .d{font-size:12px;margin-top:4px;color:var(--ink-2)}
.tile .d.up{color:var(--good);font-weight:600}
svg{width:100%;height:auto;display:block}
svg text{font-family:inherit;fill:var(--ink)}
.label{font-size:13px;fill:var(--ink)}
.secondary{fill:var(--ink-2)}
.muted{fill:var(--muted)}
.small{font-size:11.5px}
.grid{stroke:var(--grid);stroke-width:1}
.axis{stroke:var(--axis);stroke-width:1}
table{border-collapse:collapse;width:100%;font-size:13.5px;margin-top:8px}
th{text-align:left;color:var(--ink-2);font-weight:600;font-size:12.5px}
th,td{padding:7px 10px;border-bottom:1px solid var(--grid)}
td.num{text-align:right;font-variant-numeric:tabular-nums}
.badge{font-size:12px;font-weight:600}
.badge.crit{color:#d03b3b}.badge.warn{color:#9a6a00}
@media (prefers-color-scheme: dark){.badge.warn{color:#fab219}}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12.5px;
        color:var(--ink-2);margin:6px 0 2px}
.legend .sw{display:inline-block;width:10px;height:10px;border-radius:3px;
            margin-right:5px;vertical-align:-1px}
#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--page);
     font-size:12.5px;padding:6px 9px;border-radius:7px;opacity:0;
     transition:opacity .08s;max-width:320px;z-index:9}
</style></head><body>
<main>
  <h1>HomeFAB 운영 대시보드</h1>
  <div class="sub">우리 집을 하나의 FAB처럼 — $plan_date 가동 계획 · 최근 30일 실적 기준</div>

  <div class="tiles">$tiles</div>

  <div class="card">
    <h2>내일 가동 스케줄 (생산계획)</h2>
    <div class="sub">배경 음영 = 시간대별 전력 단가(진할수록 비쌈) · 가는 선 = 가동 허용 시간대 · 세탁기 → 건조기 선행 제약 반영</div>
    <div class="legend">$gantt_legend</div>
    $gantt
  </div>

  <div class="card">
    <h2>시간대별 계획 부하 (Capa 관리)</h2>
    <div class="sub">기저 부하 + 스케줄된 가전 부하의 합계 — 계약전력 한계 안에서 저원가 구간에 부하를 배치</div>
    $load
  </div>

  <div class="card">
    <h2>센서 모니터링 · 이상 감지 (Risk/Issue 관리)</h2>
    <div class="sub">시각대별 관리도(3σ) 기준 이상치 검출 — 최근 7일</div>
    $sensor_temp
    $sensor_hum
  </div>

  <div class="card">
    <h2>자재 재고 현황 (자재관리)</h2>
    $inventory
    <h2 style="margin-top:18px">구매요청(PR) 리스트</h2>
    $pr_table
  </div>

  <div class="card">
    <h2>이상 감지 알람 이력</h2>
    $alarm_table
  </div>

  <div class="sub" style="margin-top:14px">HomeFAB v$version ·
    전 지표는 SQLite 수불/센서/가동 실적에서 산출 · 시뮬레이션/실측 겸용</div>
</main>
<div id="tip"></div>
<script>
const tip = document.getElementById('tip');
document.querySelectorAll('.tip').forEach(el => {
  el.addEventListener('mousemove', e => {
    tip.textContent = el.dataset.tip;
    tip.style.opacity = 1;
    tip.style.left = Math.min(e.clientX + 14, innerWidth - 330) + 'px';
    tip.style.top = (e.clientY + 16) + 'px';
  });
  el.addEventListener('mouseleave', () => tip.style.opacity = 0);
});
</script>
</body></html>
""")


def _tiles(k: Kpis) -> str:
    saving = k.baseline_cost - k.plan_cost
    tiles = [
        ("내일 전기료 (계획)", _fmt_won(k.plan_cost),
         f"관성 운전 {_fmt_won(k.baseline_cost)} 대비 −{_fmt_won(saving)} "
         f"({k.saving_pct:g}%)", "up"),
        ("피크 부하율", f"{k.peak_util_pct:g}%",
         f"계약전력 {PEAK_LIMIT_KW:g}kW 기준", ""),
        ("설비 가동률", f"{k.utilization_pct:g}%", "가동시간 / 허용시간", ""),
        ("발주 필요 자재", f"{k.order_items}건",
         f"결품 위험 {k.urgent_items}건", ""),
        ("이상 감지 (30일)", f"{k.anomaly_count}건",
         f"심각 {k.critical_anomalies}건", ""),
    ]
    return "".join(
        f'<div class="tile"><div class="k">{t}</div><div class="v">{v}</div>'
        f'<div class="d {cls}">{d}</div></div>'
        for t, v, d, cls in tiles)


def _gantt_legend() -> str:
    return "".join(
        f'<span><span class="sw" style="background:var(--series-{i + 1})"></span>'
        f'{APPLIANCES[key].name}</span>'
        for i, key in enumerate(APPLIANCE_ORDER))


def _pr_table(prs: list[dict]) -> str:
    if not prs:
        return '<div class="sub">발주 필요 품목이 없습니다.</div>'
    head = ("<tr><th>품목</th><th>현재고</th><th>발주점</th><th>권장 발주량</th>"
            "<th style='text-align:right'>발주 금액</th><th>리드타임</th><th>상태</th></tr>")
    rows = []
    for p in prs:
        badge = ('<span class="badge crit">⚠ 긴급(결품 위험)</span>' if p["긴급"]
                 else '<span class="badge warn">발주 필요</span>')
        rows.append(
            f"<tr><td>{p['품목']}</td><td>{p['현재고']}</td><td>{p['발주점']}</td>"
            f"<td>{p['권장 발주량']}</td><td class='num'>{p['발주 금액']:,}원</td>"
            f"<td>{p['리드타임']}</td><td>{badge}</td></tr>")
    return f"<table>{head}{''.join(rows)}</table>"


def _alarm_table() -> str:
    conn = db.connect()
    rows = conn.execute(
        "SELECT * FROM anomalies ORDER BY ts DESC LIMIT 10").fetchall()
    conn.close()
    if not rows:
        return '<div class="sub">감지된 이상이 없습니다.</div>'
    head = ("<tr><th>시각</th><th>항목</th><th style='text-align:right'>측정값</th>"
            "<th style='text-align:right'>편차</th><th>내용</th><th>등급</th></tr>")
    names = {"temp_c": "온도", "humidity": "습도", "power_kw": "전력"}
    body = []
    for r in rows:
        badge = ('<span class="badge crit">⚠ 심각</span>'
                 if r["severity"] == "critical"
                 else '<span class="badge warn">경고</span>')
        body.append(
            f"<tr><td>{r['ts'][:16].replace('T', ' ')}</td>"
            f"<td>{names[r['metric']]}</td><td class='num'>{r['value']:g}</td>"
            f"<td class='num'>{r['zscore']:+.1f}σ</td>"
            f"<td>{html.escape(r['note'])}</td><td>{badge}</td></tr>")
    return f"<table>{head}{''.join(body)}</table>"


def render(schedule: ScheduleResult, items: list[ItemStatus], kpis: Kpis,
           out_path: Path | None = None) -> Path:
    from . import __version__
    out_path = out_path or OUT_DIR / "dashboard.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    html_doc = PAGE.substitute(
        plan_date=(date.today() + timedelta(days=1)).strftime("%Y-%m-%d"),
        tiles=_tiles(kpis),
        gantt_legend=_gantt_legend(),
        gantt=_gantt_svg(schedule),
        load=_load_svg(schedule),
        sensor_temp=_sensor_panel("temp_c", "실내 온도 (°C)", "°"),
        sensor_hum=_sensor_panel("humidity", "실내 습도 (%)", "%"),
        inventory=_inventory_svg(items),
        pr_table=_pr_table(purchase_requests(items)),
        alarm_table=_alarm_table(),
        version=__version__,
    )
    out_path.write_text(html_doc, encoding="utf-8")
    return out_path
