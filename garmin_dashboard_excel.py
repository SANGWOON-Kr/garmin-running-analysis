#!/usr/bin/env python3
"""Build a self-contained Garmin running dashboard (HTML) and Excel report."""
import argparse
import json
from pathlib import Path
from datetime import datetime
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter


def read_json(path):
    if not path or not Path(path).exists():
        return {}
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}


def num(value):
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def fmt(value, digits=1):
    return "—" if value is None else f"{value:.{digits}f}"


def get_activities(data):
    """The analysis JSON already stores normalized activity fields."""
    if isinstance(data, dict) and isinstance(data.get("activities"), list):
        return data["activities"]
    if isinstance(data, list):
        return data
    return []


def normalize_activity(item):
    date = str(item.get("date") or item.get("startTimeLocal") or "")[:10]
    km = num(item.get("distance_km"))
    if km is None:
        distance = num(item.get("distance") or item.get("distanceMeters"))
        km = distance / 1000 if distance and distance > 1000 else distance

    minutes = num(item.get("duration_min"))
    if minutes is None:
        duration = num(item.get("duration") or item.get("durationSeconds"))
        minutes = duration / 60 if duration and duration > 1000 else duration

    pace = num(item.get("pace_min_km"))
    if pace is None and km and minutes:
        pace = minutes / km

    return {
        "date": date,
        "name": item.get("name") or item.get("activityName") or item.get("type") or "러닝",
        "km": km,
        "minutes": minutes,
        "pace": pace,
        "hr": num(item.get("avg_hr") or item.get("averageHR") or item.get("avgHeartRate")),
        "max_hr": num(item.get("max_hr") or item.get("maxHR") or item.get("maxHeartRate")),
        "load": num(item.get("training_load") or item.get("trainingLoad") or item.get("training_load")),
        "effect": item.get("training_effect") or item.get("trainingEffectLabel") or item.get("effect") or "",
        "vo2": num(item.get("vo2max") or item.get("vo2Max")),
    }


def date_days_ago(date_str, today_str):
    try:
        return (datetime.strptime(today_str, "%Y-%m-%d") -
                datetime.strptime(date_str, "%Y-%m-%d")).days
    except Exception:
        return 99999


def coach_summary(coach):
    if not isinstance(coach, dict):
        return {}
    windows = coach.get("windows", {})
    summary = {}
    for key, label in (("7_days", "7일"), ("14_days", "14일"), ("30_days", "30일")):
        val = windows.get(key, {})
        if isinstance(val, dict):
            summary[label] = val
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("analysis", help="path to garmin_analysis.json")
    parser.add_argument("--coach", default="data/coach/latest/coach_report.json")
    parser.add_argument("--out", default="data/reports")
    args = parser.parse_args()

    raw = read_json(args.analysis)
    coach = read_json(args.coach)
    rows = [normalize_activity(x) for x in get_activities(raw)]
    rows = [r for r in rows if r["date"] and r["km"] is not None]
    rows.sort(key=lambda r: r["date"])

    today = str(raw.get("source_collected_at") or (rows[-1]["date"] if rows else datetime.now().strftime("%Y-%m-%d")))[:10]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    xlsx = out / "garmin_running_report.xlsx"
    html = out / "index.html"

    # Excel workbook: detailed runs, summary, coaching report
    wb = Workbook()
    ws = wb.active
    ws.title = "러닝기록"
    headers = ["날짜", "활동", "거리(km)", "운동시간(min)", "평균페이스(min/km)", "평균심박", "최대심박", "훈련부하", "훈련효과", "VO₂max"]
    ws.append(headers)
    for r in rows:
        ws.append([r["date"], r["name"], r["km"], r["minutes"], r["pace"], r["hr"], r["max_hr"], r["load"], r["effect"], r["vo2"]])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for i, width in enumerate([14, 32, 12, 16, 20, 12, 12, 14, 22, 12], 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="center")
        for idx in (3, 4, 5, 6, 7, 8, 10):
            row[idx - 1].number_format = "0.00"

    sm = wb.create_sheet("요약")
    sm.append(["항목", "값"])
    sm.append(["데이터 기준일", today])
    for period in (7, 14, 30):
        subset = [r for r in rows if 0 <= date_days_ago(r["date"], today) < period]
        sm.append([f"최근 {period}일 거리(km)", round(sum(r["km"] or 0 for r in subset), 2)])
        sm.append([f"최근 {period}일 러닝 횟수", len(subset)])
        sm.append([f"최근 {period}일 러닝일", len(set(r["date"] for r in subset))])
        sm.append([f"최근 {period}일 훈련부하", round(sum(r["load"] or 0 for r in subset), 1)])
    for cell in sm[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
    sm.column_dimensions["A"].width = 30
    sm.column_dimensions["B"].width = 24

    co = wb.create_sheet("코칭리포트")
    co.append(["항목", "내용"])
    for key, value in (coach.items() if isinstance(coach, dict) else []):
        co.append([str(key), json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)])
    for cell in co[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
    co.column_dimensions["A"].width = 30
    co.column_dimensions["B"].width = 100
    wb.save(xlsx)

    # Dashboard calculations from normalized activity list
    recent7 = [r for r in rows if 0 <= date_days_ago(r["date"], today) < 7]
    recent14 = [r for r in rows if 0 <= date_days_ago(r["date"], today) < 14]
    recent30 = [r for r in rows if 0 <= date_days_ago(r["date"], today) < 30]
    latest = rows[-1] if rows else {}
    chart_rows = rows[-30:]
    vals = [r["km"] for r in chart_rows]
    maxv = max(vals or [1]) or 1
    points = " ".join(
        f"{20 + i * 900 / max(1, len(vals)-1):.1f},{150 - (v/maxv)*120:.1f}"
        for i, v in enumerate(vals)
    )

    coach_windows = coach_summary(coach)
    coach_rec = coach.get("recommendation") or coach.get("next_training") or coach.get("nextWorkout") or coach.get("next_workout") or "코칭 권고가 리포트에 없습니다."
    coach_status = coach.get("status") or coach.get("training_status") or coach.get("summary") or "최근 러닝 데이터를 기반으로 한 규칙 기반 코칭 리포트입니다."
    coach_vo2 = coach.get("vo2max") or coach.get("vo2_max") or {}
    coach_json = json.dumps(coach, ensure_ascii=False, indent=2)

    recent_table = "".join(
        f"<tr><td>{r['date']}</td><td>{r['name']}</td><td>{fmt(r['km'])} km</td>"
        f"<td>{fmt(r['pace'],2)}</td><td>{fmt(r['hr'],0)}</td><td>{fmt(r['load'])}</td><td>{r['effect']}</td></tr>"
        for r in rows[-20:][::-1]
    )
    coach_window_html = ""
    for label, val in coach_windows.items():
        distance = val.get("distance_km", val.get("distance", "—"))
        run_days = val.get("running_days", val.get("run_days", "—"))
        load = val.get("training_load", val.get("load", "—"))
        coach_window_html += f"<div class='card'><b>코칭 {label}</b><p>거리: {distance} km</p><p>러닝일: {run_days}</p><p>부하: {load}</p></div>"

    html_content = f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Garmin 러닝 대시보드</title><style>
body{{font-family:Arial,'Malgun Gothic',sans-serif;background:#f4f7fb;color:#172033;margin:0;padding:24px}}
h1{{margin-top:0}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px}}
.card{{background:white;border-radius:12px;padding:18px;box-shadow:0 2px 8px #0001;margin-bottom:14px}}
.num{{font-size:28px;font-weight:bold;margin-top:8px}}table{{width:100%;border-collapse:collapse;background:white}}
th,td{{padding:9px;border-bottom:1px solid #e5eaf0;text-align:left}}th{{background:#1f4e78;color:white}}
small{{color:#657084}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:white;padding:16px;border-radius:12px}}
</style></head><body>
<h1>Garmin 러닝 대시보드</h1><small>데이터 기준일: {today} · 총 러닝 기록 {len(rows)}회 · 자동 생성</small>
<div class="grid">
<div class="card">최근 7일 거리<div class="num">{sum(r['km'] or 0 for r in recent7):.1f} km</div><small>{len(recent7)}회 러닝</small></div>
<div class="card">최근 14일 거리<div class="num">{sum(r['km'] or 0 for r in recent14):.1f} km</div><small>{len(recent14)}회 러닝</small></div>
<div class="card">최근 30일 거리<div class="num">{sum(r['km'] or 0 for r in recent30):.1f} km</div><small>{len(recent30)}회 러닝</small></div>
<div class="card">최근 러닝<div class="num">{fmt(latest.get('km'))} km</div><small>페이스 {fmt(latest.get('pace'),2)} min/km · HR {fmt(latest.get('hr'),0)}</small></div>
</div>
<h2>최근 30회 거리 추세</h2><div class="card"><svg viewBox="0 0 940 180" width="100%" role="img"><polyline points="{points}" fill="none" stroke="#2f80ed" stroke-width="4"/></svg><small>각 점은 러닝 활동 1회, Y축은 거리(km)</small></div>
<h2>최근 러닝 기록</h2><div style="overflow:auto"><table><tr><th>날짜</th><th>활동</th><th>거리</th><th>페이스</th><th>평균 HR</th><th>부하</th><th>효과</th></tr>{recent_table}</table></div>
<h2>코칭 요약</h2><div class="card"><b>훈련 상태</b><p>{coach_status}</p><b>다음 훈련 권고</b><p>{coach_rec}</p></div>
<div class="grid">{coach_window_html}</div>
<h2>세부 코칭 데이터</h2><details><summary>JSON 원문 펼치기</summary><pre>{coach_json}</pre></details>
<p><small>규칙 기반 코칭 참고자료이며 의료 진단이 아닙니다.</small></p>
</body></html>"""
    html.write_text(html_content, encoding="utf-8")
    print(f"Created: {html}")
    print(f"Created: {xlsx}")
    print(f"Activities included: {len(rows)}")


if __name__ == "__main__":
    main()
