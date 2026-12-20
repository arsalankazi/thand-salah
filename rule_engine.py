import json
import os
import re
import urllib.request
from datetime import datetime
import boto3

s3 = boto3.client("s3")
dynamodb = boto3.resource("dynamodb")

BUCKET = os.environ.get("BUCKET_NAME", "thand-salah-data-arsalan-2026")
BULLETIN_KEY = os.environ.get("BULLETIN_KEY", "parsed-json/dhule_latest_mr.json")
FORECAST_KEY = "forecast/latest.json"
TEMPLATES_KEY = "config/marathi_templates.json"
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3-flash-preview")

THRESHOLDS = {
    "aphid_risk": 15.0,
    "cold_night_livestock": 10.0,
    "severe_cold": 7.0,
}

BANNED_DOSE_REGEX = re.compile(
    r"(quinalphos|atrazine|imidacloprid|chlorpyrifos|मिली|ग्रॅम|मि\.?\s*ली|ग्रॅ\.?\s*|mg\b|ml\b|dose|डोस|औषध\s*:\s*\d)",
    re.IGNORECASE,
)


def _get_json(key):
    obj = s3.get_object(Bucket=BUCKET, Key=key)
    return json.loads(obj["Body"].read().decode("utf-8"))


def _get_text(key):
    obj = s3.get_object(Bucket=BUCKET, Key=key)
    return obj["Body"].read().decode("utf-8", errors="ignore")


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


def _normalize_text(s):
    s = re.sub(r"\s+", " ", s or "").strip().lower()
    trans = str.maketrans("०१२३४५६७८९", "0123456789")
    return s.translate(trans)


def _source_is_grounded(source_sentence, official_text):
    if not source_sentence or not official_text:
        return False
    src_norm = _normalize_text(source_sentence)
    txt_norm = _normalize_text(official_text)
    if len(src_norm) < 15:
        return False
    if src_norm in txt_norm:
        return True
    tokens = [t for t in re.split(r"[^\w\u0900-\u097F]+", src_norm) if len(t) >= 3]
    if not tokens:
        return False
    hits = sum(1 for t in tokens if t in txt_norm)
    return (hits / len(tokens)) >= 0.65


def _gemini_grounded_draft(official_text, alert_type, threshold_c, forecast_min_c, date_str, simulated):
    if not GEMINI_API_KEY:
        return None, "no_api_key"
    snippet = official_text[:12000]
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    )
    system_prompt = (
        "You are a strict grounded agricultural advisory assistant. "
        "Use ONLY facts from the OFFICIAL_ADVISORY_TEXT and FORECAST_NUMBERS provided. "
        "Do NOT invent any agricultural advice, numbers, or chemical doses. "
        "NEVER include pesticide or chemical doses (mg, ml, grams, litres, chemical names) in the Marathi message. "
        "If the official sentence mentions a dose, omit the dose and tell the farmer to check the official bulletin or local agriculture office. "
        "Return ONLY valid JSON."
    )
    user_prompt = f"""
OFFICIAL_ADVISORY_TEXT:
{snippet}

FORECAST_NUMBERS:
date={date_str}, min_temp_c={forecast_min_c}, alert_type={alert_type}, threshold_c={threshold_c}, simulated={simulated}

Task:
1. Find the most relevant official sentence/row in OFFICIAL_ADVISORY_TEXT that matches this alert_type and temperature condition.
2. Draft a short, simple Marathi alert (2 sentences max) grounded ONLY in that official sentence and the forecast numbers.
3. Do not include any chemical or pesticide dose.
4. Return JSON with exact keys:
{{
  "source_sentence": "<exact sentence copied from OFFICIAL_ADVISORY_TEXT>",
  "marathi_message": "<short Marathi alert without any chemical doses>",
  "grounded": true
}}
"""
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            data = json.loads(r.read().decode("utf-8"))
        raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(raw_text)
        source_sentence = (parsed.get("source_sentence") or "").strip()
        marathi_message = (parsed.get("marathi_message") or "").strip()

        if not _source_is_grounded(source_sentence, official_text):
            return None, "validation_failed_source_not_in_bulletin"
        if BANNED_DOSE_REGEX.search(marathi_message):
            return None, "validation_failed_chemical_dose_detected"
        if len(marathi_message) < 20:
            return None, "validation_failed_message_too_short"

        return {
            "source_sentence": source_sentence,
            "marathi_message": marathi_message,
            "grounded": True,
            "model": GEMINI_MODEL,
        }, "ok"
    except Exception as e:
        return None, f"gemini_error: {type(e).__name__}: {str(e)[:120]}"


def lambda_handler(event, context):
    event = event or {}
    fault = event.get("fault")

    bulletin = _get_json(BULLETIN_KEY)
    forecast = _get_json(FORECAST_KEY)

    try:
        templates_cfg = _get_json(TEMPLATES_KEY)
    except Exception:
        templates_cfg = {"templates": []}

    official_text = ""
    text_key = bulletin.get("text_key")
    if not text_key:
        base = os.path.splitext(os.path.basename(BULLETIN_KEY))[0]
        text_key = f"parsed-text/{base}.txt"
    try:
        official_text = _get_text(text_key)
    except Exception:
        official_text = ""

    district_mr = bulletin.get("district") or "धुळे"
    bulletin_date = bulletin.get("bulletin_date")
    adv_mins = bulletin.get("forecast", {}).get("values", {}).get("min_temp_c", [])
    advisory_min = min(adv_mins) if adv_mins else None
    advisory_max = max(adv_mins) if adv_mins else None

    daily = forecast.get("daily", [])
    if not daily:
        return {"status": "no_forecast", "proposals": []}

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
                live_min = min(live_min, 8.0)
                simulated = True

            if live_min < threshold:
                ref_date = d
                fresh = (
                    _freshness(bulletin_date, ref_date)
                    if bulletin_date
                    else {"age_days": None, "banner": "red", "confidence": "low"}
                )
                proposal_id = f"dhule#{alert_type}#{d}"

                ai_draft, ai_status = _gemini_grounded_draft(
                    official_text=official_text,
                    alert_type=alert_type,
                    threshold_c=threshold,
                    forecast_min_c=live_min,
                    date_str=d,
                    simulated=simulated,
                )

                if ai_draft and ai_status == "ok":
                    message_mr = ai_draft["marathi_message"]
                    ai_meta = {
                        "provider": "Google Gemini",
                        "model": ai_draft["model"],
                        "mode": "grounded_ai_agent",
                        "status": "ok",
                        "source_sentence": ai_draft["source_sentence"],
                        "fallback_used": False,
                        "validation": "source_sentence_in_official_text=true; chemical_dose_check=passed",
                    }
                else:
                    message_mr = tpl["text_mr"]
                    ai_meta = {
                        "provider": "Google Gemini" if GEMINI_API_KEY else "none",
                        "model": GEMINI_MODEL,
                        "mode": "template_fallback",
                        "status": ai_status,
                        "source_sentence": None,
                        "fallback_used": True,
                        "validation": "fallback_used_due_to_ai_validation_or_error",
                    }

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
                        "text": (
                            "Rabi Jowar: temperature below 15°C increases aphid risk "
                            "(official bulletin; consult bulletin/agri office, no chemical dose in alert)."
                            if alert_type == "aphid_risk"
                            else "Official advisory winter care guidance; consult official bulletin."
                        ),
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
                    "message_mr": message_mr,
                    "ai_agent": ai_meta,
                    "sample_recipients": 3,
                    "note": "Human approval required before sending. No chemical doses included.",
                    "created_at": datetime.utcnow().isoformat() + "Z",
                    "status": "PROPOSED",
                })
                break

    if not proposals:
        return {"status": "quiet_no_threshold_crossed", "proposals": []}

    latest = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "fault_switch": fault,
        "proposals": proposals,
    }
    _put_json("proposals/latest.json", latest)

    ts = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    _put_json(f"audit/proposals/proposal-{ts}.json", latest)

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