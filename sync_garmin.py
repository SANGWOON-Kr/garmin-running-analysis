import json
import os
from datetime import date, timedelta
from pathlib import Path

from garmin_personal_api import (
    GarminPersonalApiClient,
    PersonalApiAuthenticator,
    resolve_api_key,
)


def main():
    if not os.getenv("GARMIN_PERSONAL_API_KEY"):
        raise RuntimeError("Garmin API key is not configured.")

    end_date = date.today()
    start_date = end_date - timedelta(days=30)

    with PersonalApiAuthenticator() as authenticator:
        token = authenticator.obtain_token(resolve_api_key())

    with GarminPersonalApiClient(token.access_token) as client:
        # Existing: running activities from the last 30 days
        activities = client.search_activities(
            start=0,
            limit=100,
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
            activity_type="running",
        )

        # Existing: daily VO2max
        vo2max = client.get_daily_vo2_max(
            start_date.isoformat(),
            end_date.isoformat(),
        )

        # Added: sleep summaries (includes sleep duration/score and sleep stages
        # when Garmin has them for the date)
        sleep = client.get_daily_sleep_summaries(
            start_date.isoformat(),
            end_date.isoformat(),
        )

        # Added: daily HRV summaries
        hrv = client.get_daily_hrv_summaries(
            start_date.isoformat(),
            end_date.isoformat(),
        )

        # Added: daily Body Battery reports
        body_battery = client.get_daily_body_battery(
            start_date.isoformat(),
            end_date.isoformat(),
        )

    result = {
        "collected_at": date.today().isoformat(),
        "period": {
            "start": start_date.isoformat(),
            "end": end_date.isoformat(),
        },
        "activities": activities,
        "vo2max": vo2max,
        "sleep": sleep,
        "hrv": hrv,
        "body_battery": body_battery,
    }

    output = Path("data")
    output.mkdir(exist_ok=True)

    with (output / "garmin_latest.json").open(
        "w", encoding="utf-8"
    ) as file:
        json.dump(result, file, ensure_ascii=False, indent=2)

    print("Garmin data collection completed.")
    print(f"Period: {start_date} ~ {end_date}")
    print("Added wellness data: sleep, HRV, Body Battery")
    print("Data saved to data/garmin_latest.json")


if __name__ == "__main__":
    main()
