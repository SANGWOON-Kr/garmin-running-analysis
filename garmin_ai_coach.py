#!/usr/bin/env python3
"""
Free, offline Garmin running coach report.
No OpenAI API, API key, paid service, or internet call is required.
Reads Garmin analysis JSON and writes Markdown + JSON coaching reports.
"""
import argparse
import json
from pathlib import Path
from datetime import datetime, timezone


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def find_values(obj, keys):
    """Recursively collect values whose key matches one of the requested names."""
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k.lower() in keys and isinstance(v, (int, float, str)):
                found.append(v)
            found.extend(find_values(v, keys))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(find_values(item, keys))
    return found


def first_numeric(values):
    for v in values:
        try:
            n = float(v)
            if n > 0:
                return n
        except (TypeError, ValueError):
            pass
    return None


def fmt_num(value, digits=1):
    return "자료 없음" if value is None else f"{value:.{digits}f}"


def main():
    parser = argparse.ArgumentParser(description="Free offline Garmin running coach")
    parser.add_argument("input", help="Path to garmin_analysis.json")
    parser.add_argument("--out", default="data/coach/latest", help="Output directory")
    args = parser.parse_args()

    data = load_json(args.input)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Look for common field names across analysis-engine schema versions.
    km_values = find_values(data, {"distance_km", "weekly_distance_km", "total_distance_km"})
    load_values = find_values(data, {"training_load", "load", "acute_load", "load_sum"})
    vo2_values = find_values(data, {"vo2max", "vo2_max", "vo2max_value"})
    hr_values = find_values(data, {"average_hr", "avg_hr", "mean_hr"})
    fatigue_values = find_values(data, {"fatigue", "fatigue_score", "recovery_status"})
    status_values = find_values(data, {"training_status", "status", "readiness", "training_effect_label"})

    distance = first_numeric(km_values)
    load = first_numeric(load_values)
    vo2 = first_numeric(vo2_values)
    avg_hr = first_numeric(hr_values)

    # Conservative default: avoid prescribing hard sessions from incomplete data.
    recommendation = "회복 조깅 또는 휴식"
    reason = "분석 JSON에서 충분한 피로·회복 지표를 확인하지 못해 안전한 기본 권고를 적용했습니다."
    intensity = "낮음"
    checklist = [
        "기상 후 피로감과 다리 통증 확인",
        "통증이 있거나 평소보다 심하게 지쳤다면 러닝 대신 휴식",
        "회복 조깅 시 대화 가능한 강도 유지",
        "수면·수분·식사 회복에 집중",
    ]

    status_text = " ".join(str(x).lower() for x in status_values)
    fatigue_text = " ".join(str(x).lower() for x in fatigue_values)

    if any(word in status_text + fatigue_text for word in ("strained", "overreaching", "high fatigue", "poor", "low recovery")):
        recommendation = "휴식 또는 20–40분 아주 가벼운 조깅"
        reason = "상태 데이터에 부담 또는 회복 저하 신호가 있어 강도 훈련을 피하는 편이 좋습니다."
    elif load is not None and load >= 700:
        recommendation = "휴식 또는 30–45분 회복 조깅"
        reason = f"최근/현재 훈련 부하 값({load:.0f})이 높은 편으로 감지되어 강도 훈련보다 회복을 우선합니다."
    elif distance is not None and distance >= 15:
        recommendation = "휴식 또는 30–45분 회복 조깅"
        reason = f"감지된 거리 값({distance:.1f} km)이 긴 편입니다. 다음 날 강도 훈련은 피하세요."
    else:
        recommendation = "30–50분 편안한 이지런"
        reason = "데이터상 강한 부담 신호를 확실히 판별할 수 없으므로 기본은 편안한 유산소 러닝입니다."
        intensity = "낮음~중간"
        checklist = [
            "대화 가능한 강도로 유지하고 페이스보다 심박·체감 강도를 우선",
            "다리 피로가 누적되면 30분 이내로 줄이거나 휴식",
            "오늘은 인터벌·템포·언덕 반복을 하지 않기",
            "운동 후 수분과 탄수화물·단백질 보충",
        ]

    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "mode": "free_offline_rules_based",
        "metrics_detected": {
            "distance_km_candidate": distance,
            "training_load_candidate": load,
            "vo2max_candidate": vo2,
            "average_hr_candidate": avg_hr,
        },
        "recommendation": recommendation,
        "intensity": intensity,
        "reason": reason,
        "checklist": checklist,
        "notice": "무료 규칙 기반 자동 코칭입니다. 생성형 AI의 자연어 추론이 아니며, 입력 JSON 필드 구조에 따라 일부 지표가 자료 없음으로 표시될 수 있습니다."
    }

    md = [
        "# Garmin 무료 러닝 코칭 리포트",
        "",
        f"- 생성 시각: {report['generated_at']}",
        "- 방식: 무료 Python 규칙 기반 분석 (외부 AI/API 호출 없음)",
        "",
        "## 데이터에서 감지한 지표",
        f"- 거리 후보: {fmt_num(distance)} km",
        f"- 훈련 부하 후보: {fmt_num(load)}",
        f"- VO₂max 후보: {fmt_num(vo2)}",
        f"- 평균 심박 후보: {fmt_num(avg_hr)} bpm",
        "",
        "## 다음 훈련 권고",
        f"**{recommendation}** (강도: {intensity})",
        "",
        reason,
        "",
        "## 실행 전 체크",
    ]
    md.extend(f"- {item}" for item in checklist)
    md += [
        "",
        "## 참고",
        report["notice"],
        "통증, 비정상적인 심박 상승, 어지럼증 또는 심한 피로가 있으면 훈련을 중단하고 필요 시 의료 전문가와 상담하세요.",
        "",
    ]

    (out_dir / "coach_report.md").write_text("\n".join(md), encoding="utf-8")
    (out_dir / "coach_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Free coach report written to: {out_dir / 'coach_report.md'}")
    print(f"Free coach JSON written to: {out_dir / 'coach_report.json'}")


if __name__ == "__main__":
    main()
