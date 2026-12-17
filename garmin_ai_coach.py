#!/usr/bin/env python3
"""Free, data-structure-aware Garmin running coach. No external AI/API calls."""
import argparse, json
from pathlib import Path
from datetime import date, datetime, timedelta

def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def num(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None

def round1(v):
    return None if v is None else round(v, 1)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", help="garmin_analysis.json")
    ap.add_argument("--out", default="data/coach/latest")
    args = ap.parse_args()
    data = read_json(args.input)

    activities = data.get("activities", [])
    daily = data.get("daily_totals", [])
    vo2_series = data.get("vo2max_series", [])
    end_date = date.fromisoformat(data.get("source_period", {}).get("end") or
                                  max([x.get("date","") for x in daily] or [date.today().isoformat()]))
    start7, start14, start30 = end_date-timedelta(days=6), end_date-timedelta(days=13), end_date-timedelta(days=29)

    def in_range(row, start):
        try: return start <= date.fromisoformat(row["date"]) <= end_date
        except Exception: return False

    def window(start):
        rows = [r for r in daily if in_range(r, start)]
        return {
            "distance_km": sum(num(r.get("distance_km")) or 0 for r in rows),
            "load": sum(num(r.get("training_load")) or 0 for r in rows),
            "running_days": sum(1 for r in rows if (num(r.get("distance_km")) or 0) > 0),
            "sessions": sum(int(r.get("sessions") or 0) for r in rows),
        }
    w7, w14, w30 = window(start7), window(start14), window(start30)

    dated = []
    for a in activities:
        try:
            ad = date.fromisoformat(a.get("date", ""))
            if ad <= end_date: dated.append((ad, a))
        except Exception: pass
    dated.sort(key=lambda x: x[0])
    recent = [a for ad, a in dated if ad >= start7]
    latest_day = [a for ad, a in dated if ad == end_date]
    latest = latest_day[-1] if latest_day else (dated[-1][1] if dated else {})

    # VO2 trend: compare earliest and latest valid precise readings in the last 30 days.
    vrows = []
    for v in vo2_series:
        try:
            vd = date.fromisoformat(v.get("date", ""))
            vv = num(v.get("vo2max_precise"))
            if start30 <= vd <= end_date and vv is not None: vrows.append((vd, vv))
        except Exception: pass
    vrows.sort()
    vo2_start = vrows[0][1] if vrows else None
    vo2_latest = vrows[-1][1] if vrows else num(data.get("vo2max_latest", {}).get("vo2max_precise"))
    vo2_change = (vo2_latest-vo2_start) if vo2_latest is not None and vo2_start is not None else None

    # Classify hard sessions using Garmin's Training Effect label or recorded activity name.
    hard_words = ("VO2MAX", "LACTATE_THRESHOLD", "TEMPO", "THRESHOLD", "인터벌", "LT ", "빌덥")
    hard_sessions = []
    for ad, a in dated:
        if ad >= end_date-timedelta(days=3):
            label = str(a.get("te_label") or "").upper()
            name = str(a.get("name") or "").upper()
            if any(word in label or word in name for word in hard_words):
                hard_sessions.append({"date": ad.isoformat(), "name": a.get("name", ""),
                                      "label": a.get("te_label", ""), "load": num(a.get("training_load"))})

    last_distance = num(latest.get("distance_km"))
    last_hr = num(latest.get("avg_hr"))
    last_load = num(latest.get("training_load"))
    last_pace = num(latest.get("pace_min_km"))
    last_label = str(latest.get("te_label") or "")
    note = str(latest.get("description") or "")

    # Conservative decision tree. High recent volume + clustered hard sessions + user-reported fatigue
    # are considered together; never prescribe a hard workout on this sparse-data rules engine.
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

    if vo2_change is not None:
        vo2_comment = f"최근 30일 기록상 VO₂max {vo2_start:.1f} → {vo2_latest:.1f} ({vo2_change:+.1f}). Garmin 추정치는 일시적 컨디션·심박 측정·환경 영향을 받을 수 있어 단독으로 체력 저하를 확정하지 않습니다."
    else:
        vo2_comment = "VO₂max 추세 자료가 부족해 변화량을 계산하지 못했습니다."

    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "mode": "free_rules_based_garmin_schema_v2",
        "period_end": end_date.isoformat(),
        "windows": {"7_days": w7, "14_days": w14, "30_days": w30},
        "latest_activity": {
            "date": latest.get("date"), "name": latest.get("name"),
            "distance_km": round1(last_distance), "pace_min_km": round1(last_pace),
            "avg_hr": last_hr, "max_hr": num(latest.get("max_hr")),
            "training_load": round1(last_load), "training_effect": last_label,
            "description": note
        },
        "vo2max": {"start_30d": round1(vo2_start), "latest": round1(vo2_latest), "change_30d": round1(vo2_change)},
        "hard_sessions_last_4_days": hard_sessions,
        "next_workout": {"recommendation": recommendation, "intensity": intensity, "reason": rationale},
        "checks": [
            "아침에 다리 통증·피로·수면 상태를 확인하고 하나라도 뚜렷하게 나쁘면 휴식",
            "회복 조깅은 대화 가능한 강도. 목표 페이스를 맞추려고 심박을 억지로 끌어올리지 않기",
            "통증이 달리면서 악화되거나 비정상적인 심박·어지럼이 있으면 중단",
            "러닝 후 수분과 탄수화물·단백질 섭취, 충분한 수면"
        ],
        "notice": "무료 규칙 기반 분석이며 생성형 AI나 의료 진단이 아닙니다. Garmin 지표와 훈련 기록을 바탕으로 보수적인 운동 권고를 제공합니다."
    }

    def km(v): return f"{v:.2f} km"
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
        "## 최근 러닝",
        f"- {latest.get('date','자료 없음')} {latest.get('name','')}",
        f"- 거리 {km(last_distance) if last_distance is not None else '자료 없음'}, 평균 페이스 {last_pace:.2f} min/km" if last_pace is not None else f"- 거리 {km(last_distance) if last_distance is not None else '자료 없음'}, 페이스 자료 없음",
        f"- 평균 심박 {last_hr if last_hr is not None else '자료 없음'} bpm / 훈련 부하 {last_load if last_load is not None else '자료 없음'} / 효과 {last_label or '자료 없음'}",
        f"- 메모: {note or '없음'}",
        "",
        "## VO₂max 추세",
        f"- {vo2_comment}",
        "",
        "## 최근 4일 강도 세션 감지",
    ]
    if hard_sessions:
        md.extend([f"- {s['date']}: {s['name']} ({s['label'] or '강도 추정'}, 부하 {s['load'] if s['load'] is not None else '자료 없음'})" for s in hard_sessions])
    else:
        md.append("- 강도 세션으로 분류된 기록 없음")
    md += ["", "## 다음 훈련 권고", f"**{recommendation}** (강도: {intensity})", "", rationale, "", "## 체크리스트"]
    md.extend("- " + x for x in report["checks"])
    md += ["", "## 참고", report["notice"], ""]
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    (out/"coach_report.md").write_text("\n".join(md), encoding="utf-8")
    (out/"coach_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Report created: {out/'coach_report.md'}")
    print(f"JSON created: {out/'coach_report.json'}")

if __name__ == "__main__":
    main()
