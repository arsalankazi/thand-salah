import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone
import boto3

s3 = boto3.client("s3")
BUCKET = os.environ.get("BUCKET_NAME", "thand-salah-data-arsalan-2026")
LAT, LON = 21.35, 74.88  # Shirpur approx (verified via API response earlier)


def lambda_handler(event, context):
    params = {
        "latitude": LAT,
        "longitude": LON,
        "hourly": "temperature_2m",
        "daily": "temperature_2m_min,temperature_2m_max",
        "timezone": "Asia/Kolkata",
        "forecast_days": 3,
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "thand-salah/1.0"})
    with urllib.request.urlopen(req, timeout=25) as r:
        data = json.loads(r.read().decode("utf-8"))

    daily = []
    for i, d in enumerate(data["daily"]["time"]):
        daily.append({
            "date": d,
            "min_temp_c": data["daily"]["temperature_2m_min"][i],
            "max_temp_c": data["daily"]["temperature_2m_max"][i],
        })

    out = {
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "location": {"name": "Shirpur (approx)", "lat": LAT, "lon": LON},
        "timezone": data.get("timezone"),
        "source": "Open-Meteo",
        "daily": daily,
        "hourly": {
            "time": data["hourly"]["time"],
            "temperature_2m": data["hourly"]["temperature_2m"],
        },
        "units": {"temperature": "°C"},
        "note": "Forecast numbers from Open-Meteo; thresholds are in our rule-engine code, not here.",
    }

    key = "forecast/latest.json"
    s3.put_object(
        Bucket=BUCKET,
        Key=key,
        Body=json.dumps(out, ensure_ascii=False, indent=2).encode("utf-8"),
        ContentType="application/json",
    )
    return {"saved": f"s3://{BUCKET}/{key}", "daily": daily}