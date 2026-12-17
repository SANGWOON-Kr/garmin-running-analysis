#!/usr/bin/env python3
"""Build a self-contained Garmin running dashboard (HTML) and Excel report."""
import argparse, json, os, math
from pathlib import Path
from datetime import datetime
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.chart import LineChart, Reference
from openpyxl.utils import get_column_letter

def read_json(path):
    if not path or not Path(path).exists():
        return {}
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}

def first(d, keys, default=None):
    if not isinstance(d, dict): return default
    for k in keys:
        if d.get(k) is not None: return d[k]
    return default

def as_num(v):
    try: return float(v)
    except (TypeError, ValueError): return None

def activities_from(data):
    if isinstance(data, list): return data
    if not isinstance(data, dict): return []
    for k in ("activities", "activity_list", "runs", "workouts"):
        if isinstance(data.get(k), list): return data[k]
    return []

def normalize(a):
    date = first(a, ["startTimeLocal","start_time_local","startDate","date","startTime"])
    if isinstance(date, (int,float)):
        date = datetime.fromtimestamp(date).strftime("%Y-%m-%d")
    date = str(date or "")[:10]
    dist = as_num(first(a, ["distance","distanceMeters","distance_m"]))
    if dist is not None and dist > 1000: dist /= 1000
    dur = as_num(first(a, ["duration","durationSeconds","elapsedDuration","movingDuration"]))
    if dur is not None and dur > 1000: dur /= 1000
    pace = dur/60/dist if dur and dist and dist > 0 else None
    return {
        "date": date,
        "name": first(a, ["activityName","name","activityType"], "Run"),
        "km": dist,
        "minutes": dur/60 if dur else None,
        "pace": pace,
        "hr": as_num(first(a, ["averageHR","avgHeartRate","average_heart_rate"])),
        "max_hr": as_num(first(a, ["maxHR","maxHeartRate"])),
        "load": as_num(first(a, ["trainingLoad","activityTrainingLoad","training_load"])),
        "effect": first(a, ["trainingEffectLabel","trainingEffect","effect"], ""),
        "vo2": as_num(first(a, [" vo2Max","vo2Max","vo2max"])),
    }

def fmt(v, digits=1):
    return "—" if v is None else f"{v:.{digits}f}"

def main():
    p=argparse.ArgumentParser()
    p.add_argument("analysis", help="path to garmin_analysis.json")
    p.add_argument("--coach", default="data/coach/latest/coach_report.json")
    p.add_argument("--out", default="data/reports")
    args=p.parse_args()
    raw=read_json(args.analysis); coach=read_json(args.coach)
    rows=[normalize(x) for x in activities_from(raw)]
    rows=[x for x in rows if x["date"] and x["km"] is not None]
    rows.sort(key=lambda x:x["date"])
    today=rows[-1]["date"] if rows else datetime.now().strftime("%Y-%m-%d")
    out=Path(args.out); out.mkdir(parents=True,exist_ok=True)
    xlsx=out/"garmin_running_report.xlsx"
    html=out/"index.html"

    # Excel: activities, summary, coach report
    wb=Workbook(); ws=wb.active; ws.title="러닝기록"
    headers=["날짜","활동","거리(km)","운동시간(min)","평균페이스(min/km)","평균심박","최대심박","훈련부하","훈련효과","VO₂max"]
    ws.append(headers)
    for r in rows:
        ws.append([r["date"],r["name"],r["km"],r["minutes"],r["pace"],r["hr"],r["max_hr"],r["load"],r["effect"],r["vo2"]])
    for c in ws[1]:
        c.font=Font(bold=True,color="FFFFFF"); c.fill=PatternFill("solid",fgColor="1F4E78")
    ws.freeze_panes="A2"; ws.auto_filter.ref=ws.dimensions
    for col,width in enumerate([14,22,12,16,20,12,12,14,20,12],1):
        ws.column_dimensions[get_column_letter(col)].width=width
    for row in ws.iter_rows(min_row=2):
        for c in row: c.alignment=Alignment(vertical="center")
        for idx in (3,4,5,6,7,8,10):
            row[idx-1].number_format="0.00"
    sm=wb.create_sheet("요약")
    sm.append(["항목","값"])
    sm.append(["분석 기준일",today])
    for period in (7,14,30):
        subset=[r for r in rows if r["date"] and (datetime.strptime(today,"%Y-%m-%d")-datetime.strptime(r["date"],"%Y-%m-%d")).days < period]
        sm.append([f"최근 {period}일 거리(km)",round(sum(r["km"] or 0 for r in subset),2)])
        sm.append([f"최근 {period}일 러닝일",len(set(r["date"] for r in subset))])
        sm.append([f"최근 {period}일 훈련부하",round(sum(r["load"] or 0 for r in subset),1)])
    for c in sm[1]:
        c.font=Font(bold=True,color="FFFFFF"); c.fill=PatternFill("solid",fgColor="1F4E78")
    sm.column_dimensions["A"].width=28; sm.column_dimensions["B"].width=22
    co=wb.create_sheet("코칭리포트")
    co.append(["항목","내용"])
    for k,v in (coach.items() if isinstance(coach,dict) else []):
        co.append([str(k),json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else str(v)])
    for c in co[1]:
        c.font=Font(bold=True,color="FFFFFF"); c.fill=PatternFill("solid",fgColor="1F4E78")
    co.column_dimensions["A"].width=28; co.column_dimensions["B"].width=100
    wb.save(xlsx)

    # Inline chart as SVG, no external libraries needed
    vals=[r["km"] for r in rows[-30:]]
    maxv=max(vals or [1]) or 1
    points=" ".join(f"{20+i*900/max(1,len(vals)-1):.1f},{150-(v/maxv)*120:.1f}" for i,v in enumerate(vals))
    coach_text=json.dumps(coach,ensure_ascii=False,indent=2)
    latest=rows[-1] if rows else {}
    recent7=[r for r in rows if (datetime.strptime(today,"%Y-%m-%d")-datetime.strptime(r["date"],"%Y-%m-%d")).days<7]
    recent14=[r for r in rows if (datetime.strptime(today,"%Y-%m-%d")-datetime.strptime(r["date"],"%Y-%m-%d")).days<14]
    recent30=[r for r in rows if (datetime.strptime(today,"%Y-%m-%d")-datetime.strptime(r["date"],"%Y-%m-%d")).days<30]
    md=first(coach,["recommendation","next_training","nextWorkout","next_workout"],"코칭 권고는 coach_report.md에서 확인하세요.")
    html_content=f"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Garmin 러닝 대시보드</title><style>
body{{font-family:Arial,'Malgun Gothic',sans-serif;background:#f4f7fb;color:#172033;margin:0;padding:24px}}
h1{{margin-top:0}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px}}
.card{{background:white;border-radius:12px;padding:18px;box-shadow:0 2px 8px #0001}}.num{{font-size:28px;font-weight:bold;margin-top:8px}}
table{{width:100%;border-collapse:collapse;background:white}}th,td{{padding:9px;border-bottom:1px solid #e5eaf0;text-align:left}}th{{background:#1f4e78;color:white}}
small{{color:#657084}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:white;padding:16px;border-radius:12px}}
</style></head><body><h1>Garmin 러닝 대시보드</h1><small>마지막 데이터 날짜: {today} · 데이터 기반 자동 생성</small>
<div class="grid">
<div class="card">최근 7일 거리<div class="num">{sum(r['km'] or 0 for r in recent7):.1f} km</div></div>
<div class="card">최근 14일 거리<div class="num">{sum(r['km'] or 0 for r in recent14):.1f} km</div></div>
<div class="card">최근 30일 거리<div class="num">{sum(r['km'] or 0 for r in recent30):.1f} km</div></div>
<div class="card">최근 러닝<div class="num">{fmt(latest.get('km'))} km</div><small>페이스 {fmt(latest.get('pace'),2)} min/km · HR {fmt(latest.get('hr'),0)}</small></div>
</div><h2>최근 30회 거리 추세</h2><div class="card"><svg viewBox="0 0 940 180" width="100%" role="img"><polyline points="{points}" fill="none" stroke="#2f80ed" stroke-width="4"/></svg><small>각 점은 러닝 활동 1회, Y축은 거리(km)</small></div>
<h2>최근 러닝 기록</h2><div style="overflow:auto"><table><tr><th>날짜</th><th>활동</th><th>거리</th><th>페이스</th><th>평균 HR</th><th>부하</th><th>효과</th></tr>
{''.join(f"<tr><td>{r['date']}</td><td>{r['name']}</td><td>{fmt(r['km'])} km</td><td>{fmt(r['pace'],2)}</td><td>{fmt(r['hr'],0)}</td><td>{fmt(r['load'])}</td><td>{r['effect']}</td></tr>" for r in rows[-20:])}
</table></div><h2>코칭 리포트 데이터</h2><pre>{coach_text}</pre>
<p><small>규칙 기반 코칭 참고자료이며 의료 진단이 아닙니다.</small></p></body></html>"""
    html.write_text(html_content,encoding="utf-8")
    print(f"Created: {html}")
    print(f"Created: {xlsx}")

if __name__=="__main__": main()
