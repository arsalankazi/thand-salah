import json
import os
from datetime import datetime, date
import boto3

s3 = boto3.client("s3")
dynamodb = boto3.resource("dynamodb")

BUCKET = os.environ.get("BUCKET_NAME", "thand-salah-data-arsalan-2026")
BULLETIN_KEY = os.environ.get("BULLETIN_KEY", "parsed-json/marathi dec 15.json")
FORECAST_KEY = "forecast/latest.json"
TEMPLATES_KEY = "config/marathi_templates.json"

# Configurable placeholder thresholds (code only — never from LLM)
THRESHOLDS = {
    "aphid_risk": 15.0,
    "cold_night_livestock": 10.0,
    "severe_cold": 7.0,
}


def _get_json(key):
    obj = s3.get_object(Bucket=BUCKET, Key=key)
    return json.loads(obj["Body"].read().decode("utf-8"))


def _put_json(key, data):
    s3.put_object(
        Bucket=BUCKET,
        Key=key,
        Body=json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"),
        ContentType="application/json",
    )


def _freshness(bulletin_date_str, ref_date_str):
    b = datetime.strptime(bulletin_date_str, "%Y-%m-%d").date()
    r = datetime.strptime(ref_date_str, "%Y-%m-%d").date()
    age = (r - b).days
    if age <= 2:
        color, conf = "green", "high"
    elif age <= 7:
        color, conf = "yellow", "medium"
    else:
        color, conf = "red", "low"
    return {"age_days": age, "banner": color, "confidence": conf}


def lambda_handler(event, context):
    event = event or {}
    fault = event.get("fault")  # e.g. "cold_night" for demo replay/simulated

    bulletin = _get_json(BULLETIN_KEY)
    forecast = _get_json(FORECAST_KEY)

    # Load templates from S3 (fallback: empty)
    try:
        templates_cfg = _get_json(TEMPLATES_KEY)
    except Exception:
        templates_cfg = {"templates": []}

    district_mr = bulletin.get("district") or "धुळे"
    bulletin_date = bulletin.get("bulletin_date")

    # Advisory's own forecast min temps (for "advisory says X")
    adv_dates = bulletin.get("forecast", {}).get("dates", [])
    adv_mins = bulletin.get("forecast", {}).get("values", {}).get("min_temp_c", [])
    advisory_min = min(adv_mins) if adv_mins else None
    advisory_max = max(adv_mins) if adv_mins else None

    # Live forecast daily list
    daily = forecast.get("daily", [])
    if not daily:
        return {"status": "no_forecast", "proposals": []}

    # Evaluate each day for each template condition
    proposals = []
    for tpl in templates_cfg.get("templates", []):
        alert_type = tpl["alert_type"]
        threshold = THRESHOLDS.get(alert_type)
        if threshold is None:
            continue

        for day in daily:
            d = day["date"]
            live_min = day["min_temp_c"]
            simulated = False
            if fault == "cold_night":
                # Demo fault switch: simulate a cold night (8 C) and clearly label it
                live_min = min(live_min, 8.0)
                simulated = True

            if live_min < threshold:
                ref_date = d
                fresh = _freshness(bulletin_date, ref_date) if bulletin_date else {"age_days": None, "banner": "red", "confidence": "low"}
                proposal_id = f"dhule#{alert_type}#{d}"
                proposals.append({
                    "proposal_id": proposal_id,
                    "district": "Dhule",
                    "district_mr": district_mr,
                    "alert_type": alert_type,
                    "template_id": tpl.get("id"),
                    "date": d,
                    "threshold_c": threshold,
                    "advisory_says": {
                        "bulletin_date": bulletin_date,
                        "min_temp_c_range": [advisory_min, advisory_max] if advisory_min is not None else None,
                        "source": "MPKV Rahuri Agromet Bulletin No. 83 (Dhule)",
                        "text": "Rabi Jowar: temperature below 15°C increases aphid risk (official bulletin; consult bulletin/agri office, no chemical dose in alert)." if alert_type == "aphid_risk" else "Official advisory winter care guidance; consult official bulletin.",
                    },
                    "forecast_now_says": {
                        "source": "Open-Meteo (Shirpur approx 21.35N, 74.88E)",
                        "date": d,
                        "min_temp_c": live_min,
                        "agrees_with_advisory": (advisory_min is not None and live_min < threshold),
                    },
                    "freshness": fresh,
                    "simulated": simulated,
                    "label": "SIMULATED / FAULT SWITCH (demo only)" if simulated else "REAL DATA",
                    "message_mr": tpl["text_mr"],
                    "sample_recipients": 3,  # simulated sample farmer groups
                    "note": "Human approval required before sending. No chemical doses included.",
                    "created_at": datetime.utcnow().isoformat() + "Z",
                    "status": "PROPOSED",
                })
                break  # one proposal per template/alert_type for nearest day

    if not proposals:
        return {"status": "quiet_no_threshold_crossed", "proposals": []}

    latest = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "fault_switch": fault,
        "proposals": proposals,
    }
    _put_json("proposals/latest.json", latest)

    # Audit ledger (JSON line file per run)
    ts = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    _put_json(f"audit/proposals/proposal-{ts}.json", latest)

    # Optional: store latest advisory version in DynamoDB
    try:
        advisories = dynamodb.Table("thand-salah-advisories")
        advisories.put_item(Item={
            "district": "Dhule",
            "bulletin_date": bulletin_date,
            "language": bulletin.get("language"),
            "needs_review": bulletin.get("needs_review", []),
            "updated_at": datetime.utcnow().isoformat() + "Z",
        })
    except Exception:
        pass

    return {"status": "proposals_created", "count": len(proposals), "proposals": proposals}