#!/usr/bin/env python3
"""Free Garmin running coach: training-load + recovery + race-plan engine.
No external AI/API calls. Reads Garmin analysis JSON and optional raw Garmin JSON.
"""
import argparse
import json
import re
from pathlib import Path
from datetime import date, datetime, timedelta


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

def format_pace(v):
    if v is None or v <= 0:
        return "자료 없음"
    total_seconds = round(v * 60)
    minutes, seconds = divmod(total_seconds, 60)
    return f"{minutes}:{seconds:02d}/km"


def num(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def round1(v):
    return None if v is None else round(v, 1)


def first_num(obj, *keys):
    for key in keys:
        value = num(obj.get(key)) if isinstance(obj, dict) else None
        if value is not None:
            return value
    return None


def parse_date(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except Exception:
        return None


def seconds_to_hours(v):
    n = num(v)
    if n is None:
        return None
    # Garmin sleep values are usually seconds; accept hours if clearly small.
    return n / 3600 if n > 24 else n


def latest_dated(rows, date_key="calendarDate", end_date=None):
    valid = []
    for row in rows if isinstance(rows, list) else []:
        d = parse_date(row.get(date_key) or row.get("date"))
        if d and (end_date is None or d <= end_date):
            valid.append((d, row))
    valid.sort(key=lambda x: x[0])
    return valid[-1][1] if valid else {}


def flatten_records(raw, key):
    value = raw.get(key, []) if isinstance(raw, dict) else []
    if isinstance(value, dict):
        for candidate in ("dailySummaries", "summaries", "records", key):
            if isinstance(value.get(candidate), list):
                return value[candidate]
        return [value]
    return value if isinstance(value, list) else []


def build_four_week_trend(data, raw, end_date):
    """Summarize four consecutive 7-day periods ending on end_date."""
    daily_rows = data.get("daily_totals", []) if isinstance(data, dict) else []
    activity_rows = data.get("activities", []) if isinstance(data, dict) else []
    vo2_rows = data.get("vo2max_series", []) if isinstance(data, dict) else []

    sleep_rows = flatten_records(raw, "sleep")
    hrv_obj = raw.get("hrv", {}) if isinstance(raw, dict) else {}
    hrv_rows = hrv_obj.get("hrvSummaries", []) if isinstance(hrv_obj, dict) else []
    if not hrv_rows:
        hrv_rows = flatten_records(raw, "hrv")

    def dated_values(rows, value_fn, date_keys=("date", "calendarDate")):
        result = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            d = None
            for key in date_keys:
                d = parse_date(row.get(key))
                if d:
                    break
            value = value_fn(row)
            if d and value is not None and d <= end_date:
                result.append((d, value))
        return result

    sleep_values = dated_values(
        sleep_rows,
        lambda r: seconds_to_hours(first_num(r, "sleepTimeSeconds", "sleepDurationSeconds", "durationSeconds")),
        ("calendarDate", "date"),
    )
    hrv_values = dated_values(
        hrv_rows,
        lambda r: first_num(r, "lastNightAvg", "lastNightAverage", "hrv"),
        ("calendarDate", "date"),
    )
    vo2_values = dated_values(
        vo2_rows,
        lambda r: first_num(r, "vo2max_precise", "vo2max"),
        ("date", "calendarDate"),
    )

    result = []
    # Build oldest-to-newest blocks, each containing exactly seven days.
    for offset in (21, 14, 7, 0):
        week_start = end_date - timedelta(days=offset + 6)
        week_end = end_date - timedelta(days=offset)

        def in_week(row):
            d = parse_date(row.get("date")) if isinstance(row, dict) else None
            return d is not None and week_start <= d <= week_end

        week_daily = [r for r in daily_rows if in_week(r)]
        distance = sum(num(r.get("distance_km")) or 0 for r in week_daily)
        load = sum(num(r.get("training_load")) or 0 for r in week_daily)

        week_activities = [a for a in activity_rows if in_week(a)]
        run_distances = [num(a.get("distance_km")) for a in week_activities]
        run_distances = [v for v in run_distances if v is not None and v > 0]

        def mean_for(values):
            selected = [v for d, v in values if week_start <= d <= week_end]
            return round1(sum(selected) / len(selected)) if selected else None

        result.append({
            "start": week_start.isoformat(),
            "end": week_end.isoformat(),
            "distance_km": round1(distance),
            "training_load": round1(load),
            "avg_hrv": mean_for(hrv_values),
            "avg_sleep_hours": mean_for(sleep_values),
            "avg_vo2max": mean_for(vo2_values),
            "longest_run_km": round1(max(run_distances)) if run_distances else None,
        })

    return result


def recovery_metrics(raw, end_date):
    sleep_rows = flatten_records(raw, "sleep")
    hrv_obj = raw.get("hrv", {}) if isinstance(raw, dict) else {}
    hrv_rows = hrv_obj.get("hrvSummaries", []) if isinstance(hrv_obj, dict) else []
    if not hrv_rows:
        hrv_rows = flatten_records(raw, "hrv")
    bb_rows = flatten_records(raw, "body_battery")

    sleep = latest_dated(sleep_rows, "calendarDate", end_date)
    hrv = latest_dated(hrv_rows, "calendarDate", end_date)
    bb = latest_dated(bb_rows, "date", end_date)

    sleep_score = None
    scores = sleep.get("sleepScores", {})
    if isinstance(scores, dict):
        overall = scores.get("overall", {})
        if isinstance(overall, dict):
            sleep_score = first_num(overall, "value", "score")
    sleep_score = sleep_score or first_num(sleep, "sleepScore", "sleep_score")
    sleep_hours = seconds_to_hours(first_num(sleep, "sleepTimeSeconds", "sleepDurationSeconds", "durationSeconds"))
    sleep_need = seconds_to_hours(first_num(sleep, "sleepNeedSeconds", "sleepNeed"))
    last_hrv = first_num(hrv, "lastNightAvg", "lastNightAverage", "hrv")
    weekly_hrv = first_num(hrv, "weeklyAvg", "weeklyAverage")
    baseline = hrv.get("baseline", {}) if isinstance(hrv, dict) else {}
    baseline_low = first_num(baseline, "balancedLow", "lowUpper")
    baseline_high = first_num(baseline, "balancedUpper")
    hrv_status = str(hrv.get("status") or "").upper()

    bb_values = bb.get("bodyBatteryValuesArray", []) if isinstance(bb, dict) else []
    bb_latest = None
    if isinstance(bb_values, list):
        for item in reversed(bb_values):
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                bb_latest = num(item[-1])
                if bb_latest is not None:
                    break
            elif isinstance(item, dict):
                bb_latest = first_num(item, "value", "bodyBattery")
                if bb_latest is not None:
                    break
    bb_latest = bb_latest or first_num(bb, "charged", "bodyBattery", "latestValue")
    bb_charged = first_num(bb, "charged")
    bb_drained = first_num(bb, "drained")

    flags, points = [], 0
    if sleep_hours is not None:
        if sleep_hours < 6:
            points += 2; flags.append(f"수면 {sleep_hours:.1f}시간으로 짧음")
        elif sleep_hours < 7:
            points += 1; flags.append(f"수면 {sleep_hours:.1f}시간")
    if sleep_score is not None:
        if sleep_score < 60:
            points += 2; flags.append(f"수면 점수 낮음({sleep_score:.0f})")
        elif sleep_score < 70:
            points += 1; flags.append(f"수면 점수 보통 이하({sleep_score:.0f})")
    if last_hrv is not None and weekly_hrv is not None:
        if last_hrv < weekly_hrv * .90:
            points += 2; flags.append(f"야간 HRV가 주간 평균보다 낮음({last_hrv:.0f}/{weekly_hrv:.0f})")
        elif last_hrv < weekly_hrv * .97:
            points += 1; flags.append("야간 HRV가 주간 평균보다 약간 낮음")
    if hrv_status in ("UNBALANCED", "LOW", "POOR"):
        points += 1; flags.append(f"Garmin HRV 상태: {hrv_status}")
    if bb_latest is not None:
        if bb_latest < 25:
            points += 2; flags.append(f"Body Battery 낮음({bb_latest:.0f})")
        elif bb_latest < 40:
            points += 1; flags.append(f"Body Battery 낮은 편({bb_latest:.0f})")

    if points >= 4:
        status = "회복 저조"
        advice = "휴식 또는 20–40분 아주 편한 회복 조깅. 인터벌·템포·장거리 강훈련은 보류."
    elif points >= 2:
        status = "회복 주의"
        advice = "이지런 30–45분 또는 휴식. 계획된 강도 훈련은 쉬운 유산소로 대체하는 편이 안전."
    else:
        status = "회복 양호/자료 제한"
        advice = "기본 계획을 진행할 수 있지만 몸의 피로와 통증을 우선 확인. 지표가 없으면 회복 양호로 단정하지 않음."
    if not any(x is not None for x in (sleep_hours, sleep_score, last_hrv, bb_latest)):
        status = "회복 자료 부족"
        advice = "수면·HRV·Body Battery 자료가 확인되지 않음. 오늘은 체감 피로를 기준으로 쉬운 훈련만 선택."
    return {
        "status": status, "score": points, "flags": flags, "advice": advice,
        "sleep_hours": round1(sleep_hours), "sleep_score": round1(sleep_score),
        "hrv_last_night": round1(last_hrv), "hrv_weekly_avg": round1(weekly_hrv),
        "hrv_status": hrv_status or None, "body_battery_latest": round1(bb_latest),
        "body_battery_charged": round1(bb_charged), "body_battery_drained": round1(bb_drained),
    }


def build_race_plan(config, end_date, fitness):
    """Generate a phased, date-aware marathon plan; deterministic and offline."""
    race_date = parse_date(config.get("race_date"))
    if not race_date:
        return {"enabled": False, "message": "대회 날짜가 설정되지 않았습니다. data/race_goal.json을 만들어 입력하세요."}
    days_left = (race_date - end_date).days
    if days_left < 0:
        return {"enabled": False, "message": "대회 날짜가 분석 기준일보다 과거입니다."}

    distance = num(config.get("distance_km")) or 42.195
    goal_time = str(config.get("goal_time") or "").strip()
    race_name = config.get("race_name") or "목표 대회"
    race_type = str(config.get("race_type") or "").lower()
    recent_week_km = num(fitness.get("week_km")) or 45.0
    base_km = min(max(recent_week_km, 35.0), 80.0)

    # Convert a goal such as 3:25:00 to a pace reference. This is a target,
    # not a claim that the athlete is currently ready to run that pace.
    goal_pace = None
    try:
        parts = goal_time.split(":")
        seconds = int(parts[0]) * 3600 + int(parts[1]) * 60 + (int(parts[2]) if len(parts) > 2 else 0)
        if seconds > 0 and distance > 0:
            pace_sec = seconds / distance
            goal_pace = f"{int(pace_sec // 60)}:{int(round(pace_sec % 60)):02d}/km"
    except (ValueError, IndexError):
        pass

    schedule = []
    week_start = end_date + timedelta(days=1)
    week_num = 0
    peak_long = min(30, max(22, round(base_km * 0.36)))
    long_progression = [18, 20, 22, 24, 26, 28, 30, 26, 30, 26, 22, 18]
    while week_start <= race_date:
        week_num += 1
        week_end = min(week_start + timedelta(days=6), race_date)
        days_to_race = (race_date - week_start).days

        if days_to_race <= 6:
            phase = "대회 주간 테이퍼"
            factor = 0.58
        elif days_to_race <= 20:
            phase = "테이퍼"
            factor = 0.72 if days_to_race > 13 else 0.60
        elif days_to_race <= 41:
            phase = "마라톤 특화"
            factor = 1.00
        elif days_to_race <= 62:
            phase = "빌드"
            factor = 1.00
        else:
            phase = "기초·빌드"
            factor = 1.00

        # Small gradual progression; never prescribe a mileage jump merely to
        # meet a template. Recovery and actual recent mileage remain primary.
        growth = min(0.04 * max(0, week_num - 1), 0.22)
        target_km = round(min(base_km * (factor + growth), 75.0), 1)
        long_km = long_progression[min(week_num - 1, len(long_progression) - 1)]
        long_km = min(long_km, max(18, round(target_km * 0.42)))
        if phase in ("테이퍼", "대회 주간 테이퍼"):
            long_km = 0

        if phase == "기초·빌드":
            key_workout = "역치/템포 3×8분 또는 20–25분 지속주 (편안한 통제 강도)"
            saturday = f"이지 장거리 {long_km}km; 마지막에 빠른 구간 넣지 않기"
        elif phase == "빌드":
            key_workout = "역치 4×8분 또는 2×15분; 워밍업·쿨다운 포함"
            saturday = f"장거리 {long_km}km, 2주 중 1회만 후반 4–6km 마라톤 페이스 감각"
        elif phase == "마라톤 특화":
            key_workout = f"마라톤 페이스 구간 8–12km (목표 페이스 참고 {goal_pace or '현재 컨디션 기준'})"
            saturday = f"장거리 {long_km}km; 회복 양호한 주에만 중간/후반 MP 6–10km"
        elif phase == "테이퍼":
            key_workout = "짧은 역치/MP 감각 5–8km; 피로 누적 금지"
            saturday = "장거리 대신 60–75분 이지런 또는 휴식"
        else:
            key_workout = f"짧은 MP 감각 3×2km (목표 페이스 참고 {goal_pace or '현재 컨디션 기준'}), 전체는 가볍게"
            saturday = "20–30분 아주 편한 조깅 또는 휴식; 다리 피로를 남기지 않기"

        weekly_structure = [
            "월: 휴식",
            f"화: {key_workout} (회복 주의/저조 시 이지런으로 대체)",
            "수: 45–60분 편안한 이지런",
            "목: 40–55분 이지런 + 15–20초 스트라이드 4–6회 (통증 없고 회복 양호 시)",
            "금: 휴식 또는 30분 회복 조깅",
            f"토: {saturday}",
            "일: 45–75분 이지런; 토요일 장거리 후 피로하면 휴식",
        ]

        # Race week is explicitly calendar-aware: no normal long run after race.
        if phase == "대회 주간 테이퍼":
            weekly_structure = [
                "월: 휴식 또는 30분 회복 조깅",
                "화: 35–45분 이지런 + MP 2×1km (다리 상쾌할 때만)",
                "수: 30–40분 아주 편한 조깅",
                "목: 25–35분 이지런 + 스트라이드 4회",
                "금: 휴식",
                "토: 15–20분 가벼운 조깅 또는 휴식",
                f"일: 대회 당일 {distance:.3f}km — 목표 {goal_time or '완주/컨디션 기준'}; 레이스 외 장거리 훈련 없음",
            ]
            key_workout = "레이스 당일; 레이스 외 강도 훈련 없음"
            saturday = "짧은 셰이크아웃 또는 휴식"

        schedule.append({
            "week": week_num, "start": week_start.isoformat(), "end": week_end.isoformat(),
            "phase": phase, "target_km": target_km, "long_run_km": long_km,
            "key_workout": key_workout, "weekly_structure": weekly_structure,
            "note": ("대회 주간 목표 거리에는 레이스 거리 포함. 레이스 전 훈련량은 매우 낮게 유지."
                    if phase == "대회 주간 테이퍼" else
                    "목표 거리보다 회복과 통증 없는 지속성이 우선. 주간 목표는 상한/참고치이며 부족한 km를 억지로 채우지 않습니다.")
        })
        week_start = week_end + timedelta(days=1)

    return {
        "enabled": True, "race_name": race_name, "race_date": race_date.isoformat(),
        "distance_km": distance, "race_type": race_type or None, "goal_time": goal_time or None,
        "goal_pace_reference": goal_pace, "days_left": days_left,
        "weeks": len(schedule), "starting_weekly_km": round1(recent_week_km),
        "plan": schedule,
        "notice": "무료 오프라인 규칙 기반 단계별 계획 초안입니다. 주간 거리 증가를 자동 강제하지 않으며, 회복 경고·통증·수면 부족 시 강도/장거리 훈련을 쉬운 러닝 또는 휴식으로 대체하세요. 목표 페이스는 목표 기록에서 계산한 참고값이며 현재 능력 판정은 아닙니다."
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", help="garmin_analysis.json")
    ap.add_argument("--raw", default="data/garmin_latest.json", help="raw Garmin JSON containing sleep/HRV/Body Battery")
    ap.add_argument("--race-config", default="data/race_goal.json", help="optional race goal configuration")
    ap.add_argument("--out", default="data/coach/latest")
    args = ap.parse_args()
    data = read_json(args.input)
    raw = read_json(args.raw)

    activities = data.get("activities", [])
    daily = data.get("daily_totals", [])
    vo2_series = data.get("vo2max_series", [])
    end_date = date.fromisoformat(data.get("source_period", {}).get("end") or
                                  max([x.get("date", "") for x in daily] or [date.today().isoformat()]))
    start7, start14, start30 = end_date-timedelta(days=6), end_date-timedelta(days=13), end_date-timedelta(days=29)

    def in_range(row, start):
        try:
            return start <= date.fromisoformat(row["date"]) <= end_date
        except Exception:
            return False

    def window(start):
        rows = [r for r in daily if in_range(r, start)]
        return {
            "distance_km": sum(num(r.get("distance_km")) or 0 for r in rows),
            "load": sum(num(r.get("training_load")) or 0 for r in rows),
            "running_days": sum(1 for r in rows if (num(r.get("distance_km")) or 0) > 0),
            "sessions": sum(int(r.get("sessions") or 0) for r in rows),
        }
    w7, w14, w30 = window(start7), window(start14), window(start30)
    # Additional load-trend guard: compare the latest 7 days with the prior 21-day
    # average. This is a conservative rule-of-thumb, not a clinical ACWR diagnosis.
    prior21_start = end_date - timedelta(days=27)
    prior21_end = end_date - timedelta(days=7)
    prior21_rows = []
    for row in daily:
        try:
            rd = date.fromisoformat(row["date"])
            if prior21_start <= rd <= prior21_end:
                prior21_rows.append(row)
        except Exception:
            pass
    prior21_km = sum(num(r.get("distance_km")) or 0 for r in prior21_rows)
    prior21_avg_week = prior21_km / 3.0
    load_ratio = (w7["distance_km"] / prior21_avg_week) if prior21_avg_week > 0 else None
    load_trend = (
        "급증" if load_ratio is not None and load_ratio >= 1.30 else
        "증가" if load_ratio is not None and load_ratio >= 1.15 else
        "감소/안정" if load_ratio is not None else "자료 부족"
    )

    dated = []
    for a in activities:
        ad = parse_date(a.get("date", ""))
        if ad and ad <= end_date:
            dated.append((ad, a))
    dated.sort(key=lambda x: x[0])
    recent = [a for ad, a in dated if ad >= start7]
    latest_day = [a for ad, a in dated if ad == end_date]
    # v7: represent all Garmin activity records on the latest date as one daily session summary.
    # This avoids showing only a short cooldown/recovery fragment when the workout was split.
    latest = latest_day[-1] if latest_day else (dated[-1][1] if dated else {})
    latest_day_summary = dict(latest)
    if latest_day:
        distances = [num(a.get("distance_km")) or 0.0 for a in latest_day]
        total_km = sum(distances)
        def weighted(field):
            vals = [(num(a.get(field)), distances[i]) for i, a in enumerate(latest_day)]
            vals = [(v, w) for v, w in vals if v is not None and w > 0]
            return sum(v*w for v, w in vals) / sum(w for _, w in vals) if vals else num(latest.get(field))
        names = list(dict.fromkeys(str(a.get("name") or "러닝") for a in latest_day))
        labels = list(dict.fromkeys(str(a.get("te_label") or "") for a in latest_day if a.get("te_label")))
        descriptions = list(dict.fromkeys(str(a.get("description") or "").strip() for a in latest_day if str(a.get("description") or "").strip()))
        latest_day_summary.update({
            "date": end_date.isoformat(),
            "name": "하루 러닝 합산 (" + " + ".join(names) + ")",
            "distance_km": total_km,
            "pace_min_km": weighted("pace_min_km"),
            "avg_hr": weighted("avg_hr"),
            "max_hr": max([num(a.get("max_hr")) for a in latest_day if num(a.get("max_hr")) is not None] or [num(latest.get("max_hr"))]),
            "training_load": sum(num(a.get("training_load")) or 0 for a in latest_day),
            "te_label": " / ".join(labels) if labels else str(latest.get("te_label") or ""),
            "description": " | ".join(descriptions),
            "session_count": len(latest_day),
            "session_names": names,
        })

    vrows = []
    for v in vo2_series:
        vd = parse_date(v.get("date", ""))
        vv = num(v.get("vo2max_precise"))
        if vd and start30 <= vd <= end_date and vv is not None:
            vrows.append((vd, vv))
    vrows.sort()
    vo2_start = vrows[0][1] if vrows else None
    vo2_latest = vrows[-1][1] if vrows else num(data.get("vo2max_latest", {}).get("vo2max_precise"))
    vo2_change = (vo2_latest-vo2_start) if vo2_latest is not None and vo2_start is not None else None

    four_week_trend = build_four_week_trend(data, raw, end_date)

    hard_words = ("VO2MAX", "LACTATE_THRESHOLD", "TEMPO", "THRESHOLD", "인터벌", "LT ", "빌덥")
    hard_sessions = []
    for ad, a in dated:
        if ad >= end_date-timedelta(days=3):
            label = str(a.get("te_label") or "").upper()
            name = str(a.get("name") or "").upper()
            if any(word in label or word in name for word in hard_words):
                hard_sessions.append({"date": ad.isoformat(), "name": a.get("name", ""),
                                      "label": a.get("te_label", ""), "load": num(a.get("training_load"))})

    latest_for_metrics = latest_day_summary
    last_distance = num(latest_for_metrics.get("distance_km"))
    last_hr = num(latest_for_metrics.get("avg_hr"))
    last_load = num(latest_for_metrics.get("training_load"))
    last_pace = num(latest_for_metrics.get("pace_min_km"))
    last_label = str(latest_for_metrics.get("te_label") or "")
    note = str(latest_for_metrics.get("description") or "")
    fatigue_note = any(s in note.lower() for s in ("피곤", "퍼졌다", "힘들", "심박수 폭발", "통증", "아프"))
    load_high = w7["distance_km"] >= 60 or w7["load"] >= 600
    hard_cluster = len(hard_sessions) >= 2
    if fatigue_note or (load_high and hard_cluster) or (last_label.upper() in ("TEMPO", "VO2MAX", "LACTATE_THRESHOLD") and w7["running_days"] >= 5):
        recommendation = "휴식 권장. 몸이 무겁거나 피로가 남으면 완전 휴식, 회복되면 25–40분 아주 편한 조깅"
        intensity = "회복"
        rationale = "최근 주간 훈련량이 높고 최근 며칠 강도 세션이 겹쳤거나 마지막 기록에 피로 신호가 있습니다. 내일은 인터벌·템포·언덕 반복을 하지 마세요."
    elif load_high:
        recommendation = "30–45분 편안한 회복 조깅 또는 휴식"
        intensity = "낮음"
        rationale = "최근 7일 훈련량이 높은 편입니다. 페이스보다 대화 가능한 체감 강도와 편안한 심박을 우선하세요."
    else:
        recommendation = "35–50분 이지런"
        intensity = "낮음"
        rationale = "강도 세션을 추가하기보다 편안한 유산소로 진행하고, 피로가 남으면 시간을 줄이거나 쉬세요."

    recovery = recovery_metrics(raw, end_date)
    # v6 recovery-first override: low recovery score is a safety signal, not a cue
    # to preserve the planned workout. Score >=3 or short sleep + unbalanced HRV
    # suppresses intensity and long runs for the immediate recommendation.
    recovery_first = (recovery["score"] >= 3 or recovery["status"] in ("회복 저조", "회복 자료 부족")
                      or (recovery.get("sleep_hours") is not None and recovery["sleep_hours"] < 6
                          and str(recovery.get("hrv_status") or "").upper() in ("UNBALANCED", "LOW", "POOR")))
    if recovery_first:
        recommendation = "완전 휴식 우선. 몸 상태가 괜찮아도 20–30분 아주 편한 회복 조깅까지만; 인터벌·템포·장거리 금지"
        intensity = "회복/휴식"
        rationale = "v6 회복 우선 규칙: 회복 점수/수면/HRV 경고로 훈련 자극보다 회복을 우선합니다. " + ("; ".join(recovery["flags"]) if recovery["flags"] else recovery["status"])
    elif recovery["score"] >= 2:
        recommendation = recovery["advice"]
        intensity = "낮음"
        rationale = "회복 지표에서 주의 신호가 확인되어 강도 훈련을 낮춥니다: " + "; ".join(recovery["flags"]) + ". " + recovery["advice"]

    vo2_comment = (f"최근 30일 기록상 VO₂max {vo2_start:.1f} → {vo2_latest:.1f} ({vo2_change:+.1f}). "
                   "Garmin 추정치는 일시적 컨디션·심박 측정·환경 영향을 받을 수 있어 단독으로 체력 저하를 확정하지 않습니다."
                   if vo2_change is not None else "VO₂max 추세 자료가 부족해 변화량을 계산하지 못했습니다.")

    fitness = {"week_km": w7["distance_km"], "week_load": w7["load"], "latest_pace": last_pace,
               "latest_hr": last_hr, "vo2max": vo2_latest}
    race_config = read_json(args.race_config)
    race_plan = build_race_plan(race_config, end_date, fitness)

     # v9: Keep the original race training plan unchanged.
    # Recovery status is used for warnings and daily recommendations only.
    # Do not automatically reduce weekly mileage, quality workouts, or long runs.

    # Build report data and write Markdown + JSON outputs.
    generated_at = datetime.now().astimezone().isoformat(timespec="seconds")

    rolling = {
        int(row.get("period_days", 0)): row
        for row in data.get("rolling_windows", [])
        if isinstance(row, dict)
    }

    report_windows = {}
    for days, key, fallback in [
        (7, "7_days", w7),
        (14, "14_days", w14),
        (30, "30_days", w30),
    ]:
        source = rolling.get(days, {})
        report_windows[key] = {
            "distance_km": round1(
                num(source.get("distance_km")) if source else fallback["distance_km"]
            ),
            "load": round1(
                num(source.get("activity_load_sum", source.get("load")))
                if source else fallback["load"]
            ),
            "running_days": int(source.get("running_days", fallback["running_days"]))
            if source else fallback["running_days"],
            "sessions": int(source.get("sessions", fallback["sessions"]))
            if source else fallback["sessions"],
        }

    race_plan_summary = {
        "enabled": race_plan.get("enabled", False),
        "race_name": race_plan.get("race_name"),
        "race_date": race_plan.get("race_date"),
        "distance_km": race_plan.get("distance_km"),
        "goal_time": race_plan.get("goal_time"),
        "goal_pace_reference": race_plan.get("goal_pace_reference"),
        "days_left": race_plan.get("days_left"),
        "weeks": race_plan.get("weeks"),
    }

    next_week_adaptation = None
    recovery_return_adjustment = None
    
    report = {
        "generated_at": generated_at,
        "period_start": data.get("source_period", {}).get("start"),
        "period_end": end_date.isoformat(),
        "windows": report_windows,
        "latest_activity": latest_day_summary,
        "recommendation": recommendation,
        "intensity": intensity,
        "rationale": rationale,
        "recovery": {
    **recovery,
    "score_interpretation": (
        "규칙 기반 회복 경고 점수. 0점은 감지된 경고가 없다는 뜻이며 "
        "완전 회복이나 부상 위험이 없음을 보장하지 않음."
    ),
},
        "load_trend": load_trend,
        "load_ratio": round1(load_ratio),
        "vo2max_start": round1(vo2_start),
        "vo2max_latest": round1(vo2_latest),
        "vo2max_change": round1(vo2_change),
        "vo2max_comment": vo2_comment,
        "four_week_trend": four_week_trend,
        "hard_sessions": hard_sessions,
        "race_goal": race_config,
        "race_plan": race_plan,
        "race_plan_summary": race_plan_summary,
        "next_week_adaptation": next_week_adaptation,
        "recovery_return_adjustment": recovery_return_adjustment,
    }

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    json_path = out_dir / "coach_report.json"
    md_path = out_dir / "coach_report.md"

    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# Garmin 러닝 코칭 리포트",
        "",
        f"- 생성 시간: {generated_at}",
        f"- 분석 기준일: {end_date.isoformat()}",
        "",
        "## 최근 훈련량",
        "",
        "| 기간 | 거리 | 훈련 부하 | 러닝 일수 | 세션 |",
        "|---|---:|---:|---:|---:|",
    ]

    for days, key in [(7, "7_days"), (14, "14_days"), (30, "30_days")]:
        w = report_windows[key]
        lines.append(
            f"| {days}일 | {w['distance_km']} km | {w['load']} | "
            f"{w['running_days']}일 | {w['sessions']}회 |"
        )

    lines += [
        "",
        "## 최근 4주 훈련 추세",
        "",
        "| 기간 | 주간 거리 | 훈련 부하 | 평균 HRV | 평균 수면 | 평균 VO₂max | 최장 러닝 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for week in four_week_trend:
        period = f"{week['start'][5:]} ~ {week['end'][5:]}"
        display = lambda value, suffix="": f"{value}{suffix}" if value is not None else "자료 없음"
        lines.append(
            f"| {period} | {display(week['distance_km'], ' km')} | "
            f"{display(week['training_load'])} | {display(week['avg_hrv'])} | "
            f"{display(week['avg_sleep_hours'], '시간')} | {display(week['avg_vo2max'])} | "
            f"{display(week['longest_run_km'], ' km')} |"
        )
    lines += [
        "",
        "※ 최근 분석 기준일을 포함한 7일 단위 구간 4개입니다. HRV·수면·VO₂max는 해당 구간에서 확인된 일별 기록의 평균이며, 자료가 없으면 '자료 없음'으로 표시합니다.",
        "",
        "## 최근 러닝",
        "",
        f"- 날짜: {latest_day_summary.get('date', '자료 없음')}",
        f"- 거리: {round1(last_distance) if last_distance is not None else '자료 없음'} km",
        f"- 평균 페이스: {format_pace(last_pace)}",
        f"- 평균 심박: {last_hr if last_hr is not None else '자료 없음'} bpm",
        f"- 훈련 부하: {last_load if last_load is not None else '자료 없음'}",
        f"- 훈련 효과: {last_label or '자료 없음'}",
        "",
        "## 회복 상태",
        "",
        f"- 상태: {recovery['status']}",
        f"- 회복 점수: {recovery['score']}",
        f"- 점수 해석: {recovery['score']}점은 규칙 기반 회복 경고 점수이며, 0점은 감지된 경고가 없다는 뜻이지 완전 회복을 보장하지 않습니다.",
        f"- 수면: {recovery.get('sleep_hours')}시간",
        f"- 수면 점수: {recovery.get('sleep_score')}",
        f"- 야간 HRV: {recovery.get('hrv_last_night')}",
        f"- 주간 HRV 평균: {recovery.get('hrv_weekly_avg')}",
        f"- HRV 상태: {recovery.get('hrv_status')}",
        f"- Body Battery: {recovery.get('body_battery_latest')}",
        f"- 회복 권고: {recovery['advice']}",
        "",
        "## 오늘 훈련 권고",
        "",
        f"- 강도: {intensity}",
        f"- 권고: {recommendation}",
        f"- 근거: {rationale}",
        "",
        "## 훈련 부하 추세",
        "",
        f"- 추세: {load_trend}",
        f"- 최근 7일 / 이전 21일 주평균 비율: {load_ratio:.2f}" if load_ratio is not None else "- 부하 비율: 자료 부족",
        "",
        "### 훈련량 해석",
        (
            "- 경고: 최근 7일 훈련량이 이전 21일 주평균보다 50% 이상 높습니다. "
            "피로 누적과 통증 여부를 확인하고 회복일을 충분히 확보하세요."
            if load_ratio is not None and load_ratio >= 1.50 else
            "- 최근 훈련량 변화는 회복 상태와 함께 판단하세요."
        ),
        "- 이 경고는 회복 상태 확인용이며, 저장된 대회 훈련 계획의 주간 목표나 핵심 훈련을 자동 변경하지 않습니다.",

        "",
        "## VO₂max 추세",
        "",
        vo2_comment,
        "",
        "## 최근 강도 훈련",
        "",
    ]

    if hard_sessions:
        for session in hard_sessions:
            lines.append(
                f"- {session['date']} | {session['name']} | "
                f"{session['label']} | 부하 {session['load']}"
            )
    else:
        lines.append("- 최근 3일간 확인된 강도 훈련 기록 없음")

    lines += ["", "## 목표 대회 및 훈련 계획", ""]

    if race_plan.get("enabled"):
        lines += [
            f"- 대회: {race_plan.get('race_name')}",
            f"- 날짜: {race_plan.get('race_date')}",
            f"- 거리: {race_plan.get('distance_km')} km",
            f"- 목표 기록: {race_plan.get('goal_time')}",
            f"- 목표 페이스 참고: {race_plan.get('goal_pace_reference')}",
            f"- 대회까지: {race_plan.get('days_left')}일",
            "",
        ]

        for week in race_plan.get("plan", []):
            lines += [
                f"### {week['week']}주차 | {week['start']} ~ {week['end']}",
                f"- 단계: {week['phase']}",
                f"- 주간 목표: {week['target_km']} km",
                f"- 장거리: {week['long_run_km']} km",
                f"- 핵심 훈련: {week['key_workout']}",
                "",
            ]
            lines.extend(f"- {day}" for day in week["weekly_structure"])
            lines += [f"- 참고: {week['note']}", ""]
    else:
        lines.append(race_plan.get("message", "대회 계획 자료 없음"))

    lines += [
        "",
        "## 참고",
        "",
        "이 리포트는 무료 오프라인 규칙 기반 분석입니다.",
        "회복 지표와 통증을 우선 확인하고, 피로가 심하면 훈련 강도를 낮추거나 휴식하세요.",
        "",
    ]

    md_path.write_text("\n".join(lines), encoding="utf-8")

    print(f"Report created: {md_path}")
    print(f"JSON created: {json_path}")


if __name__ == "__main__":
    main()
