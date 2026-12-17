#!/usr/bin/env python3
"""Garmin Running Analysis Engine - v0.1
Reads Garmin Connect JSON export, writes summary JSON and CSV.
No external packages required.
"""
import json, csv, argparse
from pathlib import Path
from datetime import datetime, date, timedelta
from statistics import mean

def safe_float(x):
    try:
        return float(x) if x is not None else None
    except (TypeError, ValueError):
        return None

def pace_min_km(distance_m, duration_s):
    if not distance_m or not duration_s or distance_m <= 0:
        return None
    return duration_s / (distance_m / 1000) / 60

def fmt_pace(pace):
    if pace is None:
        return ""
    m = int(pace)
    s = round((pace - m) * 60)
    if s == 60:
        m, s = m + 1, 0
    return f"{m}:{s:02d}/km"

def normalize_activity(a):
    dist = safe_float(a.get("distance"))
    dur = safe_float(a.get("movingDuration") or a.get("duration"))
    date_str = (a.get("startTimeLocal") or "")[:10]
    return {
        "date": date_str,
        "name": a.get("activityName", ""),
        "type": (a.get("activityType") or {}).get("typeKey", ""),
        "distance_km": round(dist / 1000, 3) if dist else 0,
        "duration_min": round(dur / 60, 2) if dur else 0,
        "pace_min_km": pace_min_km(dist, dur),
        "avg_hr": safe_float(a.get("averageHR")),
        "max_hr": safe_float(a.get("maxHR")),
        "cadence": safe_float(a.get("averageRunningCadenceInStepsPerMinute")),
        "avg_power": safe_float(a.get("avgPower")),
        "training_load": safe_float(a.get("activityTrainingLoad")),
        "aerobic_te": safe_float(a.get("aerobicTrainingEffect")),
        "anaerobic_te": safe_float(a.get("anaerobicTrainingEffect")),
        "te_label": a.get("trainingEffectLabel", ""),
        "vo2max": safe_float(a.get("vO2MaxValue")),
        "elevation_gain_m": safe_float(a.get("elevationGain")),
        "description": a.get("description", "")
    }

def get_vo2_series(raw):
    result = []
    for item in raw.get("vo2max", []):
        g = (item or {}).get("generic") or {}
        if g.get("calendarDate") and safe_float(g.get("vo2MaxPreciseValue")) is not None:
            result.append({
                "date": g["calendarDate"],
                "vo2max_precise": safe_float(g["vo2MaxPreciseValue"]),
                "vo2max_rounded": safe_float(g.get("vo2MaxValue")),
                "sport": g.get("sport", ""),
                "subsport": g.get("subSport", "")
            })
    return sorted(result, key=lambda x: x["date"])

def analyze(raw):
    activities = [normalize_activity(a) for a in raw.get("activities", [])]
    activities = [a for a in activities if a["date"] and a["distance_km"] > 0]
    activities.sort(key=lambda x: (x["date"], x["name"]))
    vo2 = get_vo2_series(raw)
    by_day = {}
    for a in activities:
        d = by_day.setdefault(a["date"], {
            "date": a["date"], "sessions": 0, "distance_km": 0.0,
            "duration_min": 0.0, "training_load": 0.0, "activities": []
        })
        d["sessions"] += 1
        d["distance_km"] += a["distance_km"]
        d["duration_min"] += a["duration_min"]
        d["training_load"] += a["training_load"] or 0
        d["activities"].append(a["name"])
    daily = sorted(by_day.values(), key=lambda x: x["date"])
    for d in daily:
        d["distance_km"] = round(d["distance_km"], 2)
        d["duration_min"] = round(d["duration_min"], 1)
        d["training_load"] = round(d["training_load"], 1)

    today = raw.get("collected_at") or (daily[-1]["date"] if daily else date.today().isoformat())
    today_dt = datetime.strptime(today[:10], "%Y-%m-%d").date()
    def window_days(n):
        start = (today_dt - timedelta(days=n-1)).isoformat()
        return [a for a in activities if start <= a["date"] <= today[:10]]
    def window_summary(n):
        subset = window_days(n)
        distance = sum(a["distance_km"] for a in subset)
        duration = sum(a["duration_min"] for a in subset)
        loads = sum(a["training_load"] or 0 for a in subset)
        active_days = len(set(a["date"] for a in subset))
        return {
            "period_days": n, "distance_km": round(distance, 2),
            "duration_hours": round(duration/60, 2),
            "sessions": len(subset), "running_days": active_days,
            "activity_load_sum": round(loads, 1)
        }

    latest_vo2 = vo2[-1] if vo2 else None
    previous_vo2 = vo2[-8] if len(vo2) >= 8 else (vo2[0] if vo2 else None)
    vo2_change = round(latest_vo2["vo2max_precise"] - previous_vo2["vo2max_precise"], 2) if latest_vo2 and previous_vo2 else None

    latest_activities = [a for a in activities if a["date"] == today[:10]]
    warnings = []
    if len(latest_activities) >= 2:
        warnings.append("오늘 데이터에 여러 세션이 있습니다. 훈련/워밍업/회복 세션이 중복 또는 분할 기록인지 확인하세요.")
    if latest_activities:
        max_hr = max((a["max_hr"] or 0) for a in latest_activities)
        if max_hr >= 180:
            warnings.append(f"오늘 기록에서 최고 심박 {max_hr:.0f} bpm이 확인됩니다. 기기 측정 오류·컨디션·실제 강도를 함께 확인하세요.")
    if len(daily) >= 2:
        last_day = daily[-1]
        prior = daily[-2]
        if last_day["distance_km"] > 0 and prior["distance_km"] > 0:
            warnings.append("연속 날짜 러닝 여부만으로 회복 상태를 단정하지 않고, 주간 부하·수면·주관적 피로를 함께 평가해야 합니다.")

    return {
        "source_collected_at": raw.get("collected_at"),
        "source_period": raw.get("period"),
        "activity_count": len(activities),
        "daily_totals": daily,
        "activities": activities,
        "rolling_windows": [window_summary(7), window_summary(14), window_summary(30)],
        "vo2max_series": vo2,
        "vo2max_latest": latest_vo2,
        "vo2max_change_vs_approx_7_records_ago": vo2_change,
        "data_quality_notes": warnings,
        "coach_note": "v0.1은 통계 요약·주의 신호만 생성합니다. 피로/부상 판단이나 다음 훈련 처방은 수면, 주관적 피로, 통증, 최근 훈련 계획을 추가한 뒤 AI 코칭 단계에서 생성해야 합니다."
    }

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input_json", help="Garmin daily/history JSON path")
    parser.add_argument("--out", default="analysis_output", help="output directory")
    args = parser.parse_args()
    input_path = Path(args.input_json)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    raw = json.loads(input_path.read_text(encoding="utf-8"))
    report = analyze(raw)
    (out_dir / "garmin_analysis.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out_dir / "activities.csv").open("w", newline="", encoding="utf-8-sig") as f:
        fields = list(report["activities"][0].keys()) if report["activities"] else []
        writer = csv.DictWriter(f, fieldnames=fields)
        if fields:
            writer.writeheader()
            writer.writerows(report["activities"])
    with (out_dir / "daily_totals.csv").open("w", newline="", encoding="utf-8-sig") as f:
        fields = list(report["daily_totals"][0].keys()) if report["daily_totals"] else []
        writer = csv.DictWriter(f, fieldnames=fields)
        if fields:
            writer.writeheader()
            writer.writerows(report["daily_totals"])
    print(f"Done: {out_dir}/garmin_analysis.json, activities.csv, daily_totals.csv")
    print(json.dumps(report["rolling_windows"], ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
