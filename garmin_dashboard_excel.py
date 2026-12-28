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


def pace_str(value):
    if value is None or value <= 0:
        return "—"
    total_seconds = round(value * 60)
    minutes = total_seconds // 60
    seconds = total_seconds % 60
    return f"{minutes}:{seconds:02d}"

def date_diff_days(day1, day2):
    try:
        return (datetime.strptime(day1,"%Y-%m-%d") - datetime.strptime(day2,"%Y-%m-%d")).days
    except (ValueError, TypeError):
        return 99999


def nested_records(data, keys):
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        return []
    for key in keys:
        if isinstance(data.get(key), list):
            return data[key]
    for value in data.values():
        if isinstance(value, dict):
            found = nested_records(value, keys)
            if found:
                return found
    return []

def recovery_date(x):
    value = first(x, ["calendarDate", "date", "startTimeLocal", "timestamp", "startTimestampLocal"], "")
    if isinstance(value, (int, float)):
        try:
            # Garmin timestamps are milliseconds since Unix epoch.
            value = datetime.fromtimestamp(value / 1000).strftime("%Y-%m-%d")
        except (OverflowError, OSError, ValueError):
            value = ""
    return str(value or "")[:10]

def get_recovery_rows(raw):
    hrv_data = raw.get("hrv", {}) if isinstance(raw, dict) else {}
    sleep_data = raw.get("sleep", {}) if isinstance(raw, dict) else {}
    bb_data = raw.get("body_battery", raw.get("bodyBattery", {})) if isinstance(raw, dict) else {}
    hrvs = nested_records(hrv_data, ["hrvSummaries", "dailyHrv", "summaries"])
    # Garmin sleep API commonly returns a direct list in raw["sleep"].
    sleeps = nested_records(sleep_data, [
        "dailySleepDTO", "sleepSummaries", "summaries", "sleep"
    ])
    # Garmin Body Battery may be wrapped under different API response keys.
    batteries = nested_records(bb_data, [
        "bodyBatteryDaily", "dailyBodyBattery", "bodyBattery", "bodyBatteryValues",
        "bodyBatteryValuesArray", "dailySummaries", "summaries", "records"
    ])
    by_date = {}
    for x in hrvs:
        if isinstance(x, dict) and recovery_date(x):
            by_date.setdefault(recovery_date(x), {})["hrv"] = {
                "night": as_num(first(x, ["lastNightAvg", "lastNightAverage"])),
                "weekly": as_num(first(x, ["weeklyAvg", "weeklyAverage"])),
                "status": first(x, ["status", "feedbackPhrase"], "—"),
                "low": as_num(first(x.get("baseline", {}), ["balancedLow", "lowUpper"])),
                "high": as_num(first(x.get("baseline", {}), ["balancedUpper"]))
            }
    for x in sleeps:
        if isinstance(x, dict) and recovery_date(x):
            scores = x.get("sleepScores", {})
            overall = scores.get("overall", {}) if isinstance(scores, dict) else {}
            by_date.setdefault(recovery_date(x), {})["sleep"] = {
                "score": as_num(first(overall, ["value", "score"])),
                "seconds": as_num(first(x, ["sleepTimeSeconds", "sleepDurationSeconds"])),
                "deep": as_num(first(x, ["deepSleepSeconds"])),
                "rem": as_num(first(x, ["remSleepSeconds"])),
                "light": as_num(first(x, ["lightSleepSeconds"])),
                "awake": as_num(first(x, ["awakeSleepSeconds"])),
                "hr": as_num(first(x, ["avgHeartRate", "averageHeartRate"])),
                "stress": as_num(first(x, ["avgSleepStress"]))
            }
    for x in batteries:
        if isinstance(x, dict) and recovery_date(x):
            by_date.setdefault(recovery_date(x), {})["battery"] = {
                "charged": as_num(first(x, ["charged", "charge", "chargedValue", "chargeValue"])),
                "drained": as_num(first(x, ["drained", "drain", "drainedValue", "drainValue"])),
                "start": as_num(first(x, ["startValue", "bodyBatteryStart", "start"])),
                "end": as_num(first(x, ["endValue", "bodyBatteryEnd", "maxValue", "end"])),
                "feedback": first(x, ["dynamicFeedback", "feedbackPhrase", "feedback"], "")

            }
    return [{"date": d, **by_date[d]} for d in sorted(by_date)]

def hours_from_seconds(v):
    return "—" if v is None else f"{v / 3600:.1f} h"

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
    # The analysis JSON may contain only processed running metrics. Recovery
    # records are often still in the original Garmin sync JSON, so fall back
    # to that file when the analysis input has no sleep/HRV/Body Battery data.
    recovery_source = raw
    has_recovery = isinstance(raw, dict) and any(
        key in raw for key in ("hrv", "sleep", "body_battery", "bodyBattery")
    )
    if not has_recovery:
        synced = read_json("data/garmin_latest.json")
        if isinstance(synced, dict):
            recovery_source = synced
    recovery_rows = get_recovery_rows(recovery_source)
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


    # Weekly training overview: actual completed sessions plus adjusted remaining-week guidance.
    race_plan = coach.get("race_plan", {}) if isinstance(coach, dict) else {}
    weekly = race_plan.get("weekly_adaptation", {}) if isinstance(race_plan, dict) else {}
    comparison = weekly.get("comparison", []) if isinstance(weekly, dict) else []
    daily_caps = weekly.get("remaining_adjustments", []) if isinstance(weekly, dict) else []
    caps_by_date = {str(x.get("date")): x for x in daily_caps if isinstance(x, dict)}
    volume = weekly.get("volume", {}) if isinstance(weekly, dict) else {}
    wks = wb.create_sheet("이번주 훈련계획")
    wks.append(["주간 훈련 계획 / 실제 기록", "값"])
    for label, key, suffix in [
        ("주간 시작일", "week_start", ""), ("주간 종료일", "week_end", ""),
        ("최근 7일 기준 거리", "recent_7d_reference_km", " km"),
        ("이번 주 완료 거리", "completed_this_week_km", " km"),
        ("회복 조정 주간 목표", "recovery_adjusted_week_target_km", " km"),
        ("남은 거리 이론값", "theoretical_remaining_km", " km"),
        ("남은 거리 안전 상한", "safe_remaining_km_cap", " km"),
        ("남은 러닝 가능일", "remaining_run_days", " 일"),
        ("하루 거리 상한", "per_day_cap_km", " km"),
        ("조정 근거", "advice", ""),
    ]:
        val = volume.get(key, weekly.get(key, "—")) if isinstance(volume, dict) else "—"
        wks.append([label, f"{val}{suffix}" if val != "—" and suffix else str(val)])
    wks.append(["", ""])
    wks.append(["날짜", "기본 계획", "실제 거리(km)", "실제 활동", "상태", "조정 권고", "하루 상한(km)", "조정 이유"])
    for row in comparison:
        if not isinstance(row, dict):
            continue
        date_str = str(row.get("date", ""))
        cap = caps_by_date.get(date_str, {})
        wks.append([
            date_str, row.get("planned", "—"), row.get("actual_km", 0),
            ", ".join(row.get("actual_names", []) or []), row.get("status", "—"),
            cap.get("adjusted", "—"), cap.get("km_cap", "—"), cap.get("reason", "—")
        ])
    style_header(wks, 1)
    style_header(wks, 13)
    wks.freeze_panes = "A14"
    wks.auto_filter.ref = f"A13:H{wks.max_row}"
    for col, width in enumerate([16, 34, 15, 36, 18, 48, 16, 65], 1):
        wks.column_dimensions[get_column_letter(col)].width = width
    for row in wks.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for row_idx in range(14, wks.max_row + 1):
        wks.row_dimensions[row_idx].height = 36

    # Daily recovery metrics from Garmin sleep, HRV and Body Battery records.
    rec=wb.create_sheet("회복지표")
    rec.append(["날짜","야간 HRV","주간 평균 HRV","HRV 상태","기준 하한","기준 상한",
                "수면 점수","수면시간(h)","깊은 수면(h)","REM(h)","얕은 수면(h)","깨어있던 시간(h)",
                "수면 평균심박","수면 스트레스","BB 충전","BB 소모","BB 시작","BB 종료","회복 피드백"])
    for x in recovery_rows:
        h=x.get("hrv",{}); s=x.get("sleep",{}); b=x.get("battery",{})
        rec.append([x["date"],h.get("night"),h.get("weekly"),h.get("status","—"),h.get("low"),h.get("high"),
            s.get("score"),s.get("seconds")/3600 if s.get("seconds") is not None else None,
            s.get("deep")/3600 if s.get("deep") is not None else None,
            s.get("rem")/3600 if s.get("rem") is not None else None,
            s.get("light")/3600 if s.get("light") is not None else None,
            s.get("awake")/3600 if s.get("awake") is not None else None,
            s.get("hr"),s.get("stress"),b.get("charged"),b.get("drained"),b.get("start"),b.get("end"),b.get("feedback","")])
    style_header(rec); rec.freeze_panes="A2"; rec.auto_filter.ref=rec.dimensions
    for i,w in enumerate([14,12,14,18,12,12,12,13,12,12,12,14,14,14,12,12,12,12,35],1):
        rec.column_dimensions[get_column_letter(i)].width=w

    wb.save(xlsx)

    vals=[r["km"] for r in rows[-30:]]
    maxv=max(vals or [1]) or 1
    points=" ".join(f"{20+i*900/max(1,len(vals)-1):.1f},{150-(v/maxv)*120:.1f}" for i,v in enumerate(vals))
    coach_text=json.dumps(coach,ensure_ascii=False,indent=2)
    coach_windows = coach.get("windows", {}) if isinstance(coach, dict) else {}
    latest_coach = coach.get("latest_activity", {}) if isinstance(coach, dict) else {}

    vo2_latest = coach.get("vo2max_latest")
    vo2_start = coach.get("vo2max_start")
    vo2_change = coach.get("vo2max_change")

    hard_sessions = coach.get("hard_sessions", [])
    next_coach = {
        "recommendation": coach.get("recommendation", "코칭 권고 데이터 없음"),
        "intensity": coach.get("intensity", "—"),
        "reason": coach.get("rationale", "—")
    }

    recovery = coach.get("recovery", {}) if isinstance(coach, dict) else {}

    coach_checks = []

    coach_checks.append(
        f"회복 상태: {recovery.get('status', '자료 없음')} "
        f"(회복 경고 점수: {recovery.get('score', '—')})"
    )

    coach_checks.append(
        f"수면: {fmt(as_num(recovery.get('sleep_hours')), 1)}시간 "
        f"(수면 점수: {fmt(as_num(recovery.get('sleep_score')), 1)})"
    )

    coach_checks.append(
        f"HRV: 최근 {fmt(as_num(recovery.get('hrv_last_night')), 1)} "
        f"/ 주간 평균 {fmt(as_num(recovery.get('hrv_weekly_avg')), 1)} "
        f"(상태: {recovery.get('hrv_status', '자료 없음')})"
    )

    coach_checks.append(
        f"Body Battery: {fmt(as_num(recovery.get('body_battery_latest')), 1)} "
        f"(충전 {fmt(as_num(recovery.get('body_battery_charged')), 1)} "
        f"/ 소모 {fmt(as_num(recovery.get('body_battery_drained')), 1)})"
    )

    coach_checks.append(
        f"훈련 부하 추세: {coach.get('load_trend', '자료 없음')} "
        f"(부하 비율: {fmt(as_num(coach.get('load_ratio')), 2)})"
    )

    recovery_flags = recovery.get("flags", [])
    if recovery_flags:
        coach_checks.extend(
            [f"회복 경고: {flag}" for flag in recovery_flags]
        )
    else:
        coach_checks.append("감지된 회복 경고 없음")
    coach_notice = coach.get("notice", "")

    race_plan = coach.get("race_plan", {})
    race_weeks = race_plan.get("plan", []) if isinstance(race_plan, dict) else []

    plan_reference_date = str(coach.get("period_end", today))

    upcoming_week = next(
        (
            w for w in race_weeks
            if str(w.get("end", "")) >= plan_reference_date
        ),
        {}
    )

    weekly_structure = upcoming_week.get("weekly_structure", [])

    weekly_plan_html = "".join(
        f"<li>{item}</li>" for item in weekly_structure
    )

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
</table></div><h2>회복 지표</h2>
<div class="grid">
<div class="card">최근 야간 HRV<div class="num">{fmt(as_num((recovery_rows[-1].get("hrv",{}).get("night") if recovery_rows else None)),0)}</div><small>주간 평균 {fmt(as_num((recovery_rows[-1].get("hrv",{}).get("weekly") if recovery_rows else None)),0)} · 상태 {(recovery_rows[-1].get("hrv",{}).get("status","데이터 없음") if recovery_rows else "데이터 없음")}</small></div>
<div class="card">최근 수면 점수<div class="num">{fmt(as_num((recovery_rows[-1].get("sleep",{}).get("score") if recovery_rows else None)),0)}</div><small>수면시간 {hours_from_seconds(recovery_rows[-1].get("sleep",{}).get("seconds") if recovery_rows else None)}</small></div>
<div class="card">Body Battery 충전<div class="num">{fmt(as_num((recovery_rows[-1].get("battery",{}).get("charged") if recovery_rows else None)),0)}</div><small>소모 {fmt(as_num((recovery_rows[-1].get("battery",{}).get("drained") if recovery_rows else None)),0)}</small></div>
</div><h3>최근 회복 기록</h3><div style="overflow:auto"><table><tr><th>날짜</th><th>야간 HRV</th><th>주간 HRV</th><th>상태</th><th>수면 점수</th><th>수면시간</th><th>BB 충전</th><th>BB 소모</th></tr>
{''.join(f"<tr><td>{x['date']}</td><td>{fmt(as_num(x.get('hrv',{}).get('night')),0)}</td><td>{fmt(as_num(x.get('hrv',{}).get('weekly')),0)}</td><td>{x.get('hrv',{}).get('status','—')}</td><td>{fmt(as_num(x.get('sleep',{}).get('score')),0)}</td><td>{hours_from_seconds(x.get('sleep',{}).get('seconds'))}</td><td>{fmt(as_num(x.get('battery',{}).get('charged')),0)}</td><td>{fmt(as_num(x.get('battery',{}).get('drained')),0)}</td></tr>" for x in recovery_rows[-14:])}
</table></div><h2>서울마라톤 주간 훈련 계획</h2>
<div class="grid">
<div class="card">
계획 주차<div class="num">{upcoming_week.get("week", "—")}주차</div>
<small>{upcoming_week.get("phase", "—")}</small>
</div>
<div class="card">
계획 기간<div class="num">{upcoming_week.get("start", "—")}</div>
<small>종료일 {upcoming_week.get("end", "—")}</small>
</div>
<div class="card">
주간 목표 거리<div class="num">{fmt(as_num(upcoming_week.get("target_km")),1)} km</div>
</div>
<div class="card">
장거리 훈련<div class="num">{fmt(as_num(upcoming_week.get("long_run_km")),1)} km</div>
</div>
</div>
<div class="card">
<p><b>핵심 훈련</b></p>
<p>{upcoming_week.get("key_workout", "훈련 계획 데이터 없음")}</p>
</div>
<div class="card">
<p><b>요일별 훈련 계획</b></p>
<ul>{weekly_plan_html or "<li>훈련 계획 데이터 없음</li>"}</ul>
<p><small>{upcoming_week.get("note", "")}</small></p>
</div>

<h3>오늘의 훈련 실행 권고</h3>
<div class="card">
<p><b>{next_coach.get("recommendation", "훈련 권고 데이터 없음")}</b></p>
<p>권장 강도: {next_coach.get("intensity", "—")}</p>
<p>판단 근거: {next_coach.get("reason", "—")}</p>
<p><small>이 권고는 기존 마라톤 훈련 계획을 변경하는 것이 아니라, 당일 실행 시 참고하는 별도 안내입니다.</small></p>
</div>

<h2>훈련 코칭 리포트</h2>

<div class="grid">
<div class="card">최근 7일<div class="num">{fmt(as_num(coach_windows.get("7_days",{}).get("distance_km")),1)} km</div><small>{fmt(as_num(coach_windows.get("7_days",{}).get("running_days")),0)} 러닝일 · 부하 {fmt(as_num(coach_windows.get("7_days",{}).get("load")),0)}</small></div>
<div class="card">최근 14일<div class="num">{fmt(as_num(coach_windows.get("14_days",{}).get("distance_km")),1)} km</div><small>{fmt(as_num(coach_windows.get("14_days",{}).get("running_days")),0)} 러닝일 · 부하 {fmt(as_num(coach_windows.get("14_days",{}).get("load")),0)}</small></div>
<div class="card">최근 30일<div class="num">{fmt(as_num(coach_windows.get("30_days",{}).get("distance_km")),1)} km</div><small>{fmt(as_num(coach_windows.get("30_days",{}).get("running_days")),0)} 러닝일 · 부하 {fmt(as_num(coach_windows.get("30_days",{}).get("load")),0)}</small></div>
<div class="card">VO₂max 변화<div class="num">{fmt(as_num(vo2_latest),1)}</div><small>30일 전 {fmt(as_num(vo2_start),1)} · 변화 {fmt(as_num(vo2_change),1)}</small></div>
</div>
<h3>최근 운동</h3><div class="card">
<p><b>{latest_coach.get("date","—")} · {latest_coach.get("name","—")}</b></p>
<p>거리 <b>{fmt(as_num(latest_coach.get("distance_km")),2)} km</b>　페이스 <b>{pace_str(as_num(latest_coach.get("pace_min_km")))} min/km</b>　평균 심박 <b>{fmt(as_num(latest_coach.get("avg_hr")),0)} bpm</b></p>
<p>훈련 효과: <b>{latest_coach.get("te_label", latest_coach.get("training_effect","—"))}</b>　훈련부하: <b>{fmt(as_num(latest_coach.get("training_load")),1)}</b></p>
<p>{latest_coach.get("description","")}</p>
</div>
<h3>최근 강도 훈련</h3><div class="card"><table><tr><th>날짜</th><th>훈련</th><th>분류</th><th>부하</th></tr>
{''.join(f"<tr><td>{s.get('date','—')}</td><td>{s.get('name','—')}</td><td>{s.get('label','—')}</td><td>{fmt(as_num(s.get('load')),1)}</td></tr>" for s in hard_sessions) if hard_sessions else '<tr><td colspan="4">최근 강도 훈련 데이터가 없습니다.</td></tr>'}
</table></div>
<h3>다음 훈련 추천</h3><div class="card">
<p><b>{next_coach.get("recommendation","코칭 권고 데이터 없음")}</b></p>
<p>강도: {next_coach.get("intensity","—")}</p>
<p>추천 이유: {next_coach.get("reason","—")}</p>
</div>
<h3>컨디션 체크</h3><div class="card"><ul>{''.join(f"<li>{item}</li>" for item in coach_checks)}</ul></div>
<h3>회복 상태 요약</h3>
<div class="grid">
<div class="card">
회복 상태
<div class="num">{recovery.get("status", "자료 없음")}</div>
<small>경고 점수 {recovery.get("score", "—")}</small>
</div>
<div class="card">
HRV 상태
<div class="num">{recovery.get("hrv_status", "자료 없음")}</div>
<small>최근 HRV {fmt(as_num(recovery.get("hrv_last_night")),1)}</small>
</div>
<div class="card">
수면
<div class="num">{fmt(as_num(recovery.get("sleep_hours")),1)}시간</div>
<small>수면 점수 {fmt(as_num(recovery.get("sleep_score")),1)}</small>
</div>
<div class="card">
Body Battery
<div class="num">{fmt(as_num(recovery.get("body_battery_latest")),0)}</div>
<small>충전 {fmt(as_num(recovery.get("body_battery_charged")),0)} · 소모 {fmt(as_num(recovery.get("body_battery_drained")),0)}</small>
</div>
</div>

<h3>훈련 부하 상태</h3>
<div class="card">
<p>최근 훈련 부하 추세: <b>{coach.get("load_trend", "자료 없음")}</b></p>
<p>훈련 부하 비율: <b>{fmt(as_num(coach.get("load_ratio")),2)}</b></p>
<small>훈련 부하 추세는 훈련량 변화에 대한 참고 지표이며, 회복 상태나 부상 여부를 단독으로 판정하지 않습니다.</small>
</div>

<div class="card"><small>{coach_notice}</small></div>
<p><small>규칙 기반 코칭 참고자료이며 의료 진단이 아닙니다.</small></p></body></html>"""
    html.write_text(html_content,encoding="utf-8")
    print(f"Created: {html}")
    print(f"Created: {xlsx}")

if __name__=="__main__":
    main()
