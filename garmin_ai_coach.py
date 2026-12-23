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

    # v7: adapt the next week's actual race-plan template (target, key workout,
    # long run and each weekday), not just the separate daily advice list.
    next_week_adaptation = None
    if race_plan.get("enabled") and race_plan.get("plan"):
        upcoming = next((wk for wk in race_plan["plan"]
                        if parse_date(wk.get("end")) is not None and parse_date(wk.get("end")) >= end_date + timedelta(days=1)), None)
        if upcoming:
            if recovery_first:
                plan_factor, long_cap = 0.60, 12
                level = "회복 우선/강한 경고"
                key = "회복 주간: 강도 훈련 없이 짧은 이지런만; 통증·피로 시 휴식"
                weekday_plan = ["월: 휴식", "화: 25–40분 아주 편한 이지런 또는 휴식",
                                "수: 30–40분 아주 편한 이지런 또는 휴식", "목: 휴식 또는 20–30분 회복 조깅",
                                "금: 휴식", "토: 짧은 이지런; 장거리 금지", "일: 30–45분 아주 편한 이지런 또는 휴식"]
                reason = "회복 우선 override: 수면/HRV/회복 점수 경고. 주간 목표와 장거리·강도 훈련을 함께 감량."
            elif recovery["status"] in ("회복 저조", "회복 자료 부족"):
                plan_factor, long_cap = 0.65, 12
                level = "회복 저조/자료 부족"
                key = "강도 훈련 보류; 편안한 이지런 위주"
                weekday_plan = ["월: 휴식", "화: 30–40분 이지런", "수: 30–45분 이지런", "목: 휴식 또는 30분 회복 조깅",
                                "금: 휴식", "토: 60–75분 편안한 러닝 (최대 12km)", "일: 30–45분 이지런 또는 휴식"]
                reason = "회복 저조 또는 자료 부족으로 다음 주 훈련량을 감량하고 강도 세션을 제외."
            elif recovery["status"] == "회복 주의" or suppress_quality:
                plan_factor, long_cap = 0.80, 16
                level = "회복 주의/최근 강도 집중"
                key = "역치·인터벌 대신 40–50분 이지런; 상태 회복 후 품질 세션 재검토"
                weekday_plan = ["월: 휴식", "화: 40–50분 이지런; 강도 훈련 제외", "수: 40–50분 편안한 이지런",
                                "목: 30–45분 이지런 + 스트라이드 생략", "금: 휴식 또는 20–30분 회복 조깅",
                                "토: 편안한 장거리 최대 16km; MP/후반 가속 금지", "일: 30–45분 이지런 또는 휴식"]
                reason = "회복 주의 또는 최근 강도 세션 중복으로 다음 주 거리·강도·장거리까지 자동 축소."
            else:
                plan_factor, long_cap = 1.0, None
                level = "회복 신호 양호"
                key = upcoming.get("key_workout", "계획된 품질 세션")
                weekday_plan = upcoming.get("weekly_structure", [])
                reason = "별도 회복 감량 신호 없음. 매일 컨디션과 통증을 재확인."
            original_target = num(upcoming.get("target_km")) or 0.0
            new_target = round(original_target * plan_factor, 1)
            original_long = num(upcoming.get("long_run_km")) or 0.0
            new_long = min(round(original_long * plan_factor, 1), long_cap) if long_cap else original_long
            if long_cap is not None:
                new_target = min(new_target, round(max(0.0, new_long) + 4 * 8.0, 1))
            upcoming["original_target_km"] = original_target
            upcoming["target_km"] = new_target
            upcoming["original_long_run_km"] = original_long
            upcoming["long_run_km"] = new_long
            upcoming["key_workout"] = key
            upcoming["weekly_structure"] = weekday_plan
            upcoming["recovery_adjustment"] = {"applied": plan_factor < 1.0, "level": level,
                "factor": plan_factor, "reason": reason, "original_target_km": original_target,
                "adjusted_target_km": new_target, "original_long_run_km": original_long,
                "adjusted_long_run_km": new_long, "intensity_suppressed": plan_factor < 1.0}
            next_week_adaptation = upcoming["recovery_adjustment"]

    # v8: after a recovery-adjusted week, do not jump straight back to the
    # unmodified plan. Cap the following week against the recovery-week target.
    recovery_return_adjustment = None
    if race_plan.get("enabled") and race_plan.get("plan") and next_week_adaptation:
        plan_items = race_plan["plan"]
        current_idx = next((i for i, wk in enumerate(plan_items)
                           if wk.get("recovery_adjustment") == next_week_adaptation), -1)
        if current_idx >= 0 and current_idx + 1 < len(plan_items):
            recovery_week = plan_items[current_idx]
            return_week = plan_items[current_idx + 1]
            recovery_target = num(recovery_week.get("target_km")) or 0.0
            original_return_target = num(return_week.get("target_km")) or 0.0
            return_cap = min(recovery_target * 1.15,
                             (num(w7.get("distance_km")) or recovery_target) * 1.10)
            adjusted_return = round(min(original_return_target, return_cap), 1)
            original_return_long = num(return_week.get("long_run_km")) or 0.0
            long_cap = min(original_return_long,
                           max(0.0, (num(recovery_week.get("long_run_km")) or 0.0) + 2.0),
                           max(0.0, adjusted_return * 0.35))
            if adjusted_return < original_return_target:
                return_week["original_target_km"] = original_return_target
                return_week["target_km"] = adjusted_return
                return_week["original_long_run_km"] = original_return_long
                return_week["long_run_km"] = round(long_cap, 1)
                return_week["key_workout"] = "회복 후 복귀 주간: 첫 강도 세션은 컨디션 양호할 때만 짧게; 거리·장거리 점진 복귀"
                return_week["weekly_structure"] = [
                    "월: 휴식", "화: 35–45분 편안한 이지런; 회복 양호 시 짧은 스트라이드만",
                    "수: 40–50분 이지런", "목: 30–45분 이지런 또는 휴식",
                    "금: 휴식", f"토: 편안한 장거리 최대 {round(long_cap,1)}km; MP/후반 가속 금지",
                    "일: 30–45분 이지런 또는 휴식; 토요일 피로 시 휴식"
                ]
                return_week["recovery_return_adjustment"] = {
                    "applied": True, "original_target_km": original_return_target,
                    "adjusted_target_km": adjusted_return, "weekly_cap_km": round(return_cap,1),
                    "original_long_run_km": original_return_long, "adjusted_long_run_km": round(long_cap,1),
                    "reason": "회복 주간 직후 원래 계획으로 급증하지 않도록 회복 주간 목표에서 최대 15% 증가, 최근 7일 거리의 110% 이내로 제한."
                }
                recovery_return_adjustment = return_week["recovery_return_adjustment"]

    # Map weekday to a simple planned session and adjust using recovery.
    weekday = end_date.weekday()  # Monday=0
    if weekday == 0:
        planned_today = "휴식 또는 30–45분 회복 조깅"
    elif weekday == 1:
        planned_today = "역치/템포 훈련 (워밍업·쿨다운 포함)"
    elif weekday == 2:
        planned_today = "45–60분 이지런"
    elif weekday == 3:
        planned_today = "짧은 인터벌 또는 언덕 반복 (회복 양호 시에만)"
    elif weekday == 4:
        planned_today = "휴식 또는 30–40분 회복 조깅"
    elif weekday == 5:
        planned_today = "대회 특화 중거리/장거리 훈련"
    else:
        planned_today = "60–90분 이지런 또는 주간 장거리; 피로 시 단축"

    adjusted_today = planned_today
    adjustment_reason = "회복 지표와 최근 훈련량에 따라 계획 세션을 확인하세요."
    if recovery_first:
        adjusted_today = "완전 휴식 우선; 상태가 괜찮을 때만 20–30분 아주 편한 조깅. 강도·장거리 금지"
        adjustment_reason = "v6 회복 우선 규칙: 회복 점수/수면/HRV 경고가 있어 예정 세션을 대체합니다. 주간 거리 보충 금지."
    elif recovery["status"] in ("회복 저조", "회복 자료 부족"):
        adjusted_today = "휴식 또는 20–40분 아주 편한 회복 조깅; 강도 훈련 금지"
        adjustment_reason = recovery["status"] + " 상태이므로 예정된 강도/장거리 훈련을 낮춥니다."
    elif recovery["status"] == "회복 주의":
        adjusted_today = "30–45분 이지런 또는 휴식; 강도 세션은 쉬운 유산소로 대체"
        adjustment_reason = "회복 주의 신호가 있어 강도 훈련을 낮춥니다."
    elif load_high and hard_cluster:
        adjusted_today = "휴식 또는 25–40분 아주 편한 회복 조깅"
        adjustment_reason = "주간 훈련량이 높고 최근 강도 세션이 겹쳐 회복을 우선합니다."

    race_plan["today_session"] = {
        "date": end_date.isoformat(), "planned": planned_today,
        "adjusted": adjusted_today, "reason": adjustment_reason,
        "recovery_status": recovery["status"],
        "note": "요일과 회복/훈련부하 규칙을 이용한 권고입니다."
    }

    # Weekly plan-versus-actual tracking and conservative adjustment of remaining days.
    week_start = end_date - timedelta(days=end_date.weekday())
    week_end = week_start + timedelta(days=6)
    week_activities = [(ad, a) for ad, a in dated if week_start <= ad <= end_date]
    actual_by_date = {}
    for ad, a in week_activities:
        actual_by_date.setdefault(ad.isoformat(), []).append(a)
    planned_by_weekday = {
        0: "휴식 또는 회복 조깅",
        1: "역치/템포 훈련",
        2: "이지런",
        3: "짧은 인터벌/언덕 반복 (회복 양호 시)",
        4: "휴식 또는 회복 조깅",
        5: "대회 특화 중거리/장거리",
        6: "이지런 또는 주간 장거리",
    }
    def classify_actual_workout(names):
        text = " ".join(str(x).lower() for x in names)
        if any(x in text for x in ("mp", "마라톤 페이스", "목표 페이스")) and any(x in text for x in ("존2", "z2", "110분", "분")):
            return "장시간 Z2 + MP 혼합 훈련"
        if any(x in text for x in ("인터벌", "× 16", "×16", "vo2", "300m", "400m", "800m")):
            return "인터벌/VO₂max"
        if any(x in text for x in ("존2", "z2", "이지", "회복")):
            return "이지런/유산소"
        if any(x in text for x in ("템포", "역치", "threshold")):
            return "템포/역치"
        if any(x in text for x in ("장거리", "long run", "lsd")):
            return "장거리"
        return "기록명 기반 분류 불확실"

    weekly_rows = []
    for offset in range(7):
        day = week_start + timedelta(days=offset)
        planned = planned_by_weekday[day.weekday()]
        day_acts = actual_by_date.get(day.isoformat(), [])
        actual_km = sum(num(a.get("distance_km")) or 0 for a in day_acts)
        actual_names = [str(a.get("name") or "러닝") for a in day_acts]
        if day <= end_date:
            status = "실제 훈련 있음" if actual_km > 0 else ("계획 휴식/미기록" if day.weekday() in (0, 4) else "훈련 미기록")
        else:
            status = "예정"
        weekly_rows.append({
            "date": day.isoformat(), "planned": planned,
            "actual_km": round1(actual_km), "actual_names": actual_names,
            "actual_workout_type": classify_actual_workout(actual_names), "status": status
        })

    remaining_adjustments = []
    suppress_quality = recovery["score"] >= 2 or len(hard_sessions) >= 2 or (load_high and hard_cluster)
    recovery_first_week = recovery_first and (len(hard_sessions) >= 1 or load_high or recovery["score"] >= 4)
    for row in weekly_rows:
        day = parse_date(row["date"])
        if day is None or day <= end_date:
            continue
        original = row["planned"]
        adjusted = original
        reason = "현재 규칙상 별도 조정 신호 없음. 당일 회복 상태와 통증을 재확인."
        if recovery_first_week:
            adjusted = "휴식 우선; 상태가 괜찮을 때만 20–30분 아주 편한 조깅. 강도/장거리 금지"
            reason = "v6 회복 우선 규칙과 최근 고부하/강도 세션을 반영. 주간 거리 채우기 금지."
        elif recovery["status"] in ("회복 저조", "회복 자료 부족"):
            adjusted = "휴식 또는 20–40분 아주 편한 조깅; 강도/장거리 훈련 금지"
            reason = "오늘 회복 저조/자료 부족 신호가 있어 남은 주 훈련을 보수적으로 조정."
        elif recovery["status"] == "회복 주의" or suppress_quality:
            if any(word in original for word in ("역치", "템포", "인터벌", "언덕", "장거리", "중거리")):
                adjusted = "30–45분 이지런 또는 휴식; 강도/장거리 세션은 연기하거나 축소"
                reason = "회복 주의 또는 최근 강도 세션 중복으로 품질 훈련·장거리를 낮춤."
            else:
                adjusted = "30–45분 편안한 이지런 또는 휴식"
                reason = "회복 주의 신호로 시간과 강도를 낮춤."
        remaining_adjustments.append({
            "date": row["date"], "original": original, "adjusted": adjusted, "reason": reason
        })

    # Recalculate a sensible remaining-week volume target from recent training,
    # current-week completed mileage, recovery signals, and hard-session density.
    completed_week_km = sum(num(a.get("distance_km")) or 0 for _, a in week_activities)
    planned_week_km = round1(w7["distance_km"]) or 0
    if recovery_first_week:
        volume_factor = 0.60
        week_volume_advice = "회복 우선 override: 다음 주 기본 목표를 최근 7일 기준의 약 60%로 낮추고 강도·장거리 훈련을 제외합니다. 이번 주 추가 거리 보충은 권고하지 않습니다."
    elif recovery["status"] in ("회복 저조", "회복 자료 부족"):
        volume_factor = 0.65
        week_volume_advice = "회복 저조/자료 부족: 이번 주 목표량을 최근 7일 기준의 약 65%로 낮추고 강도·장거리는 보류."
    elif recovery["status"] == "회복 주의" or suppress_quality or (load_ratio is not None and load_ratio >= 1.30):
        volume_factor = 0.80
        week_volume_advice = "회복 주의/강도 세션 집중/최근 거리 급증: 이번 주 목표량을 최근 7일 기준의 약 80%로 낮추고 품질 훈련은 이지런으로 대체."
    elif load_ratio is not None and load_ratio >= 1.15:
        volume_factor = 0.90
        week_volume_advice = "최근 7일 거리가 직전 3주 평균보다 증가: 주간 목표를 90% 수준으로 보수 조정하고 강도·장거리 중복을 피합니다."
    else:
        volume_factor = 1.00
        week_volume_advice = "회복 지표와 최근 거리 추세상 큰 주의 신호 없음: 최근 7일 거리를 참고 목표로 삼되 당일 상태에 따라 조절."
    adjusted_week_target = round(planned_week_km * volume_factor, 1)
    remaining_km = max(0.0, round(adjusted_week_target - completed_week_km, 1))
    future_rows = [row for row in weekly_rows if parse_date(row["date"]) and parse_date(row["date"]) > end_date]
    # Never chase a missed mileage target; distribute only a conservative amount
    # across remaining days and keep one long/quality session at most.
    future_run_days = [row for row in future_rows if parse_date(row["date"]).weekday() not in (0, 4)]
    if recovery["status"] in ("회복 저조", "회복 자료 부족"):
        per_day_cap = 6.0
    elif recovery["status"] == "회복 주의" or suppress_quality:
        per_day_cap = 8.0
    else:
        per_day_cap = 12.0
    normal_recovery_daily_limit = per_day_cap
    # In a recovery-first override, zero is the actual prescribed km cap.
    # Keep the usual day limit separately as informational context only.
    if recovery_first_week:
        per_day_cap = 0.0
    safe_remaining_target = min(remaining_km, len(future_run_days) * per_day_cap)
    # Weekly distance is a ceiling/reference, never a quota. With poor recovery
    # after a hard session or high load, do not recommend any mileage catch-up.
    if recovery_first_week:
        safe_remaining_target = 0.0
        week_volume_advice += " 회복 우선 경고: 남은 주간 거리 목표를 0km로 설정(추가 러닝/거리 보충 불필요)."
    if safe_remaining_target < remaining_km:
        week_volume_advice += f" 남은 거리 목표는 안전 상한으로 {safe_remaining_target:.1f}km로 제한하며 부족분을 다음 주에 몰아서 보충하지 않습니다."
    daily_caps = []
    if future_run_days:
        base_share = safe_remaining_target / len(future_run_days)
        for row in future_rows:
            day = parse_date(row["date"])
            if day.weekday() in (0, 4):
                cap = 0.0
                instruction = "휴식 권장; 원하면 20–30분 회복 조깅"
            else:
                cap = round(min(per_day_cap, base_share), 1)
                instruction = f"이지런 {cap:.1f}km 이내; 대화 가능한 강도"
            if recovery_first_week:
                instruction = "휴식 우선; 필요 시 20–30분 아주 편한 조깅만. 거리 채우기 금지"
                cap = 0.0
            elif recovery["status"] in ("회복 저조", "회복 자료 부족"):
                instruction = "휴식 또는 아주 편한 20–40분; 강도·장거리 금지"
                cap = min(cap, 6.0)
            elif recovery["status"] == "회복 주의" or suppress_quality:
                instruction = "이지런만; 인터벌·템포·장거리 강훈련 제외"
                cap = min(cap, 8.0)
            daily_caps.append({
                "date": row["date"], "original": row["planned"],
                "adjusted": instruction, "km_cap": cap,
                "reason": week_volume_advice
            })

    race_plan["weekly_adaptation"] = {
        "week_start": week_start.isoformat(), "week_end": week_end.isoformat(),
        "comparison": weekly_rows, "remaining_adjustments": daily_caps,
        "volume": {
            "recent_7d_reference_km": round1(planned_week_km),
            "completed_this_week_km": round1(completed_week_km),
            "recovery_adjusted_week_target_km": adjusted_week_target,
            "theoretical_remaining_km": remaining_km,
            "safe_remaining_km_cap": round1(safe_remaining_target),
            "remaining_days": len(future_rows),
            "remaining_run_days": len(future_run_days),
            "per_day_cap_km": per_day_cap,
            "normal_recovery_daily_limit_km": normal_recovery_daily_limit,
            "factor": volume_factor,
            "weekly_target_is_ceiling_not_quota": True,
            "recovery_first_zero_remaining": recovery_first_week,
            "advice": week_volume_advice
        },
        "adjustment_trigger": {
            "recovery_status": recovery["status"], "recovery_score": recovery["score"],
            "hard_sessions_last_4_days": len(hard_sessions), "recent_7d_km": round1(w7["distance_km"]),
            "quality_sessions_reduced": suppress_quality,
            "load_trend": load_trend, "load_ratio_vs_prior_21d_weekly_avg": round1(load_ratio)
        },
        "note": "이번 주 실제 기록과 최근 7일 훈련량을 비교해 회복 상태에 따라 남은 주 목표량과 하루 상한을 재계산합니다. 누락된 훈련을 몰아서 보충하지 않는 보수적 규칙 기반 조정입니다."
    }

    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "mode": "free_rules_based_garmin_recovery_first_racecoach_v8",
        "coaching_version": "v8_recovery_return_and_actual_workout_classification",
        "recovery_first_override": recovery_first,
        "recovery_return_adjustment": recovery_return_adjustment,
        "period_end": end_date.isoformat(),
        "windows": {"7_days": w7, "14_days": w14, "30_days": w30},
        "load_trend": {
            "prior_21d_total_km": round1(prior21_km),
            "prior_21d_weekly_average_km": round1(prior21_avg_week),
            "latest_7d_km": round1(w7["distance_km"]),
            "latest_vs_prior_weekly_average_ratio": round1(load_ratio),
            "status": load_trend,
            "note": "최근 7일과 직전 21일 주간 평균을 비교하는 규칙 기반 참고 지표입니다. 의학적 ACWR 판정은 아닙니다."
        },
        "latest_activity": {
            "date": latest_for_metrics.get("date"), "name": latest_for_metrics.get("name"),
            "distance_km": round1(last_distance), "pace_min_km": round1(last_pace),
            "avg_hr": last_hr, "max_hr": latest_for_metrics.get("max_hr"),
            "training_load": round1(last_load), "training_effect": last_label,
            "description": note, "session_count": latest_for_metrics.get("session_count", 1),
            "session_names": latest_for_metrics.get("session_names", [latest_for_metrics.get("name", "")]),
            "aggregation": "all_activity_records_on_latest_date_summed"
        },
        "vo2max": {"start_30d": round1(vo2_start), "latest": round1(vo2_latest), "change_30d": round1(vo2_change)},
        "recovery": recovery,
        "hard_sessions_last_4_days": hard_sessions,
        "next_workout": {"recommendation": recommendation, "intensity": intensity, "reason": rationale},
        "race_plan": race_plan,
        "next_week_plan_adjustment": next_week_adaptation,
        "checks": [
            "아침에 다리 통증·피로·수면 상태를 확인하고 하나라도 뚜렷하게 나쁘면 휴식",
            "회복 조깅은 대화 가능한 강도. 목표 페이스를 맞추려고 심박을 억지로 끌어올리지 않기",
            "통증이 달리면서 악화되거나 비정상적인 심박·어지럼이 있으면 중단",
            "러닝 후 수분과 탄수화물·단백질 섭취, 충분한 수면"
        ],
        "notice": "무료 규칙 기반 분석이며 생성형 AI나 의료 진단이 아닙니다. Garmin 지표와 훈련 기록을 바탕으로 보수적인 운동 권고를 제공합니다."
    }

    def km(v):
        return f"{v:.2f} km"
    md = [
        "# Garmin 무료 러닝 코칭 리포트",
        f"- 분석 기준일: {end_date.isoformat()}",
        "- 방식: Garmin JSON 구조를 읽는 무료 Python 규칙 기반 코칭 (외부 AI/API 호출 없음)",
        "",
        "## 훈련량 추세",
        f"- 최근 7일: {km(w7['distance_km'])} / {w7['running_days']} 러닝일 / 부하 {w7['load']:.1f}",
        f"- 최근 14일: {km(w14['distance_km'])} / {w14['running_days']} 러닝일 / 부하 {w14['load']:.1f}",
        f"- 최근 30일: {km(w30['distance_km'])} / {w30['running_days']} 러닝일 / 부하 {w30['load']:.1f}",
        "",
        "## 훈련량 증가/감소 추세",
        f"- 직전 21일 주간 평균: {prior21_avg_week:.1f} km",
        f"- 최근 7일: {w7['distance_km']:.1f} km / 비교 비율: {load_ratio:.2f}" if load_ratio is not None else f"- 최근 7일: {w7['distance_km']:.1f} km / 비교 비율 자료 부족",
        f"- 추세 판정: {load_trend}",
        "- 최근 거리 급증 시 회복 상태와 관계없이 다음 주 거리/강도 증가를 보수적으로 제한합니다.",
        "- v6: 주간 목표는 상한/참고치이며 의무량이 아닙니다. 회복 경고 시 부족한 거리를 채우지 않습니다.",
        "",
        "## 최근 러닝",
        f"- {latest_for_metrics.get('date','자료 없음')} {latest_for_metrics.get('name','')}",
        f"- 같은 날 Garmin 활동 {latest_for_metrics.get('session_count', 1)}개를 합산한 하루 요약 (개별 활동 조각이 아닌 일일 총거리)",
        f"- 거리 {km(last_distance) if last_distance is not None else '자료 없음'}, 평균 페이스 {last_pace:.2f} min/km" if last_pace is not None else f"- 거리 {km(last_distance) if last_distance is not None else '자료 없음'}, 페이스 자료 없음",
        f"- 평균 심박 {last_hr if last_hr is not None else '자료 없음'} bpm / 훈련 부하 {last_load if last_load is not None else '자료 없음'} / 효과 {last_label or '자료 없음'}",
        f"- 메모: {note or '없음'}",
        "",
        "## VO₂max 추세",
        f"- {vo2_comment}",
        "",
        "## 회복 상태 (수면·HRV·Body Battery)",
        f"- 상태: {recovery['status']} / 규칙 점수 {recovery['score']}",
        f"- 수면: {recovery['sleep_hours'] if recovery['sleep_hours'] is not None else '자료 없음'}시간, 점수 {recovery['sleep_score'] if recovery['sleep_score'] is not None else '자료 없음'}",
        f"- HRV: 야간 {recovery['hrv_last_night'] if recovery['hrv_last_night'] is not None else '자료 없음'}, 주간 평균 {recovery['hrv_weekly_avg'] if recovery['hrv_weekly_avg'] is not None else '자료 없음'}, 상태 {recovery['hrv_status'] or '자료 없음'}",
        f"- Body Battery: {recovery['body_battery_latest'] if recovery['body_battery_latest'] is not None else '자료 없음'}",
        "- 신호: " + ("; ".join(recovery["flags"]) if recovery["flags"] else "뚜렷한 경고 신호 없음 또는 자료 제한"),
        f"- 권고: {recovery['advice']}",
        "",
        "## 최근 4일 강도 세션 감지",
    ]
    if hard_sessions:
        md.extend([f"- {s['date']}: {s['name']} ({s['label'] or '강도 추정'}, 부하 {s['load'] if s['load'] is not None else '자료 없음'})" for s in hard_sessions])
    else:
        md.append("- 강도 세션으로 분류된 기록 없음")
    md += ["", "## 다음 훈련 권고", f"**{recommendation}** (강도: {intensity})", "", rationale, "",
           "## 오늘의 대회 훈련계획 조정"]
    today_plan = race_plan.get("today_session", {})
    md += [f"- 날짜: {today_plan.get('date', end_date.isoformat())}",
           f"- 원래 예정: {today_plan.get('planned', '자료 없음')}",
           f"- 회복 반영 권고: **{today_plan.get('adjusted', recommendation)}**",
           f"- 조정 이유: {today_plan.get('reason', rationale)}",
           f"- 참고: {today_plan.get('note', '자료 없음')}", "", "## 대회 훈련 계획"]
    if race_plan.get("enabled"):
        md += [f"- 대회: {race_plan['race_name']} / {race_plan['race_date']} / {race_plan['distance_km']} km / 목표 {race_plan['goal_time'] or '미입력'}",
               f"- 남은 기간: {race_plan['days_left']}일 / 계획 주수: {race_plan['weeks']}",
               "- " + race_plan["notice"], ""]
        for wk in race_plan["plan"]:
            md += [f"### {wk['week']}주차 ({wk['start']}~{wk['end']}) - {wk['phase']}",
                   f"- 주간 목표: {wk['target_km']} km" + (f" (회복 조정 전 {wk['original_target_km']} km)" if wk.get('recovery_adjustment', {}).get('applied') else ""),
                   f"- 핵심 훈련: {wk['key_workout']}"] + ["- " + x for x in wk["weekly_structure"]]
            md += [f"- 참고: {wk['note']}", ""]
    else:
        md += [race_plan.get("message", "대회 계획 미설정"), "- data/race_goal.json에 대회 정보를 입력하면 계획을 생성합니다.", ""]
    next_adjust = report.get("next_week_plan_adjustment")
    if next_adjust:
        md += ["", "## 다음 주 기본 훈련계획 자동 감량 (v7)",
               f"- 조정 수준: {next_adjust.get('level')}",
               f"- 주간 목표: {next_adjust.get('original_target_km')} km → **{next_adjust.get('adjusted_target_km')} km**",
               f"- 장거리: {next_adjust.get('original_long_run_km')} km → **{next_adjust.get('adjusted_long_run_km')} km**",
               f"- 강도 훈련 억제: {'예' if next_adjust.get('intensity_suppressed') else '아니오'}",
               f"- 이유: {next_adjust.get('reason')}", "- 아래 대회 계획의 첫 주 일정은 이 회복 조정이 반영된 버전입니다.", ""]
    if recovery_return_adjustment:
        md += ["", "## 회복 주간 이후 점진적 복귀 조정 (v8)",
               f"- 원래 복귀 주간 목표: {recovery_return_adjustment.get('original_target_km')} km",
               f"- 조정 후 목표: **{recovery_return_adjustment.get('adjusted_target_km')} km**",
               f"- 주간 거리 상한: {recovery_return_adjustment.get('weekly_cap_km')} km",
               f"- 장거리: {recovery_return_adjustment.get('original_long_run_km')} km → {recovery_return_adjustment.get('adjusted_long_run_km')} km",
               f"- 이유: {recovery_return_adjustment.get('reason')}", ""]
    weekly_adapt = race_plan.get("weekly_adaptation", {})
    if weekly_adapt:
        md += ["", "## 이번 주 계획 대비 실제 훈련 및 남은 일정 조정",
               f"- 주간 기간: {weekly_adapt.get('week_start')}~{weekly_adapt.get('week_end')}",
               "- 실제 활동과 기본 계획 비교:"]
        for row in weekly_adapt.get("comparison", []):
            actual = f"{row['actual_km']:.1f} km" if row.get("actual_km") is not None else "기록 없음"
            names = ", ".join(row.get("actual_names", [])) or "활동 없음"
            md.append(f"  - {row['date']}: 계획 {row['planned']} / 실제 {actual} / 유형 {row.get('actual_workout_type', '자료 없음')} ({names}) / {row['status']}")
        volume = weekly_adapt.get("volume", {})
        md += ["", "- 주간 거리 재계산:",
               f"  - 최근 7일 기준 거리: {volume.get('recent_7d_reference_km', '자료 없음')} km",
               f"  - 이번 주 실제 누적: {volume.get('completed_this_week_km', '자료 없음')} km",
               f"  - 회복 반영 주간 목표: {volume.get('recovery_adjusted_week_target_km', '자료 없음')} km",
               f"  - 계산상 남은 거리: {volume.get('theoretical_remaining_km', '자료 없음')} km",
               f"  - 이번 주 추가 권고 거리: {volume.get('safe_remaining_km_cap', '자료 없음')} km (거리 채우기 의무 아님)",
               f"  - 이번 주 실제 권고 하루 거리 상한: {volume.get('per_day_cap_km', '자료 없음')} km",
               f"  - 일반 회복 상태에서 참고하는 1회 러닝 제한: 최대 {volume.get('normal_recovery_daily_limit_km', '자료 없음')} km (현재 회복 우선 override에는 적용하지 않음)",
               f"  - 거리 조정 이유: {volume.get('advice', '')}",
               "", "- 남은 날짜별 조정:"]
        for item in weekly_adapt.get("remaining_adjustments", []):
            md.append(f"  - {item['date']}: 원래 {item['original']} → **{item['adjusted']}** (최대 {item.get('km_cap', 0)} km)")
            md.append(f"    - 이유: {item['reason']}")
        trigger = weekly_adapt.get("adjustment_trigger", {})
        md += ["", f"- 조정 기준: 회복 {trigger.get('recovery_status')} (점수 {trigger.get('recovery_score')}), 최근 4일 강도 세션 {trigger.get('hard_sessions_last_4_days')}회, 최근 7일 {trigger.get('recent_7d_km')} km",
               f"- 참고: {weekly_adapt.get('note', '')}", ""]
    md += ["## 체크리스트"]
    md.extend("- " + x for x in report["checks"])
    md += ["", "## 참고", report["notice"], ""]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out/"coach_report.md").write_text("\n".join(md), encoding="utf-8")
    (out/"coach_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Report created: {out/'coach_report.md'}")
    print(f"JSON created: {out/'coach_report.json'}")


if __name__ == "__main__":
    main()
