import json
import os
import base64
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import boto3

s3 = boto3.client("s3")
dynamodb = boto3.resource("dynamodb")
sns = boto3.client("sns")

BUCKET = os.environ.get("BUCKET_NAME", "thand-salah-data-arsalan-2026")
TOPIC_ARN = os.environ.get("TOPIC_ARN", "")
APPROVALS_TABLE = os.environ.get("APPROVALS_TABLE", "thand-salah-approvals")
SENDS_TABLE = os.environ.get("SENDS_TABLE", "thand-salah-sends")
BULLETIN_KEY = os.environ.get("BULLETIN_KEY", "parsed-json/dhule_latest_mr.json")
FORECAST_KEY = "forecast/latest.json"
PROPOSALS_KEY = "proposals/latest.json"

approvals_tbl = dynamodb.Table(APPROVALS_TABLE)
sends_tbl = dynamodb.Table(SENDS_TABLE)

THRESHOLDS = {"aphid_risk": 15.0, "cold_night_livestock": 10.0, "severe_cold": 7.0}


def _decimal_to_num(obj):
    if isinstance(obj, Decimal):
        return int(obj) if obj % 1 == 0 else float(obj)
    if isinstance(obj, dict):
        return {k: _decimal_to_num(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_decimal_to_num(v) for v in obj]
    return obj


def _get_json(key):
    obj = s3.get_object(Bucket=BUCKET, Key=key)
    return json.loads(obj["Body"].read().decode("utf-8"))


def _put_audit(event_type, details):
    ts = datetime.now(timezone.utc)
    key = f"audit/ledger/event-{ts.strftime('%Y%m%dT%H%M%S%fZ')}-{event_type.lower()}.json"
    record = {"event_time": ts.isoformat(), "event_type": event_type, "details": details}
    s3.put_object(
        Bucket=BUCKET,
        Key=key,
        Body=json.dumps(record, ensure_ascii=False, default=str).encode("utf-8"),
        ContentType="application/json",
    )


def _get_approval(approval_id):
    resp = approvals_tbl.get_item(Key={"approval_id": approval_id})
    return resp.get("Item")


def _approval_status(ap):
    if not ap:
        return "NOT_APPROVED"
    if ap.get("revoked"):
        return "REVOKED"
    exp = ap.get("expires_at")
    if exp and datetime.fromisoformat(str(exp).replace("Z", "+00:00")) < datetime.now(timezone.utc):
        return "EXPIRED"
    if int(ap.get("sends_used", 0)) >= int(ap.get("max_sends", 5)):
        return "MAX_SENDS_REACHED"
    return "ACTIVE"


def _forecast_confirms(proposal):
    if proposal.get("simulated"):
        return True, "SIMULATED_DEMO_ALLOWED"
    try:
        fc = _get_json(FORECAST_KEY)
        day = next((d for d in fc.get("daily", []) if d["date"] == proposal["date"]), None)
        if not day:
            return False, "NO_FORECAST_FOR_DATE"
        threshold = THRESHOLDS.get(proposal["alert_type"], proposal["threshold_c"])
        if float(day["min_temp_c"]) < float(threshold):
            return True, f"CONFIRMED ({day['min_temp_c']} < {threshold})"
        return False, f"NOT_CONFIRMED ({day['min_temp_c']} >= {threshold})"
    except Exception as e:
        return False, f"FORECAST_ERROR: {e}"


def api_proposals():
    try:
        data = _get_json(PROPOSALS_KEY)
    except Exception:
        data = {"proposals": []}
    for p in data.get("proposals", []):
        ap = _get_approval(p["proposal_id"])
        p["approval_status"] = _approval_status(ap)
        p["approval"] = _decimal_to_num(ap) if ap else None
    return {
        "generated_at": data.get("generated_at"),
        "fault_switch": data.get("fault_switch"),
        "proposals": data.get("proposals", []),
    }


def api_approve(body):
    proposal_id = body["proposal_id"]
    data = _get_json(PROPOSALS_KEY)
    proposal = next((p for p in data.get("proposals", []) if p["proposal_id"] == proposal_id), None)
    if not proposal:
        return {"error": "proposal not found"}, 404
    now = datetime.now(timezone.utc)
    item = {
        "approval_id": proposal_id,
        "proposal_id": proposal_id,
        "district": proposal["district"],
        "alert_type": proposal["alert_type"],
        "template_id": proposal.get("template_id"),
        "date": proposal["date"],
        "threshold_c": Decimal(str(proposal["threshold_c"])),
        "approved_by": "coordinator_sample_1",
        "approved_at": now.isoformat(),
        "expires_at": (now + timedelta(days=7)).isoformat(),
        "max_sends": 5,
        "sends_used": 0,
        "revoked": False,
        "scope": f"alert_type={proposal['alert_type']}; district={proposal['district']}; template={proposal.get('template_id')}; max_sends=5; expires_7d",
    }
    approvals_tbl.put_item(Item=item)
    _put_audit("APPROVE", {"approval_id": proposal_id, "scope": item["scope"]})
    return {"status": "approved", "approval": _decimal_to_num(item)}, 200


def api_send(body):
    proposal_id = body["proposal_id"]
    group = body.get("group", "sample_group_1")
    data = _get_json(PROPOSALS_KEY)
    proposal = next((p for p in data.get("proposals", []) if p["proposal_id"] == proposal_id), None)
    if not proposal:
        return {"error": "proposal not found"}, 404

    ap = _get_approval(proposal_id)
    st = _approval_status(ap)
    if st != "ACTIVE":
        _put_audit("SEND_BLOCKED", {"approval_id": proposal_id, "reason": st, "group": group})
        return {"status": "blocked", "reason": st}, 200

    if ap["alert_type"] != proposal["alert_type"] or ap["district"] != proposal["district"]:
        _put_audit("SEND_BLOCKED", {"approval_id": proposal_id, "reason": "SCOPE_MISMATCH", "group": group})
        return {"status": "blocked", "reason": "SCOPE_MISMATCH"}, 200

    ok, why = _forecast_confirms(proposal)
    if not ok:
        _put_audit("SEND_BLOCKED", {"approval_id": proposal_id, "reason": why, "group": group})
        return {"status": "blocked", "reason": why}, 200

    idem_key = f"{proposal['district']}#{proposal['alert_type']}#{proposal['date']}#{group}"
    existing = sends_tbl.get_item(Key={"idempotency_key": idem_key}).get("Item")
    if existing:
        _put_audit("SEND_BLOCKED_IDEMPOTENT", {"approval_id": proposal_id, "idempotency_key": idem_key, "group": group})
        return {"status": "already_sent", "idempotency_key": idem_key, "previous_message_id": existing.get("message_id")}, 200

    message = (
        f"[Thand Salah SAMPLE ALERT | real bulletin + real forecast | simulated recipient]\n"
        f"District: {proposal['district']} ({proposal.get('district_mr', '')})\n"
        f"Date: {proposal['date']} | Type: {proposal['alert_type']}\n\n"
        f"{proposal['message_mr']}\n\n"
        f"Advisory: {proposal['advisory_says']['source']} (dated {proposal['advisory_says']['bulletin_date']})\n"
        f"Forecast for night of {proposal['date']}: {proposal['forecast_now_says']['min_temp_c']}°C minimum\n"
        f"Freshness: {proposal['freshness']['age_days']} days old ({proposal['freshness']['banner']} / {proposal['freshness']['confidence']} confidence)\n"
        f"Note: Demo only, not an official advisory. Coordinator has reviewed this message."
    )
    msg_id = None
    if TOPIC_ARN:
        r = sns.publish(
            TopicArn=TOPIC_ARN,
            Subject=f"Thand Salah [{proposal['alert_type']}] — {proposal['district']} {proposal['date']}",
            Message=message,
        )
        msg_id = r.get("MessageId")
    now = datetime.now(timezone.utc).isoformat()
    sends_tbl.put_item(Item={
        "idempotency_key": idem_key,
        "proposal_id": proposal_id,
        "approval_id": proposal_id,
        "district": proposal["district"],
        "alert_type": proposal["alert_type"],
        "date": proposal["date"],
        "group": group,
        "sent_at": now,
        "channel": "SNS_EMAIL",
        "simulated": bool(proposal.get("simulated")),
        "message_id": msg_id or "",
        "trigger_check": why,
    })
    try:
        approvals_tbl.update_item(
            Key={"approval_id": proposal_id},
            UpdateExpression="SET sends_used = sends_used + :one",
            ConditionExpression="sends_used < max_sends AND revoked = :f",
            ExpressionAttributeValues={":one": 1, ":f": False},
        )
    except Exception as e:
        _put_audit("SEND_BLOCKED", {"approval_id": proposal_id, "reason": f"UPDATE_CONDITION_FAILED: {e}", "group": group})
        return {"status": "blocked", "reason": "MAX_SENDS_OR_REVOKED"}, 200

    _put_audit("SEND", {"approval_id": proposal_id, "idempotency_key": idem_key, "group": group, "message_id": msg_id, "simulated": bool(proposal.get("simulated"))})
    return {"status": "sent", "idempotency_key": idem_key, "message_id": msg_id}, 200


def api_revoke(body):
    proposal_id = body["proposal_id"]
    approvals_tbl.update_item(
        Key={"approval_id": proposal_id},
        UpdateExpression="SET revoked = :t, revoked_at = :now",
        ExpressionAttributeValues={":t": True, ":now": datetime.now(timezone.utc).isoformat()},
    )
    _put_audit("REVOKE", {"approval_id": proposal_id})
    return {"status": "revoked", "approval_id": proposal_id}, 200


HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Thand Salah — Coordinator Approval</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;800&family=Noto+Sans+Devanagari:wght@500;700;800&display=swap" rel="stylesheet">
<style>
:root{
  --card:rgba(15, 32, 56, .78);
  --green:#22c55e; --amber:#f59e0b; --red:#ef4444; --blue:#38bdf8;
}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{
  font-family:'Inter',system-ui,Arial,sans-serif;
  color:#e2e8f0; min-height:100vh; overflow-x:hidden;
  background:
    radial-gradient(1200px 600px at 15% -10%, rgba(56,189,248,.22), transparent 60%),
    radial-gradient(900px 500px at 90% 10%, rgba(129,140,248,.16), transparent 55%),
    linear-gradient(180deg, #071426 0%, #0b1c34 45%, #061120 100%);
}
body.lang-mr{font-family:'Noto Sans Devanagari','Inter',system-ui,Arial,sans-serif}
#snow{position:fixed;inset:0;width:100%;height:100%;pointer-events:none;z-index:1}
.wrap{position:relative;z-index:2;max-width:1100px;margin:0 auto;padding:22px 18px 40px}
.hero{
  position:relative; padding:22px 24px; border-radius:22px; overflow:hidden;
  background:linear-gradient(135deg, rgba(18,42,74,.9), rgba(8,22,42,.86));
  border:1px solid rgba(186,230,253,.22);
  box-shadow:0 20px 60px rgba(0,0,0,.45), inset 0 1px 0 rgba(255,255,255,.12);
}
.hero-top{display:flex; flex-wrap:wrap; align-items:center; gap:10px; margin-bottom:8px}
.hero h1{margin:0 0 6px; font-size:clamp(1.5rem, 3vw, 2.2rem); font-weight:800; color:#f8fafc}
.hero .sub{margin:0; color:#cbd5e1; font-size:.93rem; line-height:1.5}
.winter-pill, .demo-pill{
  display:inline-flex; align-items:center; gap:8px; font-size:.78rem; font-weight:700;
  padding:6px 12px; border-radius:999px;
  background:rgba(56,189,248,.14); border:1px solid rgba(125,211,252,.35); color:#e0f2fe;
  letter-spacing:.4px; text-transform:uppercase;
}
.demo-pill{background:rgba(146,64,14,.35); border-color:rgba(251,191,36,.5); color:#fef3c7}
.lang-toggle{
  display:inline-flex; align-items:center; gap:8px; cursor:pointer; user-select:none;
  padding:8px 14px; border-radius:999px; border:1px solid rgba(125,211,252,.45);
  background:rgba(8,47,73,.75); color:#e0f2fe; font-weight:800; font-size:.85rem;
  margin-left:auto;
}
.card{
  position:relative; margin-top:18px; padding:22px 22px 18px; border-radius:20px;
  background:var(--card); backdrop-filter:blur(10px);
  border:1px solid rgba(186,230,253,.18);
  box-shadow:0 14px 40px rgba(0,0,0,.38);
}
.card.real-card{border-left:6px solid var(--green)}
.card.sim-card{border-left:6px solid var(--amber)}
.card-head{display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin-bottom:14px}
.card-head h2{margin:0; font-size:clamp(1.15rem, 2vw, 1.45rem); color:#f8fafc}
.badge{padding:5px 10px; border-radius:999px; font-size:.76rem; font-weight:800}
.real{background:rgba(22,101,52,.85); color:#dcfce7; border:1px solid rgba(74,222,128,.35)}
.sim{background:rgba(146,64,14,.88); color:#fef3c7; border:1px solid rgba(251,191,36,.4)}
.green{background:rgba(22,101,52,.85); color:#dcfce7}
.yellow{background:rgba(133,77,14,.9); color:#fef3c7}
.red{background:rgba(153,27,27,.9); color:#fee2e2}
.gray{background:rgba(51,65,85,.9); color:#e2e8f0}
.ai-badge{background:rgba(56,189,248,.16); color:#e0f2fe; border:1px solid rgba(125,211,252,.4)}
.grid{display:grid; grid-template-columns:1.35fr .95fr; gap:16px; margin-top:14px}
@media(max-width:880px){.grid{grid-template-columns:1fr}}
.panel{
  background:rgba(8,20,38,.66); border:1px solid rgba(148,163,184,.16);
  border-radius:14px; padding:14px 16px;
}
.panel h3{margin:0 0 8px; font-size:.82rem; text-transform:uppercase; letter-spacing:.7px; color:#7dd3fc}
.panel p{margin:0; font-size:.95rem; line-height:1.6; color:#e2e8f0}
.marathi-box{
  position:relative; margin-top:14px; padding:22px 24px; border-radius:18px;
  background:linear-gradient(145deg, rgba(14,116,144,.28), rgba(7,30,54,.92));
  border:1.5px solid rgba(125,211,252,.55);
}
.marathi-label{
  display:inline-flex; align-items:center; gap:8px; font-size:.78rem; font-weight:800;
  color:#7dd3fc; text-transform:uppercase; letter-spacing:.8px; margin-bottom:10px;
}
.marathi-text{
  font-family:'Noto Sans Devanagari','Mukta',system-ui,sans-serif;
  font-size:clamp(1.28rem, 2.5vw, 1.7rem) !important;
  line-height:1.75 !important; font-weight:700; color:#f8fafc !important;
  margin:0; white-space:pre-wrap;
}
.dry-run{
  margin-top:14px; padding:12px 14px; border-radius:12px;
  background:rgba(56,189,248,.1); border:1px dashed rgba(125,211,252,.38);
  font-size:.93rem; line-height:1.55; color:#e0f2fe;
}
.actions{display:flex; flex-wrap:wrap; gap:10px; margin-top:18px}
button.action{padding:12px 18px; border:0; border-radius:12px; cursor:pointer; font-weight:800; font-size:.92rem}
.approve{background:linear-gradient(180deg,#4ade80,#16a34a); color:#052e16}
.send{background:linear-gradient(180deg,#7dd3fc,#0ea5e9); color:#082f49}
.revoke{background:linear-gradient(180deg,#f87171,#dc2626); color:#fff}
button.action[disabled]{opacity:.45; cursor:not-allowed; filter:grayscale(.2)}
.footer{margin-top:24px; font-size:.8rem; color:#94a3b8; text-align:center}
.snowcap{position:absolute; left:12px; right:12px; top:-8px; height:26px; width:calc(100% - 24px); pointer-events:none; z-index:3}
.toast{
  position:fixed; left:50%; top:50%; transform:translate(-50%,-50%) scale(.96);
  z-index:9999; min-width:320px; max-width:min(620px, 92vw);
  padding:26px 28px; border-radius:20px;
  background:rgba(6,18,36,.97); color:#f8fafc;
  border:2.5px solid #38bdf8; box-shadow:0 28px 90px rgba(0,0,0,.72);
  opacity:0; pointer-events:none; transition:opacity .18s ease, transform .18s ease;
  text-align:center;
}
.toast.show{opacity:1; transform:translate(-50%,-50%) scale(1); pointer-events:auto}
.toast.ok{border-color:#22c55e}
.toast.warn{border-color:#f59e0b}
.toast.err{border-color:#ef4444}
.toast h3{margin:0 0 10px; font-size:1.5rem; font-weight:800}
.toast p{margin:0; font-size:1.08rem; color:#e2e8f0}
.toast-close{position:absolute; top:12px; right:14px; background:transparent; border:0; color:#94a3b8; font-size:1.2rem; cursor:pointer}
@media (prefers-reduced-motion: reduce){ #snow{display:none} }

/* NEW: approval limits strip */
.limits-strip{
  display:grid; grid-template-columns:1.1fr 1fr 1.2fr; gap:12px;
  margin:10px 0 14px; padding:12px 14px; border-radius:14px;
  background:rgba(8,20,38,.55); border:1px solid rgba(148,163,184,.18);
}
@media(max-width:880px){ .limits-strip{grid-template-columns:1fr} }
.limit-block .limit-label{
  font-size:.72rem; font-weight:800; text-transform:uppercase; letter-spacing:.7px;
  color:#7dd3fc; margin-bottom:4px;
}
.limit-block .limit-value{ font-size:.95rem; color:#e2e8f0; }
.limit-bar{
  margin-top:6px; height:6px; border-radius:999px;
  background:rgba(148,163,184,.22); overflow:hidden;
}
.limit-bar-fill{
  height:100%; border-radius:999px;
  background:linear-gradient(90deg,#38bdf8,#22c55e);
  transition:width .35s ease;
}
</style></head><body>
<canvas id="snow" aria-hidden="true"></canvas>

<div id="toast" class="toast" role="alert" aria-live="assertive">
  <button class="toast-close" type="button" onclick="hideToast()">✕</button>
  <h3 id="toastTitle"></h3>
  <p id="toastBody"></p>
</div>

<div class="wrap">
  <div class="hero snow-cap-host" id="heroHost">
    <canvas class="snowcap"></canvas>
    <div class="hero-top">
      <div class="winter-pill">❄️ Winter Hacks · Bharat Builds Tour</div>
      <div class="demo-pill" id="demoPill">DEMO · simulated recipients</div>
      <button id="langBtn" class="lang-toggle" type="button">🌐 मराठीत पहा</button>
    </div>
    <h1 id="heroTitle">❄️ Thand Salah — Coordinator Approval</h1>
    <p class="sub" id="heroSub">MPKV Rahuri advisory + Open-Meteo forecast → coordinator-approved Marathi alert.</p>
  </div>

  <div id="app" style="margin-top:6px">Loading proposals...</div>

  <div class="footer">
    <span id="footerText">Credits: Open-Meteo (forecast) • MPKV Rahuri (bulletins) • Demo only, not an official advisory.</span>
  </div>
</div>

<script>
const I18N = {
  en: {
    langBtn: "🌐 मराठीत पहा",
    heroTitle: "❄️ Thand Salah — Coordinator Approval",
    heroSub: "MPKV Rahuri advisory + Open-Meteo forecast → coordinator-approved Marathi alert.",
    demoPill: "DEMO · simulated recipients",
    footerText: "Credits: Open-Meteo (forecast) • MPKV Rahuri (bulletins) • Demo only, not an official advisory.",
    noProposals: "No proposals (quiet by default — no threshold crossed).",
    realData: "Based on latest forecast",
    simulated: "SIMULATED / FAULT SWITCH (demo only)",
    daysOld: " days old",
    approvalLabel: "Approval",
    marathiBoxLabel: "🗣️ Marathi Alert Message",
    advisoryTitle: "Advisory says (official)",
    forecastTitle: "Forecast says (live)",
    minTemp: "min",
    threshold: "Threshold",
    dryRun: "Dry-run",
    dryRunText: "Demo: 1 email to a sample coordinator address. 3 farmer groups are simulated.",
    advisoryIs: "Advisory",
    daysOld2: "days old",
    forecastSays: "Forecast",
    vsThreshold: "vs threshold",
    coordinatorApprovalRequired: "Coordinator's approval required.",
    approveBtn: "Approve",
    sendBtn: "Send Alert",
    revokeBtn: "Revoke Approval",
    aiGrounded: "Drafted by Gemini · source sentence ✓ · no dose ✓",
    aiFallback: "Template fallback",
    statusMap: {NOT_APPROVED:"NOT_APPROVED", ACTIVE:"ACTIVE", REVOKED:"REVOKED", EXPIRED:"EXPIRED", MAX_SENDS_REACHED:"MAX_SENDS_REACHED"},
    toastApproveTitle: "✅ Approved",
    toastApproveBody: "Scoped approval active.",
    toastSentTitle: "📬 Alert Sent",
    toastSentBody: "SNS email sent to sample coordinator inbox.",
    toastAlreadyTitle: "⚠️ Already Sent",
    toastAlreadyBody: "Duplicate blocked by idempotency key.",
    toastBlockedTitle: "⛔ Send Blocked",
    toastBlockedRevoked: "Approval has been revoked. Sends are blocked.",
    toastBlockedNotApproved: "Coordinator's approval required before sending.",
    toastRevokeTitle: "🛑 Approval Revoked",
    toastRevokeBody: "All future sends are now blocked.",
    toastErrorTitle: "❌ Error",
    limitsTitle: "Approval limits",
    limitsLeftOf: "of",
    limitsSendsLeft: "sends left",
    limitsExpiry: "Expiry",
    limitsScope: "Scope",
    limitsScopeText: "1 alert type · {district} · 1 template"
  },
  mr: {
    langBtn: "🌐 View in English",
    heroTitle: "❄️ थंड सल्ला — समन्वयक मंजुरी",
    heroSub: "MPKV राहुरी सल्ला + Open-Meteo हवामान अंदाज → समन्वयकाच्या मंजुरीने मराठी अलर्ट.",
    demoPill: "डेमो · नमुना प्राप्तकर्ते",
    footerText: "श्रेय: Open-Meteo (हवामान अंदाज) • MPKV राहुरी (कृषी सल्ला पत्रके) • फक्त डेमो, अधिकृत सल्ला नाही.",
    noProposals: "कोणतेही प्रस्ताव नाहीत (डिफॉल्टनुसार शांत — मर्यादा ओलांडली नाही).",
    realData: "नवीनतम हवामान अंदाजावर आधारित",
    simulated: "सिम्युलेटेड / फॉल्ट स्विच (फक्त डेमो)",
    daysOld: " दिवस जुने",
    approvalLabel: "मंजुरी",
    marathiBoxLabel: "🗣️ मराठी अलर्ट संदेश",
    advisoryTitle: "अधिकृत सल्ला",
    forecastTitle: "हवामान अंदाज (लाइव्ह)",
    minTemp: "किमान",
    threshold: "मर्यादा",
    dryRun: "ड्राय-रन",
    dryRunText: "डेमो: नमुना समन्वयक पत्त्यावर 1 ईमेल. 3 शेतकरी गट सिम्युलेटेड आहेत.",
    advisoryIs: "सल्ला",
    daysOld2: "दिवस जुना",
    forecastSays: "अंदाज",
    vsThreshold: "विरुद्ध मर्यादा",
    coordinatorApprovalRequired: "समन्वयकाची मंजुरी आवश्यक.",
    approveBtn: "मंजूर करा",
    sendBtn: "अलर्ट पाठवा",
    revokeBtn: "मंजुरी रद्द करा",
    aiGrounded: "Gemini ने मसुदा तयार केला · स्रोत वाक्य ✓ · औषध नाही ✓",
    aiFallback: "टेम्प्लेट फॉलबॅक",
    statusMap: {NOT_APPROVED:"मंजुरी नाही", ACTIVE:"सक्रिय", REVOKED:"रद्द", EXPIRED:"मुदत संपली", MAX_SENDS_REACHED:"जास्तीत जास्त पाठवणे झाले"},
    toastApproveTitle: "✅ मंजूर",
    toastApproveBody: "मर्यादित मंजुरी सक्रिय.",
    toastSentTitle: "📬 अलर्ट पाठवला",
    toastSentBody: "नमुना समन्वयक इनबॉक्सवर SNS ईमेल पाठवला.",
    toastAlreadyTitle: "⚠️ आधीच पाठवलेला",
    toastAlreadyBody: "Idempotency key मुळे डुप्लिकेट रोखले.",
    toastBlockedTitle: "⛔ पाठवणे थांबवले",
    toastBlockedRevoked: "मंजुरी रद्द आहे. पाठवणे थांबवले आहे.",
    toastBlockedNotApproved: "पाठवण्यापूर्वी समन्वयकाची मंजुरी आवश्यक.",
    toastRevokeTitle: "🛑 मंजुरी रद्द",
    toastRevokeBody: "पुढील सर्व मेसेज थांबवले आहेत.",
    toastErrorTitle: "❌ त्रुटी",
    limitsTitle: "मंजुरी मर्यादा",
    limitsLeftOf: "पैकी",
    limitsSendsLeft: "मेसेज शिल्लक",
    limitsExpiry: "मुदत",
    limitsScope: "व्याप्ती",
    limitsScopeText: "1 अलर्ट प्रकार · {district} · 1 टेम्पलेट"
  }
};

let LANG = localStorage.getItem('ts_lang') || 'en';
if(!I18N[LANG]) LANG = 'en';
function t(k){ return (I18N[LANG] && I18N[LANG][k]) || I18N.en[k] || k; }

function applyStaticLang(){
  document.documentElement.lang = LANG === 'mr' ? 'mr' : 'en';
  document.body.classList.toggle('lang-mr', LANG === 'mr');
  const setText = (id, key) => {
    const el = document.getElementById(id);
    if (el) el.textContent = t(key);
  };
  setText('langBtn', 'langBtn');
  setText('heroTitle', 'heroTitle');
  setText('heroSub', 'heroSub');
  setText('demoPill', 'demoPill');
  setText('footerText', 'footerText');
}

function statusText(s){ return (I18N[LANG].statusMap && I18N[LANG].statusMap[s]) || s; }

let toastTimer = null;
function showToast(title, body, kind){
  const el = document.getElementById('toast');
  el.className = 'toast show ' + (kind || 'ok');
  document.getElementById('toastTitle').textContent = title;
  document.getElementById('toastBody').textContent = body || '';
  if(toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { hideToast(); }, 8000);
}
function hideToast(){
  const el = document.getElementById('toast');
  if(el) el.classList.remove('show');
  if(toastTimer){ clearTimeout(toastTimer); toastTimer = null; }
}

// ===== Snowfall canvas (global) =====
(function(){
  const canvas = document.getElementById('snow');
  const ctx = canvas.getContext('2d');
  let W = 0, H = 0, flakes = [];
  const pointer = { x: -9999, y: -9999, active: false };
  function resize(){ W = canvas.width = window.innerWidth; H = canvas.height = window.innerHeight; init(); }
  function init(){
    const density = Math.min(140, Math.max(70, Math.floor((W * H) / 14000)));
    flakes = [];
    for(let i = 0; i < density; i++){
      const depth = Math.random();
      flakes.push({
        x: Math.random()*W, y: Math.random()*H, depth,
        r: 0.8 + depth*3 + Math.random()*0.9,
        speed: 0.35 + depth*1.25 + Math.random()*0.35,
        drift: (Math.random()-0.5)*(0.35+depth*0.65),
        alpha: 0.28 + depth*0.55,
        wobble: Math.random()*Math.PI*2,
        wobbleSpeed: 0.008 + Math.random()*0.015,
        melt: 0
      });
    }
  }
  function draw(){
    ctx.clearRect(0,0,W,H);
    for(const f of flakes){
      const dx = f.x - pointer.x, dy = f.y - pointer.y;
      const dist = Math.hypot(dx,dy);
      const clearRadius = 95 + f.depth*55;
      if(pointer.active && dist < clearRadius){
        const force = (1 - dist/clearRadius);
        f.x += (dx/(dist||1))*force*2.4;
        f.y += (dy/(dist||1))*force*1.8 - force*0.5;
        f.melt = Math.min(1, f.melt+0.12);
      } else f.melt = Math.max(0, f.melt-0.035);
      f.wobble += f.wobbleSpeed;
      f.x += f.drift + Math.sin(f.wobble)*0.18;
      f.y += f.speed*(1-f.melt*0.8);
      if(f.y > H+12){ f.y = -12; f.x = Math.random()*W; f.melt = 0; }
      if(f.x < -12) f.x = W+12;
      if(f.x > W+12) f.x = -12;
      const a = f.alpha*(1-f.melt*0.9);
      if(a <= 0.02) continue;
      ctx.beginPath(); ctx.arc(f.x,f.y,f.r,0,Math.PI*2);
      ctx.fillStyle = 'rgba(224,242,254,'+a+')'; ctx.fill();
    }
    requestAnimationFrame(draw);
  }
  window.addEventListener('resize', resize);
  window.addEventListener('pointermove', e => { pointer.x = e.clientX; pointer.y = e.clientY; pointer.active = true; });
  window.addEventListener('pointerleave', () => { pointer.active = false; });
  resize(); draw();
})();

// ===== Persistent snow caps =====
const snowCapControllers = new Map();

function createSnowCapController(host){
  const canvas = host.querySelector('.snowcap');
  if(!canvas) return null;
  const ctx = canvas.getContext('2d');
  let w = 0, h = 0;
  let bumps = [];
  let drips = [];
  const pointer = { x: -9999, y: -9999, hover: false };
  let rafId = null;

  function resize(){
    const rect = host.getBoundingClientRect();
    w = canvas.width = Math.max(160, Math.floor(rect.width - 24));
    h = canvas.height = 26;
    if(!bumps.length) buildSnow();
  }
  function buildSnow(){
    bumps = [];
    let x = 0;
    while(x < w){
      const segW = 12 + Math.random() * 26;
      const bump = 6 + Math.random() * 14;
      bumps.push({
        x: x + segW/2,
        baseRx: segW/2 + Math.random()*5,
        maxRy: bump,
        curRy: bump,
        cleared: 0,
        regrowDelay: 0
      });
      x += segW * 0.78;
    }
  }
  function updateAndDraw(){
    ctx.clearRect(0, 0, w, h);
    if(pointer.hover){
      for(const b of bumps){
        const d = Math.hypot(b.x - pointer.x, b.curRy - pointer.y);
        if(d < 55){
          const before = b.cleared;
          b.cleared = Math.min(1, b.cleared + 0.16);
          b.curRy = Math.max(0, b.curRy - b.maxRy * 0.10);
          b.regrowDelay = 0;
          if(before < 0.5 && b.cleared >= 0.5 && Math.random() < 0.4){
            drips.push({
              x: b.x + (Math.random()-0.5)*8,
              y: 2,
              vy: 0.4 + Math.random()*0.7,
              r: 1 + Math.random()*1.2,
              alpha: 0.85
            });
          }
        }
      }
    } else {
      for(const b of bumps){
        if(b.cleared > 0){
          b.regrowDelay += 1;
          if(b.regrowDelay > 45){
            b.cleared = Math.max(0, b.cleared - 0.0026);
            b.curRy = Math.min(b.maxRy, b.curRy + b.maxRy * 0.0022);
          }
        } else {
          b.curRy = Math.min(b.maxRy, b.curRy + b.maxRy * 0.0008);
        }
      }
    }
    ctx.save();
    ctx.fillStyle = 'rgba(240,249,255,0.92)';
    for(const b of bumps){
      if(b.cleared >= 1 && b.curRy <= 0.2) continue;
      ctx.globalAlpha = (1 - b.cleared) * 0.95;
      ctx.beginPath();
      ctx.ellipse(b.x, 0, b.baseRx * (1 - b.cleared*0.35), Math.max(0.2, b.curRy), 0, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
    for(let i = drips.length - 1; i >= 0; i--){
      const d = drips[i];
      d.y += d.vy; d.vy += 0.02; d.alpha -= 0.006;
      if(d.y > h + 4 || d.alpha <= 0){ drips.splice(i,1); continue; }
      ctx.beginPath(); ctx.arc(d.x, d.y, d.r, 0, Math.PI*2);
      ctx.fillStyle = 'rgba(224,242,254,' + d.alpha + ')'; ctx.fill();
    }
    rafId = requestAnimationFrame(updateAndDraw);
  }
  host.addEventListener('pointermove', e => {
    const rect = canvas.getBoundingClientRect();
    pointer.x = e.clientX - rect.left; pointer.y = e.clientY - rect.top; pointer.hover = true;
  });
  host.addEventListener('pointerleave', () => { pointer.hover = false; });
  host.addEventListener('pointerenter', () => { pointer.hover = true; });
  resize(); updateAndDraw();
  window.addEventListener('resize', () => { resize(); });
  return { destroy: () => { if(rafId) cancelAnimationFrame(rafId); } };
}

function ensureSnowCaps(){
  document.querySelectorAll('.snow-cap-host').forEach(host => {
    if(!snowCapControllers.has(host)){
      const ctrl = createSnowCapController(host);
      if(ctrl) snowCapControllers.set(host, ctrl);
    }
  });
}

function buildCardHtml(p){
  const freshnessTxt = `${p.freshness.age_days}${t('daysOld')}`;
  const labelTxt = p.simulated ? t('simulated') : t('realData');
  const advRange = Array.isArray(p.advisory_says.min_temp_c_range) ? p.advisory_says.min_temp_c_range : null;
  const advRangeTxt = advRange && advRange.length === 2 ? `${advRange[0]}–${advRange[1]}°C` : '—';

  const advisoryBody = LANG === 'mr'
    ? `${p.advisory_says.source} (दि. ${p.advisory_says.bulletin_date}) · पत्रकातील किमान तापमान अंदाज: <b>${advRangeTxt}</b>`
    : `${p.advisory_says.source} (dated ${p.advisory_says.bulletin_date}) · Bulletin min-temp forecast: <b>${advRangeTxt}</b>`;

  const forecastBody = LANG === 'mr'
    ? `${p.date} · ${t('minTemp')} <b>${p.forecast_now_says.min_temp_c}°C</b> · ${t('threshold')} ${p.threshold_c}°C`
    : `${p.date} · ${t('minTemp')} <b>${p.forecast_now_says.min_temp_c}°C</b> · ${t('threshold')} ${p.threshold_c}°C`;

  const dryRunTxt = `<b>${t('dryRun')}:</b> ${t('dryRunText')} · ${t('advisoryIs')} ${p.freshness.age_days} ${t('daysOld2')} · ${t('forecastSays')} ${p.forecast_now_says.min_temp_c}°C ${t('vsThreshold')} ${p.threshold_c}°C · ${t('coordinatorApprovalRequired')}`;

  // ===== Approval limits strip =====
  const ap = p.approval || null;
  const maxSends = Number((ap && ap.max_sends) || 5);
  const used = Number((ap && ap.sends_used) || 0);
  const left = Math.max(0, maxSends - used);

  let expiresTxt = '—';
  if(ap && ap.expires_at){
    const exp = new Date(String(ap.expires_at).replace('Z','+00:00'));
    const day = exp.toLocaleDateString(undefined, { day:'2-digit', month:'short' });
    const daysLeft = Math.max(0, Math.ceil((exp.getTime() - Date.now()) / (1000*60*60*24)));
    expiresTxt = LANG === 'mr'
      ? `${day} पर्यंत (${daysLeft} दिवस शिल्लक)`
      : `${day} (${daysLeft} days left)`;
  }

  let statusBadgeClass = 'gray';
  if(p.approval_status === 'ACTIVE') statusBadgeClass = 'green';
  else if(p.approval_status === 'REVOKED' || p.approval_status === 'EXPIRED' || p.approval_status === 'MAX_SENDS_REACHED') statusBadgeClass = 'red';

  const pct = Math.min(100, Math.round((used / maxSends) * 100));

  const limitsStrip = `
    <div class="limits-strip">
      <div class="limit-block">
        <div class="limit-label">${t('limitsTitle')}</div>
        <div class="limit-value">
          <b>${left}</b> ${t('limitsLeftOf')} ${maxSends} ${t('limitsSendsLeft')}
          <div class="limit-bar"><div class="limit-bar-fill" style="width:${pct}%"></div></div>
        </div>
      </div>
      <div class="limit-block">
        <div class="limit-label">${t('limitsExpiry')}</div>
        <div class="limit-value">${expiresTxt}</div>
      </div>
      <div class="limit-block">
        <div class="limit-label">${t('limitsScope')}</div>
        <div class="limit-value">${t('limitsScopeText').replace('{district}', p.district)}</div>
      </div>
    </div>`;

  const ai = p.ai_agent || {};
  const aiBadge = ai.mode === 'grounded_ai_agent'
    ? `<span class="badge ai-badge">${t('aiGrounded')}</span>`
    : `<span class="badge ai-badge">${t('aiFallback')}</span>`;

  const sendDisabled = (p.approval_status !== 'ACTIVE') ? 'disabled' : '';

  return `
    <canvas class="snowcap"></canvas>
    <div class="card-head">
      <h2>${p.alert_type} — ${p.district} (${p.district_mr || ''}) — ${p.date}</h2>
      <span class="badge ${p.simulated?'sim':'real'}">${labelTxt}</span>
      <span class="badge ${p.freshness.banner}">${freshnessTxt}</span>
      <span class="badge ${statusBadgeClass}">${t('approvalLabel')}: ${statusText(p.approval_status)}</span>
      ${aiBadge}
    </div>
    ${limitsStrip}
    <div class="marathi-box">
      <div class="marathi-label">${t('marathiBoxLabel')}</div>
      <p class="marathi-text">${p.message_mr}</p>
    </div>
    <div class="grid">
      <div class="panel"><h3>${t('advisoryTitle')}</h3><p>${advisoryBody}</p></div>
      <div class="panel"><h3>${t('forecastTitle')}</h3><p>${forecastBody}</p></div>
    </div>
    <div class="dry-run">${dryRunTxt}</div>
    <div class="actions">
      <button class="action approve" onclick="act('/api/approve','${p.proposal_id}')">${t('approveBtn')}</button>
      <button class="action send" ${sendDisabled} onclick="act('/api/send','${p.proposal_id}')">${t('sendBtn')}</button>
      <button class="action revoke" onclick="act('/api/revoke','${p.proposal_id}')">${t('revokeBtn')}</button>
    </div>`;
}

function updateCardInPlace(cardEl, p){
  const snowCanvas = cardEl.querySelector('.snowcap');
  cardEl.classList.toggle('sim-card', !!p.simulated);
  cardEl.classList.toggle('real-card', !p.simulated);

  const temp = document.createElement('div');
  temp.innerHTML = buildCardHtml(p);
  const freshCanvas = temp.querySelector('.snowcap');
  if(freshCanvas) temp.removeChild(freshCanvas);

  Array.from(cardEl.children).forEach(child => {
    if(child !== snowCanvas) cardEl.removeChild(child);
  });
  while(temp.firstChild) cardEl.appendChild(temp.firstChild);
}

async function load(){
  try {
    const r = await fetch('/api/proposals');
    const d = await r.json();
    const el = document.getElementById('app');
    if(!d.proposals || !d.proposals.length){
      el.innerHTML = '<div class="card"><p>' + t('noProposals') + '</p></div>';
      ensureSnowCaps();
      return;
    }

    const existingCards = new Map();
    Array.from(el.children).forEach(c => {
      if(c.dataset && c.dataset.proposalId) existingCards.set(c.dataset.proposalId, c);
    });

    d.proposals.forEach(p => {
      let cardEl = existingCards.get(p.proposal_id);
      if(!cardEl){
        cardEl = document.createElement('div');
        cardEl.className = 'card snow-cap-host';
        cardEl.dataset.proposalId = p.proposal_id;
        cardEl.innerHTML = buildCardHtml(p);
        el.appendChild(cardEl);
      } else {
        updateCardInPlace(cardEl, p);
      }
    });

    const currentIds = new Set(d.proposals.map(p => p.proposal_id));
    existingCards.forEach((elCard, id) => {
      if(!currentIds.has(id)) elCard.remove();
    });

    ensureSnowCaps();
  } catch (e) {
    const el = document.getElementById('app');
    if (el) el.innerHTML = '<div class="card"><p>Failed to load proposals.</p></div>';
  }
}

async function act(path, id){
  try {
    const group = 'sample_group_1';
    const r = await fetch(path, {
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({proposal_id:id, group})
    });
    const d = await r.json();
    if(path.includes('approve')){
      if(d.status === 'approved') showToast(t('toastApproveTitle'), t('toastApproveBody'), 'ok');
      else showToast(t('toastErrorTitle'), d.error || 'Approve failed', 'err');
    } else if(path.includes('send')){
      if(d.status === 'sent') showToast(t('toastSentTitle'), t('toastSentBody'), 'ok');
      else if(d.status === 'already_sent') showToast(t('toastAlreadyTitle'), t('toastAlreadyBody'), 'warn');
      else if(d.status === 'blocked'){
        const reason = d.reason === 'REVOKED' ? t('toastBlockedRevoked')
          : d.reason === 'NOT_APPROVED' ? t('toastBlockedNotApproved')
          : ('Reason: ' + (d.reason || 'blocked'));
        showToast(t('toastBlockedTitle'), reason, 'err');
      } else showToast(t('toastErrorTitle'), 'Send failed', 'warn');
    } else if(path.includes('revoke')){
      showToast(t('toastRevokeTitle'), t('toastRevokeBody'), 'warn');
    }
    await load();
  } catch (e) {
    showToast(t('toastErrorTitle'), 'Network error', 'err');
  }
}

document.getElementById('langBtn').addEventListener('click', () => {
  LANG = (LANG === 'en') ? 'mr' : 'en';
  localStorage.setItem('ts_lang', LANG);
  applyStaticLang();
  load();
});

applyStaticLang();
ensureSnowCaps();
load();
</script></body></html>"""


def lambda_handler(event, context):
    method = event.get("requestContext", {}).get("http", {}).get("method") or event.get("httpMethod") or "GET"
    path = event.get("rawPath") or event.get("path") or "/"
    body_raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        body_raw = base64.b64decode(body_raw).decode("utf-8")
    try:
        body = json.loads(body_raw) if body_raw else {}
    except Exception:
        body = {}

    headers = {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"}
    try:
        if method == "GET" and path in ("/", ""):
            return {"statusCode": 200, "headers": {"Content-Type": "text/html; charset=utf-8"}, "body": HTML}
        if method == "GET" and path == "/api/proposals":
            return {"statusCode": 200, "headers": headers, "body": json.dumps(api_proposals(), ensure_ascii=False, default=str)}
        if method == "POST" and path == "/api/approve":
            res, code = api_approve(body)
            return {"statusCode": code, "headers": headers, "body": json.dumps(res, ensure_ascii=False, default=str)}
        if method == "POST" and path == "/api/send":
            res, code = api_send(body)
            return {"statusCode": code, "headers": headers, "body": json.dumps(res, ensure_ascii=False, default=str)}
        if method == "POST" and path == "/api/revoke":
            res, code = api_revoke(body)
            return {"statusCode": code, "headers": headers, "body": json.dumps(res, ensure_ascii=False, default=str)}
        return {"statusCode": 404, "headers": headers, "body": json.dumps({"error": "not found"})}
    except Exception as e:
        return {"statusCode": 500, "headers": headers, "body": json.dumps({"error": str(e)})}