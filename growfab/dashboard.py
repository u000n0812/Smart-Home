"""운영 대시보드(HTML) 생성 — 시스템 기반 생산체계 구축에 대응.

외부 라이브러리 없이 인라인 SVG로 차트를 그려 단일 HTML 파일을 만든다.
라즈베리파이에서 매일 아침 생성해 파일 하나로 열람할 수 있다.

구성:
- KPI 스탯 타일 (수확 계획 / 납기 준수율 / 수율 / 원가 / Capa / 발주)
- 트레이 Lot 진도 보드 (공정 단계 · D+n · 납기 리스크)
- 향후 14일 Capa 간트 (재배 중 + 계획 Lot)
- 오늘의 제어 스케줄 (일출 연동 LED 광주기 · 급수)
- Lot별 수율 실적 (표준 수율 대비, 저온 이벤트 영향 가시화)
- 챔버 환경 관리도 (온습도 3σ 이상 마커)
- MRP 자재 수급표 + 구매요청(PR) 리스트, 이상 알람 이력
"""

import html
from datetime import date, datetime, timedelta
from pathlib import Path
from string import Template

from . import db, lots
from .config import TRAY_SLOTS, VARIETIES
from .control import ControlSchedule
from .kpi import Kpis
from .mrp import MrpLine
from .planner import PlannedLot

OUT_DIR = Path(__file__).resolve().parent.parent / "output"

# 카테고리 팔레트 (검증 완료, 슬롯 순서 고정) — 품종별 색상
VARIETY_SLOT = {"radish": 1, "broccoli": 2, "barley": 3}
STATUS = {"warning": "#fab219", "critical": "#d03b3b"}

GANTT_DAYS = 14
ENV_DAYS = 16


def _var_color(key: str) -> str:
    return f"var(--series-{VARIETY_SLOT[key]})"


# ---------------------------------------------------------------------------
# 차트
# ---------------------------------------------------------------------------
def _gantt_svg(active: list[lots.LotProgress], planned: list[PlannedLot],
               today: date) -> str:
    x0, x1 = 90, 930
    per_day = (x1 - x0) / GANTT_DAYS
    row_h, top = 42, 26
    height = top + TRAY_SLOTS * row_h + 30

    def sx(d: date) -> float:
        return x0 + max(0, min((d - today).days, GANTT_DAYS)) * per_day

    parts = [f'<svg viewBox="0 0 960 {height}" role="img" '
             f'aria-label="향후 14일 트레이 점유 계획">']
    # 날짜 그리드/축
    for i in range(0, GANTT_DAYS + 1, 2):
        d = today + timedelta(days=i)
        x = x0 + i * per_day
        parts.append(f'<line x1="{x:.1f}" y1="{top - 6}" x2="{x:.1f}" '
                     f'y2="{top + TRAY_SLOTS * row_h + 4}" class="grid"/>')
        parts.append(f'<text x="{x:.1f}" y="{height - 8}" text-anchor="middle" '
                     f'class="muted small">{d.month}/{d.day}</text>')
    parts.append(f'<text x="{x0:.1f}" y="{top - 10}" class="secondary small">오늘</text>')

    blocks: list[tuple[int, date, date, str, str, str]] = []
    for l in active:
        tip = (f"{l.lot_id} · {l.variety_name} · {l.stage} D+{l.day} · "
               f"수확 예정 {l.plan_harvest.month}/{l.plan_harvest.day}")
        blocks.append((l.tray, today, l.plan_harvest, l.variety, tip, "재배 중"))
    for p in planned:
        v = VARIETIES[p.variety]
        tip = (f"{p.lot_id} · {v.name} · 파종 계획 {p.sow_date.month}/{p.sow_date.day} · "
               f"수확 {p.harvest_date.month}/{p.harvest_date.day}"
               + (f" · 납기 {p.delay_days}일 지연" if p.delay_days else ""))
        blocks.append((p.tray, p.sow_date, p.harvest_date, p.variety, tip, "계획"))

    for tray in range(1, TRAY_SLOTS + 1):
        y = top + (tray - 1) * row_h
        parts.append(f'<text x="{x0 - 12}" y="{y + row_h / 2 + 4}" text-anchor="end" '
                     f'class="label">트레이 {tray}</text>')
        parts.append(f'<line x1="{x0}" y1="{y + row_h / 2}" x2="{x1}" '
                     f'y2="{y + row_h / 2}" class="grid"/>')
    for tray, b_start, b_end, variety, tip, kind in blocks:
        if b_end <= today or b_start >= today + timedelta(days=GANTT_DAYS):
            continue
        y = top + (tray - 1) * row_h + (row_h - 24) / 2
        bx, bx2 = sx(b_start), sx(b_end)
        w = max(bx2 - bx - 2, 6)  # 2px 서피스 갭
        dash = ' stroke-dasharray="none" opacity="0.55"' if kind == "계획" else ""
        parts.append(
            f'<rect class="tip" data-tip="{html.escape(tip)}" x="{bx:.1f}" y="{y:.1f}" '
            f'width="{w:.1f}" height="24" rx="4" fill="{_var_color(variety)}"{dash}/>')
        if w > 70:
            name = VARIETIES[variety].name
            if kind == "계획":  # 반투명 블록 → 잉크 텍스트가 명도 대비 확보
                fill = "var(--ink)"
            else:  # 채도 높은 블록 → 슬롯 명도에 따라 흰색/잉크 선택
                fill = "#ffffff" if VARIETY_SLOT[variety] != 3 else "#0b0b0b"
            parts.append(f'<text x="{bx + 8:.1f}" y="{y + 16:.1f}" '
                         f'style="fill:{fill}" class="small">{name}'
                         f'{" (계획)" if kind == "계획" else ""}</text>')
    parts.append("</svg>")
    return "".join(parts)


def _yield_svg(harvested: list[dict]) -> str:
    if not harvested:
        return '<div class="sub">수확 실적이 아직 없습니다.</div>'
    recs = harvested[-16:]
    x0, x1, top, bottom, height = 60, 930, 30, 200, 240
    y_max = 125.0

    def sy(pct: float) -> float:
        return bottom - min(pct, y_max) / y_max * (bottom - top)

    parts = [f'<svg viewBox="0 0 960 {height}" role="img" '
             f'aria-label="Lot별 수율 달성률">']
    for g in (50, 100):
        cls = "axis" if g == 100 else "grid"
        parts.append(f'<line x1="{x0}" y1="{sy(g):.1f}" x2="{x1}" y2="{sy(g):.1f}" '
                     f'class="{cls}"/>'
                     f'<text x="{x0 - 8}" y="{sy(g) + 4:.1f}" text-anchor="end" '
                     f'class="muted small">{g}%</text>')
    parts.append(f'<text x="{x1}" y="{sy(100) - 6:.1f}" text-anchor="end" '
                 f'class="secondary small">표준 수율 100%</text>')

    slot_w = (x1 - x0) / len(recs)
    bw = min(24, slot_w - 8)
    for i, h in enumerate(recs):
        v = VARIETIES[h["variety"]]
        pct = h["yield_g"] / v.expected_yield_g * 100
        bx = x0 + i * slot_w + (slot_w - bw) / 2
        y = sy(pct)
        hd = date.fromisoformat(h["harvest_date"])
        tip = (f"{h['id']} · {v.name} · {h['yield_g']:g}g / 표준 {v.expected_yield_g:g}g "
               f"({pct:.0f}%) · 수확 {hd.month}/{hd.day}")
        parts.append(
            f'<path class="tip" data-tip="{html.escape(tip)}" '
            f'd="M{bx:.1f},{bottom} V{y + 4:.1f} Q{bx:.1f},{y:.1f} {bx + 4:.1f},{y:.1f} '
            f'H{bx + bw - 4:.1f} Q{bx + bw:.1f},{y:.1f} {bx + bw:.1f},{y + 4:.1f} '
            f'V{bottom} Z" fill="{_var_color(h["variety"])}"/>')
        if pct < 85:  # 이벤트 영향 Lot 표시
            parts.append(f'<circle cx="{bx + bw / 2:.1f}" cy="{y - 12:.1f}" r="4" '
                         f'fill="{STATUS["warning"]}"/>')
            parts.append(f'<text x="{bx + bw / 2:.1f}" y="{y - 20:.1f}" '
                         f'text-anchor="middle" class="secondary small">⚠</text>')
        if i % 2 == 0:
            parts.append(f'<text x="{bx + bw / 2:.1f}" y="{height - 8}" '
                         f'text-anchor="middle" class="muted small">'
                         f'{hd.month}/{hd.day}</text>')
    parts.append(f'<line x1="{x0}" y1="{bottom}" x2="{x1}" y2="{bottom}" class="axis"/>')
    parts.append("</svg>")
    return "".join(parts)


def _env_panel(metric: str, title: str, unit: str, today: date) -> str:
    conn = db.connect()
    since = (today - timedelta(days=ENV_DAYS)).isoformat()
    rows = conn.execute(
        "SELECT ts, value FROM sensor_readings WHERE metric = ? AND ts >= ? "
        "ORDER BY ts", (metric, since)).fetchall()
    marks = conn.execute(
        "SELECT ts, value, severity, note FROM anomalies "
        "WHERE metric = ? AND ts >= ?", (metric, since)).fetchall()
    conn.close()
    if not rows:
        return ""

    x0, x1, top, bottom, height = 60, 924, 24, 140, 176
    values = [r["value"] for r in rows]
    vmin, vmax = min(values), max(values)
    pad = (vmax - vmin) * 0.12 or 1

    def sx(i: int) -> float:
        return x0 + i / max(len(rows) - 1, 1) * (x1 - x0)

    def sy(v: float) -> float:
        return bottom - (v - vmin + pad) / (vmax - vmin + 2 * pad) * (bottom - top)

    ts_index = {r["ts"]: i for i, r in enumerate(rows)}
    pts = " ".join(f"{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(values))

    parts = [f'<svg viewBox="0 0 960 {height}" role="img" aria-label="{title} 추이">']
    parts.append(f'<text x="{x0}" y="14" class="label">{title}</text>')
    for frac in (0.25, 0.75):
        v = vmin + (vmax - vmin) * frac
        parts.append(f'<line x1="{x0}" y1="{sy(v):.1f}" x2="{x1}" y2="{sy(v):.1f}" '
                     f'class="grid"/>'
                     f'<text x="{x0 - 8}" y="{sy(v) + 4:.1f}" text-anchor="end" '
                     f'class="muted small">{v:.0f}{unit}</text>')
    parts.append(f'<polyline points="{pts}" fill="none" stroke="var(--series-1)" '
                 f'stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
    for i, r in enumerate(rows):
        if r["ts"].endswith("T00:00:00"):
            d = datetime.fromisoformat(r["ts"]).date()
            if (today - d).days % 2 == 0:
                parts.append(f'<text x="{sx(i):.1f}" y="{height - 8}" '
                             f'text-anchor="middle" class="muted small">'
                             f'{d.month}/{d.day}</text>')
    shown_label = False
    for m in marks:
        i = ts_index.get(m["ts"])
        if i is None:
            continue
        cx, cy = sx(i), sy(m["value"])
        tip = f'{m["ts"][5:16].replace("T", " ")} · {m["note"]}'
        parts.append(
            f'<circle class="tip" data-tip="{html.escape(tip)}" cx="{cx:.1f}" '
            f'cy="{cy:.1f}" r="5" fill="{STATUS[m["severity"]]}" '
            f'stroke="var(--surface-1)" stroke-width="2"/>')
        if m["severity"] == "critical" and not shown_label:
            shown_label = True  # 이벤트 클러스터당 라벨 1개만 (라벨 홍수 방지)
            parts.append(f'<text x="{cx:.1f}" y="{cy - 10:.1f}" text-anchor="middle" '
                         f'class="secondary small">⚠ 이상</text>')
    parts.append("</svg>")
    return "".join(parts)


# ---------------------------------------------------------------------------
# 표/보드
# ---------------------------------------------------------------------------
def _tray_board(active: list[lots.LotProgress]) -> str:
    if not active:
        return '<div class="sub">재배 중인 Lot이 없습니다.</div>'
    head = ("<tr><th>트레이</th><th>Lot</th><th>품종</th><th>공정 단계</th>"
            "<th>진도</th><th>수확 예정</th><th>납기</th><th>상태</th></tr>")
    body = []
    for l in sorted(active, key=lambda x: x.tray):
        status = ('<span class="badge crit">⚠ 납기 지연</span>' if l.late
                  else '<span class="badge ok">정상</span>')
        body.append(
            f"<tr><td>{l.tray}</td><td>{l.lot_id}</td><td>"
            f'<span class="sw" style="background:{_var_color(l.variety)}"></span>'
            f"{l.variety_name}</td>"
            f"<td>{l.stage} (D+{l.day}/{l.lead_time})</td>"
            f"<td class='num'>{l.progress_pct}%</td>"
            f"<td>{l.plan_harvest.month}/{l.plan_harvest.day}</td>"
            f"<td>{l.due_date.month}/{l.due_date.day}</td><td>{status}</td></tr>")
    return f"<table>{head}{''.join(body)}</table>"


def _control_card(ctrl: ControlSchedule) -> str:
    waterings = " · ".join(f"{t.strftime('%H:%M')} ({ml}ml)"
                           for t, ml in ctrl.waterings)
    return (f'<div class="ctrl"><span>☀ 일출 연동 LED</span> '
            f'{ctrl.led_on.strftime("%H:%M")} 점등 → '
            f'{ctrl.led_off.strftime("%H:%M")} 소등 (광주기 {ctrl.photoperiod_h}h)'
            f'<span style="margin-left:18px">💧 급수</span> {waterings}</div>')


def _mrp_table(lines: list[MrpLine]) -> str:
    head = ("<tr><th>자재</th><th style='text-align:right'>계획 소요</th>"
            "<th style='text-align:right'>안전재고</th>"
            "<th style='text-align:right'>현재고</th>"
            "<th style='text-align:right'>순소요</th><th>발주(권장)</th>"
            "<th>발주 기한</th><th>상태</th></tr>")
    body = []
    for l in lines:
        if l.order_packs:
            badge = ('<span class="badge crit">⚠ 기한 임박</span>' if l.urgent
                     else '<span class="badge warn">발주 필요</span>')
            order = f"{l.order_packs}팩 · {l.order_amount:,}원"
            by = f"{l.order_by.month}/{l.order_by.day}" if l.order_by else "-"
        else:
            badge, order, by = '<span class="badge ok">충분</span>', "-", "-"
        body.append(
            f"<tr><td>{l.name}</td><td class='num'>{l.gross:g} {l.unit}</td>"
            f"<td class='num'>{l.safety:g}</td><td class='num'>{l.stock:g}</td>"
            f"<td class='num'>{l.net:g}</td><td>{order}</td><td>{by}</td>"
            f"<td>{badge}</td></tr>")
    return f"<table>{head}{''.join(body)}</table>"


def _alarm_table() -> str:
    conn = db.connect()
    rows = conn.execute(
        "SELECT * FROM anomalies ORDER BY ts DESC LIMIT 10").fetchall()
    conn.close()
    if not rows:
        return '<div class="sub">감지된 이상이 없습니다.</div>'
    head = ("<tr><th>시각</th><th>항목</th><th style='text-align:right'>측정값</th>"
            "<th style='text-align:right'>편차</th><th>내용</th><th>등급</th></tr>")
    names = {"temp_c": "온도", "humidity": "습도"}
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


def _tiles(k: Kpis) -> str:
    tiles = [
        ("이번 주 수확 계획", f"{k.week_harvest_g:g}g", "향후 7일, 표준 수율 기준", ""),
        ("납기 준수율", f"{k.otd_pct:g}%", "수확 완료 Lot 기준", ""),
        ("수율 달성률", f"{k.yield_ach_pct:g}%", "실적 / 표준 수율", ""),
        ("생산원가", f"{k.cost_per_100g:,}원/100g",
         f"시중가 대비 −{k.market_saving_pct:g}%", "up"),
        ("Capa 가동률", f"{k.capa_util_pct:g}%", "최근 28일 트레이 기준", ""),
        ("자재 발주 필요", f"{k.order_items}건",
         f"기한 임박 {k.urgent_items}건 · 환경 이상 {k.anomaly_count}건", ""),
    ]
    return "".join(
        f'<div class="tile"><div class="k">{t}</div><div class="v">{v}</div>'
        f'<div class="d {cls}">{d}</div></div>'
        for t, v, d, cls in tiles)


def _legend() -> str:
    return "".join(
        f'<span><span class="sw" style="background:{_var_color(key)}"></span>'
        f'{VARIETIES[key].name}</span>' for key in VARIETY_SLOT)


# ---------------------------------------------------------------------------
# 페이지 템플릿
# ---------------------------------------------------------------------------
PAGE = Template("""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GrowFAB 운영 대시보드</title>
<style>
:root{
  --surface-1:#fcfcfb; --page:#f9f9f7; --ink:#0b0b0b; --ink-2:#52514e;
  --muted:#898781; --grid:#e1e0d9; --axis:#c3c2b7;
  --series-1:#2a78d6; --series-2:#1baf7a; --series-3:#eda100;
  --good:#006300; --border:rgba(11,11,11,.10);
}
@media (prefers-color-scheme: dark){
  :root{
    --surface-1:#1a1a19; --page:#0d0d0d; --ink:#ffffff; --ink-2:#c3c2b7;
    --muted:#898781; --grid:#2c2c2a; --axis:#383835;
    --series-1:#3987e5; --series-2:#199e70; --series-3:#c98500;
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
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));
       gap:12px;margin-top:20px}
.tile{background:var(--surface-1);border:1px solid var(--border);
      border-radius:12px;padding:14px 16px}
.tile .k{font-size:12.5px;color:var(--ink-2)}
.tile .v{font-size:24px;font-weight:600;margin-top:4px}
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
.badge.crit{color:#d03b3b}.badge.warn{color:#9a6a00}.badge.ok{color:var(--good)}
@media (prefers-color-scheme: dark){.badge.warn{color:#fab219}}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12.5px;
        color:var(--ink-2);margin:6px 0 2px}
.sw{display:inline-block;width:10px;height:10px;border-radius:3px;
    margin-right:5px;vertical-align:-1px}
.ctrl{font-size:13.5px;color:var(--ink-2);margin-top:6px}
.ctrl span{font-weight:600;color:var(--ink)}
#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--page);
     font-size:12.5px;padding:6px 9px;border-radius:7px;opacity:0;
     transition:opacity .08s;max-width:340px;z-index:9}
</style></head><body>
<main>
  <h1>GrowFAB 운영 대시보드</h1>
  <div class="sub">미니 스마트팜 양산관리 — $today 기준 · 트레이 $slots슬롯 라인</div>

  <div class="tiles">$tiles</div>

  <div class="card">
    <h2>트레이 Lot 진도 보드 (생산 진도 관리)</h2>
    $tray_board
    $control
  </div>

  <div class="card">
    <h2>향후 14일 Capa 계획 (파종 계획 · 트레이 점유)</h2>
    <div class="sub">진한 블록 = 재배 중 Lot · 반투명 블록 = 파종 계획 (수요 납기에서 리드타임 역산)</div>
    <div class="legend">$legend</div>
    $gantt
  </div>

  <div class="card">
    <h2>Lot별 수율 실적 (수율 관리)</h2>
    <div class="sub">표준 수율 대비 달성률 · ⚠ = 환경 이상(저온) 영향 Lot</div>
    <div class="legend">$legend</div>
    $yield_chart
  </div>

  <div class="card">
    <h2>챔버 환경 관리도 (SPC · Risk 관리)</h2>
    <div class="sub">시각대별 관리도(3σ) 기준 이상치 검출 — 최근 $env_days일</div>
    $env_temp
    $env_hum
  </div>

  <div class="card">
    <h2>자재 소요 계획 — MRP (자재관리)</h2>
    <div class="sub">향후 14일 파종 계획의 BOM 전개 · 발주 기한 = 최초 소요일 − 자재 리드타임</div>
    $mrp
  </div>

  <div class="card">
    <h2>환경 이상 알람 이력</h2>
    $alarms
  </div>

  <div class="sub" style="margin-top:14px">GrowFAB v$version ·
    전 지표는 SQLite Lot/수불/센서 실적에서 산출 · 시뮬레이션/실측 겸용</div>
</main>
<div id="tip"></div>
<script>
const tip = document.getElementById('tip');
document.querySelectorAll('.tip').forEach(el => {
  el.addEventListener('mousemove', e => {
    tip.textContent = el.dataset.tip;
    tip.style.opacity = 1;
    tip.style.left = Math.min(e.clientX + 14, innerWidth - 350) + 'px';
    tip.style.top = (e.clientY + 16) + 'px';
  });
  el.addEventListener('mouseleave', () => tip.style.opacity = 0);
});
</script>
</body></html>
""")


def render(planned_next: list[PlannedLot], mrp_lines: list[MrpLine], kpis: Kpis,
           ctrl: ControlSchedule, today: date | None = None,
           out_path: Path | None = None) -> Path:
    from . import __version__
    today = today or date.today()
    active = lots.active(today)
    out_path = out_path or OUT_DIR / "dashboard.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    html_doc = PAGE.substitute(
        today=today.strftime("%Y-%m-%d"),
        slots=TRAY_SLOTS,
        tiles=_tiles(kpis),
        tray_board=_tray_board(active),
        control=_control_card(ctrl),
        legend=_legend(),
        gantt=_gantt_svg(active, planned_next, today),
        yield_chart=_yield_svg(lots.harvested()),
        env_days=ENV_DAYS,
        env_temp=_env_panel("temp_c", "챔버 온도 (°C)", "°", today),
        env_hum=_env_panel("humidity", "챔버 습도 (%)", "%", today),
        mrp=_mrp_table(mrp_lines),
        alarms=_alarm_table(),
        version=__version__,
    )
    out_path.write_text(html_doc, encoding="utf-8")
    return out_path
