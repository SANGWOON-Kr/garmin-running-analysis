#!/usr/bin/env python3
"""Build a self-contained Garmin running dashboard (HTML) and readable Excel report."""
import argparse, json
from pathlib import Path
from datetime import datetime, date
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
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
    date_value = first(a, ["startTimeLocal","start_time_local","startDate","date","startTime"])
    if isinstance(date_value, (int,float)):
        date_value = datetime.fromtimestamp(date_value).strftime("%Y-%m-%d")
    date_value = str(date_value or "")[:10]
    dist = as_num(first(a, ["distance","distanceMeters","distance_m","distance_km"]))
    if dist is not None and dist > 1000: dist /= 1000
    dur = as_num(first(a, ["duration","durationSeconds","elapsedDuration","movingDuration","duration_min"]))
    if dur is not None and dur > 1000: dur /= 60
    pace = dur/dist if dur and dist and dist > 0 else as_num(first(a, ["pace_min_km","pace"]))
    if pace is not None and pace > 100: pace /= 60
    return {
        "date": date_value,
        "name": first(a, ["activityName","name","activityType"], "Run"),
        "km": dist,
        "minutes": dur,
        "pace": pace,
        "hr": as_num(first(a, ["averageHR","avgHeartRate","average_heart_rate","avg_hr"])),
        "max_hr": as_num(first(a, ["maxHR","maxHeartRate","max_hr"])),
        "load": as_num(first(a, ["trainingLoad","activityTrainingLoad","training_load"])),
        "effect": first(a, ["trainingEffectLabel","trainingEffect","effect"], ""),
        "vo2": as_num(first(a, ["vo2Max","vo2max"])),
    }

def fmt(v, digits=1, suffix=""):
    return "—" if v is None else f"{v:.{digits}f}{suffix}"

def date_diff_days(day1, day2):
    try:
        return (datetime.strptime(day1,"%Y-%m-%d") - datetime.strptime(day2,"%Y-%m-%d")).days
    except (ValueError, TypeError):
        return 99999

def style_header(ws, row=1):
    for c in ws[row]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F4E78")
        c.alignment = Alignment(vertical="center", wrap_text=True)
    ws.row_dimensions[row].height = 24

def main():
    p=argparse.ArgumentParser()
    p.add_argument("analysis", help="path to garmin_analysis.json")
    p.add_argument("--coach", default="data/coach/latest/coach_report.json")
    p.add_argument("--out", default="data/reports")
    args=p.parse_args()

    raw=read_json(args.analysis)
    coach=read_json(args.coach)
    rows=[normalize(x) for x in activities_from(raw)]
    rows=[x for x in rows if x["date"] and x["km"] is not None]
    rows.sort(key=lambda x:x["date"])
    today=rows[-1]["date"] if rows else datetime.now().strftime("%Y-%m-%d")
    out=Path(args.out); out.mkdir(parents=True,exist_ok=True)
    xlsx=out/"garmin_running_report.xlsx"
    html=out/"index.html"

    wb=Workbook()
    ws=wb.active; ws.title="러닝기록"
    headers=["날짜","활동","거리(km)","운동시간(min)","평균페이스(min/km)","평균심박","최대심박","훈련부하","훈련효과","VO₂max"]
    ws.append(headers)
    for r in rows:
        ws.append([r["date"],r["name"],r["km"],r["minutes"],r["pace"],r["hr"],r["max_hr"],r["load"],r["effect"],r["vo2"]])
    style_header(ws)
    ws.freeze_panes="A2"; ws.auto_filter.ref=ws.dimensions
    for col,width in enumerate([14,32,12,16,22,12,12,14,22,12],1):
        ws.column_dimensions[get_column_letter(col)].width=width
    for row in ws.iter_rows(min_row=2):
        for c in row: c.alignment=Alignment(vertical="center")
        for idx in (3,4,5,6,7,8,10):
            row[idx-1].number_format="0.00"

    sm=wb.create_sheet("요약")
    sm.append(["항목","값"])
    sm.append(["분석 기준일",today])
    for period in (7,14,30):
        subset=[r for r in rows if 0 <= date_diff_days(today,r["date"]) < period]
        sm.append([f"최근 {period}일 거리(km)",round(sum(r["km"] or 0 for r in subset),2)])
        sm.append([f"최근 {period}일 러닝일",len(set(r["date"] for r in subset))])
        sm.append([f"최근 {period}일 훈련부하",round(sum(r["load"] or 0 for r in subset),1)])
    style_header(sm)
    sm.column_dimensions["A"].width=28; sm.column_dimensions["B"].width=22

    # Human-readable coaching sheet instead of raw JSON blobs
    co=wb.create_sheet("코칭리포트")
    co.append(["구분","항목","내용"])
    generated=coach.get("generated_at","—") if isinstance(coach,dict) else "—"
    mode=coach.get("mode","규칙 기반 분석") if isinstance(coach,dict) else "규칙 기반 분석"
    period_end=coach.get("period_end",today) if isinstance(coach,dict) else today
    co.append(["기본정보","리포트 생성 시각",str(generated)])
    co.append(["기본정보","분석 종료일",str(period_end)])
    co.append(["기본정보","코칭 방식",str(mode)])

    windows=coach.get("windows",{}) if isinstance(coach,dict) else {}
    for label,key in [("최근 7일","7_days"),("최근 14일","14_days"),("최근 30일","30_days")]:
        w=windows.get(key,{}) if isinstance(windows,dict) else {}
        co.append(["훈련량",f"{label} 거리",fmt(as_num(w.get("distance_km")),2," km")])
        co.append(["훈련량",f"{label} 러닝일",fmt(as_num(w.get("running_days")),0," 일")])
        co.append(["훈련량",f"{label} 활동 횟수",fmt(as_num(w.get("sessions")),0," 회")])
        co.append(["훈련량",f"{label} 훈련부하",fmt(as_num(w.get("load")),1)])

    latest=coach.get("latest_activity",{}) if isinstance(coach,dict) else {}
    if isinstance(latest,dict) and latest:
        co.append(["최근 운동","날짜",str(latest.get("date","—"))])
        co.append(["최근 운동","활동",str(latest.get("name","—"))])
        co.append(["최근 운동","거리",fmt(as_num(latest.get("distance_km",latest.get("km"))),2," km")])
        co.append(["최근 운동","페이스",fmt(as_num(latest.get("pace_min_km",latest.get("pace"))),2," min/km")])
        co.append(["최근 운동","평균 심박",fmt(as_num(latest.get("avg_hr",latest.get("hr"))),0," bpm")])
        co.append(["최근 운동","훈련 효과",str(latest.get("label",latest.get("effect","—")))])

    vo2=coach.get("vo2max",{}) if isinstance(coach,dict) else {}
    if isinstance(vo2,dict) and vo2:
        co.append(["VO₂max","30일 전",fmt(as_num(vo2.get("start_30d")),1)])
        co.append(["VO₂max","최근 값",fmt(as_num(vo2.get("latest")),1)])
        change=as_num(vo2.get("change_30d"))
        co.append(["VO₂max","30일 변화",fmt(change,1, " 상승" if change and change>0 else " 하락" if change and change<0 else "")])

    hard=coach.get("hard_sessions_last_4_days",[]) if isinstance(coach,dict) else []
    if hard:
        co.append(["강도 훈련","최근 4일 강도 세션",""])
        for i,session in enumerate(hard,1):
            if isinstance(session,dict):
                details=" · ".join(str(session.get(k,"")) for k in ("date","name","label","load") if session.get(k) is not None)
            else: details=str(session)
            co.append(["강도 훈련",f"세션 {i}",details])

    nextwork=coach.get("next_workout",{}) if isinstance(coach,dict) else {}
    co.append(["다음 훈련","추천", ""])
    if isinstance(nextwork,dict):
        for k,label in [("recommendation","훈련 권고"),("intensity","강도"),("reason","이유")]:
            if nextwork.get(k):
                co.append(["다음 훈련",label,str(nextwork[k])])
    elif nextwork:
        co.append(["다음 훈련","훈련 권고",str(nextwork)])

    checks=coach.get("checks",[]) if isinstance(coach,dict) else []
    if checks:
        co.append(["컨디션 체크","확인 사항",""])
        for i,item in enumerate(checks,1):
            co.append(["컨디션 체크",f"확인 {i}",str(item)])

    notice=coach.get("notice","") if isinstance(coach,dict) else ""
    if notice:
        co.append(["참고","주의사항",str(notice)])

    style_header(co)
    co.freeze_panes="A2"
    co.auto_filter.ref=co.dimensions
    co.column_dimensions["A"].width=18
    co.column_dimensions["B"].width=26
    co.column_dimensions["C"].width=95
    for row in co.iter_rows(min_row=2):
        for cell in row:
            cell.alignment=Alignment(vertical="top",wrap_text=True)
        co.row_dimensions[row[0].row].height=30
    for row in range(2,co.max_row+1):
        if co.cell(row,1).value in ("다음 훈련","컨디션 체크","VO₂max"):
            co.cell(row,1).font=Font(bold=True,color="1F4E78")

    wb.save(xlsx)

    vals=[r["km"] for r in rows[-30:]]
    maxv=max(vals or [1]) or 1
    points=" ".join(f"{20+i*900/max(1,len(vals)-1):.1f},{150-(v/maxv)*120:.1f}" for i,v in enumerate(vals))
    coach_text=json.dumps(coach,ensure_ascii=False,indent=2)
    coach_windows=coach.get("windows",{}) if isinstance(coach,dict) else {}
    latest_coach=coach.get("latest_activity",{}) if isinstance(coach,dict) else {}
    vo2=coach.get("vo2max",{}) if isinstance(coach,dict) else {}
    hard_sessions=coach.get("hard_sessions_last_4_days",[]) if isinstance(coach,dict) else []
    next_coach=coach.get("next_workout",{}) if isinstance(coach,dict) else {}
    coach_checks=coach.get("checks",[]) if isinstance(coach,dict) else []
    coach_notice=coach.get("notice","") if isinstance(coach,dict) else ""
    latest=rows[-1] if rows else {}
    recent7=[r for r in rows if 0 <= date_diff_days(today,r["date"])<7]
    recent14=[r for r in rows if 0 <= date_diff_days(today,r["date"])<14]
    recent30=[r for r in rows if 0 <= date_diff_days(today,r["date"])<30]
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
</table></div><h2>훈련 코칭 리포트</h2>
<div class="grid">
<div class="card">최근 7일<div class="num">{fmt(as_num(coach_windows.get("7_days",{}).get("distance_km")),1)} km</div><small>{fmt(as_num(coach_windows.get("7_days",{}).get("running_days")),0)} 러닝일 · 부하 {fmt(as_num(coach_windows.get("7_days",{}).get("load")),0)}</small></div>
<div class="card">최근 14일<div class="num">{fmt(as_num(coach_windows.get("14_days",{}).get("distance_km")),1)} km</div><small>{fmt(as_num(coach_windows.get("14_days",{}).get("running_days")),0)} 러닝일 · 부하 {fmt(as_num(coach_windows.get("14_days",{}).get("load")),0)}</small></div>
<div class="card">최근 30일<div class="num">{fmt(as_num(coach_windows.get("30_days",{}).get("distance_km")),1)} km</div><small>{fmt(as_num(coach_windows.get("30_days",{}).get("running_days")),0)} 러닝일 · 부하 {fmt(as_num(coach_windows.get("30_days",{}).get("load")),0)}</small></div>
<div class="card">VO₂max 변화<div class="num">{fmt(as_num(vo2.get("latest")),1)}</div><small>30일 전 {fmt(as_num(vo2.get("start_30d")),1)} · 변화 {fmt(as_num(vo2.get("change_30d")),1)}</small></div>
</div>
<h3>최근 운동</h3><div class="card">
<p><b>{latest_coach.get("date","—")} · {latest_coach.get("name","—")}</b></p>
<p>거리 <b>{fmt(as_num(latest_coach.get("distance_km")),2)} km</b>　페이스 <b>{fmt(as_num(latest_coach.get("pace_min_km")),2)} min/km</b>　평균 심박 <b>{fmt(as_num(latest_coach.get("avg_hr")),0)} bpm</b></p>
<p>훈련 효과: <b>{latest_coach.get("training_effect","—")}</b>　훈련부하: <b>{fmt(as_num(latest_coach.get("training_load")),1)}</b></p>
<p>{latest_coach.get("description","")}</p>
</div>
<h3>최근 강도 훈련</h3><div class="card"><table><tr><th>날짜</th><th>훈련</th><th>분류</th><th>부하</th></tr>
{''.join(f"<tr><td>{s.get('date','—')}</td><td>{s.get('name','—')}</td><td>{s.get('label','—')}</td><td>{fmt(as_num(s.get('load')),1)}</td></tr>" for s in hard_sessions)}
</table></div>
<h3>다음 훈련 추천</h3><div class="card">
<p><b>{next_coach.get("recommendation","코칭 권고 데이터 없음")}</b></p>
<p>강도: {next_coach.get("intensity","—")}</p>
<p>추천 이유: {next_coach.get("reason","—")}</p>
</div>
<h3>컨디션 체크</h3><div class="card"><ul>{''.join(f"<li>{item}</li>" for item in coach_checks)}</ul></div>
<div class="card"><small>{coach_notice}</small></div>
<p><small>규칙 기반 코칭 참고자료이며 의료 진단이 아닙니다.</small></p></body></html>"""
    html.write_text(html_content,encoding="utf-8")
    print(f"Created: {html}")
    print(f"Created: {xlsx}")

if __name__=="__main__":
    main()
