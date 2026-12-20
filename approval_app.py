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
        f"[Thand Salah Alert — {'SIMULATED DEMO' if proposal.get('simulated') else 'REAL DATA'}]\n"
        f"District: {proposal['district']} ({proposal.get('district_mr', '')})\n"
        f"Date: {proposal['date']} | Type: {proposal['alert_type']}\n\n"
        f"{proposal['message_mr']}\n\n"
        f"Advisory: {proposal['advisory_says']['source']} (dated {proposal['advisory_says']['bulletin_date']})\n"
        f"Forecast: {proposal['forecast_now_says']['source']}, min {proposal['forecast_now_says']['min_temp_c']}°C\n"
        f"Freshness: {proposal['freshness']['age_days']} days old ({proposal['freshness']['banner']} / {proposal['freshness']['confidence']} confidence)\n"
        f"Note: No chemical doses included. Consult official bulletin / local agriculture office."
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
  --bg1:#071426; --bg2:#0d213d; --bg3:#132e52;
  --card:rgba(15, 32, 56, .78);
  --card2:rgba(21, 43, 74, .86);
  --ice:#bae6fd; --ice2:#7dd3fc; --snow:#f0f9ff;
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
.wrap{position:relative;z-index:2;max-width:1180px;margin:0 auto;padding:22px 18px 40px}
.hero{
  position:relative; padding:26px 24px 22px; border-radius:22px; overflow:hidden;
  background:linear-gradient(135deg, rgba(18,42,74,.9), rgba(8,22,42,.86));
  border:1px solid rgba(186,230,253,.22);
  box-shadow:0 20px 60px rgba(0,0,0,.45), inset 0 1px 0 rgba(255,255,255,.12);
}
.hero-top{display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:10px; margin-bottom:10px}
.hero h1{
  margin:0 0 8px; font-size:clamp(1.55rem, 3.2vw, 2.35rem); letter-spacing:.2px;
  font-weight:800; color:#f8fafc; text-shadow:0 2px 18px rgba(56,189,248,.28);
}
.hero .sub{margin:0; color:#cbd5e1; font-size:.98rem; line-height:1.55; max-width:920px}
.winter-pill{
  display:inline-flex; align-items:center; gap:8px; font-size:.8rem; font-weight:700;
  padding:6px 12px; border-radius:999px;
  background:rgba(56,189,248,.14); border:1px solid rgba(125,211,252,.35); color:#e0f2fe;
  letter-spacing:.4px; text-transform:uppercase;
}
.lang-toggle{
  display:inline-flex; align-items:center; gap:8px; cursor:pointer; user-select:none;
  padding:8px 14px; border-radius:999px; border:1px solid rgba(125,211,252,.45);
  background:rgba(8,47,73,.75); color:#e0f2fe; font-weight:800; font-size:.85rem;
  transition:transform .12s ease, background .12s ease;
}
.lang-toggle:hover{transform:translateY(-1px); background:rgba(14,116,144,.65)}
.meta-strip{display:flex; flex-wrap:wrap; gap:10px; margin-top:16px}
.pill{
  font-size:.82rem; padding:7px 12px; border-radius:999px;
  background:rgba(15,23,42,.62); border:1px solid rgba(148,163,184,.22); color:#cbd5e1;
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
.badge{padding:5px 10px; border-radius:999px; font-size:.76rem; font-weight:800; letter-spacing:.2px}
.real{background:rgba(22,101,52,.85); color:#dcfce7; border:1px solid rgba(74,222,128,.35)}
.sim{background:rgba(146,64,14,.88); color:#fef3c7; border:1px solid rgba(251,191,36,.4)}
.green{background:rgba(22,101,52,.85); color:#dcfce7}
.yellow{background:rgba(133,77,14,.9); color:#fef3c7}
.red{background:rgba(153,27,27,.9); color:#fee2e2}
.gray{background:rgba(51,65,85,.9); color:#e2e8f0}
.grid{display:grid; grid-template-columns:1.35fr .95fr; gap:16px; margin-top:14px}
@media(max-width:880px){.grid{grid-template-columns:1fr}}
.panel{
  background:rgba(8,20,38,.66); border:1px solid rgba(148,163,184,.16);
  border-radius:14px; padding:14px 16px;
}
.panel h3{margin:0 0 8px; font-size:.82rem; text-transform:uppercase; letter-spacing:.7px; color:#7dd3fc}
.panel p{margin:0; font-size:.95rem; line-height:1.6; color:#e2e8f0}
.ai-panel{margin-top:14px; border-color:rgba(125,211,252,.4)}
.marathi-box{
  position:relative; margin-top:14px; padding:22px 24px; border-radius:18px;
  background:linear-gradient(145deg, rgba(14,116,144,.28), rgba(7,30,54,.92));
  border:1.5px solid rgba(125,211,252,.55);
  box-shadow:0 0 0 1px rgba(255,255,255,.05) inset, 0 12px 36px rgba(2,132,199,.18);
}
.marathi-label{
  display:inline-flex; align-items:center; gap:8px; font-size:.78rem; font-weight:800;
  color:#7dd3fc; text-transform:uppercase; letter-spacing:.8px; margin-bottom:10px;
}
.marathi-text{
  font-family:'Noto Sans Devanagari','Mukta',system-ui,sans-serif;
  font-size:clamp(1.28rem, 2.5vw, 1.72rem) !important;
  line-height:1.75 !important; font-weight:700; color:#f8fafc !important;
  letter-spacing:.1px; margin:0; white-space:pre-wrap;
  text-shadow:0 1px 10px rgba(125,211,252,.25);
}
.dry-run{
  margin-top:14px; padding:12px 14px; border-radius:12px;
  background:rgba(56,189,248,.1); border:1px dashed rgba(125,211,252,.38);
  font-size:.93rem; line-height:1.55; color:#e0f2fe;
}
.actions{display:flex; flex-wrap:wrap; gap:10px; margin-top:18px}
button.action{
  padding:12px 18px; border:0; border-radius:12px; cursor:pointer; font-weight:800;
  font-size:.92rem; letter-spacing:.15px; transition:transform .12s ease, box-shadow .12s ease, filter .12s ease;
}
button.action:hover{transform:translateY(-2px); filter:brightness(1.05)}
button.action:active{transform:translateY(0)}
.approve{background:linear-gradient(180deg,#4ade80,#16a34a); color:#052e16; box-shadow:0 8px 20px rgba(34,197,94,.28)}
.send{background:linear-gradient(180deg,#7dd3fc,#0ea5e9); color:#082f49; box-shadow:0 8px 20px rgba(56,189,248,.28)}
.revoke{background:linear-gradient(180deg,#f87171,#dc2626); color:#fff; box-shadow:0 8px 20px rgba(239,68,68,.25)}
.result{margin-top:12px; font-size:.84rem; color:#93c5fd; word-break:break-word; min-height:1.2em}
.footer{margin-top:26px; font-size:.82rem; color:#94a3b8; text-align:center; line-height:1.5}
.snowcap{
  position:absolute; left:12px; right:12px; top:-8px; height:26px;
  width:calc(100% - 24px); pointer-events:none; z-index:3;
}
.toast{
  position:fixed; left:50%; top:50%; transform:translate(-50%,-50%) scale(.96);
  z-index:9999; min-width:340px; max-width:min(760px, 92vw);
  padding:24px 26px; border-radius:20px;
  background:rgba(6,18,36,.97); color:#f8fafc;
  border:2.5px solid #38bdf8; box-shadow:0 28px 90px rgba(0,0,0,.72);
  opacity:0; pointer-events:none; transition:opacity .18s ease, transform .18s ease;
  font-family:'Inter','Noto Sans Devanagari',sans-serif;
}
.toast.show{opacity:1; transform:translate(-50%,-50%) scale(1); pointer-events:auto}
.toast.ok{border-color:#22c55e; box-shadow:0 28px 90px rgba(34,197,94,.35)}
.toast.warn{border-color:#f59e0b; box-shadow:0 28px 90px rgba(245,158,11,.35)}
.toast.err{border-color:#ef4444; box-shadow:0 28px 90px rgba(239,68,68,.35)}
.toast h3{margin:0 0 10px; font-size:1.45rem; font-weight:800; display:flex; align-items:center; gap:10px}
.toast p{margin:0; font-size:1.08rem; line-height:1.55; color:#e2e8f0}
.toast pre{
  margin:14px 0 0; padding:12px 14px; border-radius:12px;
  background:rgba(2,6,23,.75); border:1px solid rgba(148,163,184,.25);
  font-size:.88rem; line-height:1.45; color:#bae6fd; white-space:pre-wrap; word-break:break-word;
}
.toast-close{
  position:absolute; top:12px; right:14px; background:transparent; border:0;
  color:#94a3b8; font-size:1.2rem; cursor:pointer; font-weight:800;
}
.toast-close:hover{color:#fff}
@media (prefers-reduced-motion: reduce){ #snow{display:none} }
</style></head><body>
<canvas id="snow" aria-hidden="true"></canvas>

<div id="toast" class="toast" role="alert" aria-live="assertive">
  <button class="toast-close" type="button" onclick="hideToast()">✕</button>
  <h3 id="toastTitle"></h3>
  <p id="toastBody"></p>
  <pre id="toastRaw" style="display:none"></pre>
</div>

<div class="wrap">
  <div class="hero snow-cap-host">
    <canvas class="snowcap"></canvas>
    <div class="hero-top">
      <div class="winter-pill">❄️ Winter Hacks · Bharat Builds Tour</div>
      <button id="langBtn" class="lang-toggle" type="button">🌐 मराठीत पहा</button>
    </div>
    <h1 id="heroTitle">❄️ Thand Salah — Coordinator Approval</h1>
    <p class="sub" id="heroSub">Advisory source: MPKV Rahuri (AMFU Dhule). Forecast source: Open-Meteo. All farmer groups / recipients are simulated sample data. Human approval required before any send. No chemical doses included.</p>
    <div class="meta-strip">
      <span class="pill" id="pillLoc">📍 Shirpur / Dhule (Maharashtra)</span>
      <span class="pill" id="pillThr">🌾 Rabi Jowar aphid risk threshold &lt; 15°C</span>
      <span class="pill" id="pillScope">🛡️ Scoped approval · 7 days · max 5 sends</span>
    </div>
  </div>

  <div id="app" style="margin-top:6px">Loading proposals...</div>

  <div class="footer">
    <span id="footerText">Credits: Open-Meteo (forecast) • MPKV Rahuri (bulletins)</span>
  </div>
</div>

<script>
const I18N = {
  en: {
    langBtn: "🌐 मराठीत पहा",
    heroTitle: "❄️ Thand Salah — Coordinator Approval",
    heroSub: "Advisory source: MPKV Rahuri (AMFU Dhule). Forecast source: Open-Meteo. All farmer groups / recipients are simulated sample data. Human approval required before any send. No chemical doses included.",
    pillLoc: "📍 Shirpur / Dhule (Maharashtra)",
    pillThr: "🌾 Rabi Jowar aphid risk threshold < 15°C",
    pillScope: "🛡️ Scoped approval · 7 days · max 5 sends",
    footerText: "Credits: Open-Meteo (forecast) • MPKV Rahuri (bulletins)",
    noProposals: "No proposals (quiet by default — no threshold crossed).",
    realData: "Based on latest forecast",
    simulated: "SIMULATED / FAULT SWITCH (demo only)",
    daysOld: " days old",
    approvalLabel: "Approval",
    marathiBoxLabel: "🗣️ Marathi Alert Message (Main)",
    advisoryTitle: "Advisory says (official source)",
    forecastTitle: "Forecast says (live)",
    minTemp: "min",
    threshold: "Threshold",
    agrees: "agrees",
    dryRun: "Dry-run",
    willGoTo: "This will go to",
    sampleGroups: "sample farmers/groups.",
    advisoryIs: "Advisory is",
    daysOld2: "days old.",
    forecastSays: "Forecast says",
    vsThreshold: "vs threshold",
    noChemical: "No chemical doses included. Human approval required before send.",
    approveBtn: "Approve",
    sendBtn: "Send Alert",
    revokeBtn: "Revoke Approval",
    aiPanelTitle: "🤖 Grounded AI Agent (Gemini)",
    aiMode: "Mode",
    aiModel: "Model",
    aiFallback: "Fallback used",
    aiValidation: "Validation",
    aiGrounding: "Source grounding",
    aiGroundedOk: "Verified against official bulletin (dosing details omitted from outgoing alert)",
    aiNoSource: "—",
    aiYes: "Yes",
    aiNo: "No",
    aiModeGrounded: "grounded_ai_agent",
    aiModeFallback: "template_fallback",
    aiValidationOk: "source_sentence_in_official_text=true; chemical_dose_check=passed",
    statusMap: {NOT_APPROVED:"NOT_APPROVED", ACTIVE:"ACTIVE", REVOKED:"REVOKED", EXPIRED:"EXPIRED", MAX_SENDS_REACHED:"MAX_SENDS_REACHED"},
    toastApproveTitle: "✅ Approved",
    toastApproveBody: "Scoped approval active for 7 days (max 5 sends).",
    toastSentTitle: "📬 Alert Sent",
    toastSentBody: "SNS email sent successfully.",
    toastAlreadyTitle: "⚠️ Already Sent",
    toastAlreadyBody: "Duplicate blocked by idempotency key.",
    toastBlockedTitle: "⛔ Send Blocked",
    toastRevokeTitle: "🛑 Approval Revoked",
    toastRevokeBody: "All future sends are now blocked.",
    toastErrorTitle: "❌ Error"
  },
  mr: {
    langBtn: "🌐 View in English",
    heroTitle: "❄️ थंड सलाह — समन्वयक मंजुरी",
    heroSub: "सल्ला स्रोत: MPKV राहुरी (AMFU धुळे). हवामान अंदाज: Open-Meteo. सर्व शेतकरी गट/प्राप्तकर्ते नमुना (सिम्युलेटेड) आहेत. कोणताही संदेश पाठवण्यापूर्वी मानवी मंजुरी आवश्यक. औषधाची मात्रा संदेशात समाविष्ट नाही.",
    pillLoc: "📍 शिरपूर / धुळे (महाराष्ट्र)",
    pillThr: "🌾 रब्बी ज्वारी मावा किडी धोका मर्यादा < १५°C",
    pillScope: "🛡️ मर्यादित मंजुरी · ७ दिवस · जास्तीत जास्त ५ मेसेज",
    footerText: "श्रेय: Open-Meteo (हवामान अंदाज) • MPKV राहुरी (कृषी सल्ला पत्रके)",
    noProposals: "कोणतेही प्रस्ताव नाहीत (डिफॉल्टनुसार शांत — कोणतीही मर्यादा ओलांडली नाही).",
    realData: "नवीनतम हवामान अंदाजावर आधारित",
    simulated: "सिम्युलेटेड / फॉल्ट स्विच (फक्त डेमो)",
    daysOld: " दिवस जुने",
    approvalLabel: "मंजुरी",
    marathiBoxLabel: "🗣️ मराठी संदेश (मुख्य अलर्ट)",
    advisoryTitle: "अधिकृत सल्ला काय सांगतो?",
    forecastTitle: "हवामान अंदाज काय सांगतो?",
    minTemp: "किमान",
    threshold: "मर्यादा",
    agrees: "सहमत",
    dryRun: "ड्राय-रन",
    willGoTo: "हा संदेश जाईल:",
    sampleGroups: "नमुना शेतकरी/गटांना.",
    advisoryIs: "सल्ला पत्रक",
    daysOld2: "दिवस जुने आहे.",
    forecastSays: "हवामान अंदाज",
    vsThreshold: "विरुद्ध मर्यादा",
    noChemical: "औषधाची मात्रा समाविष्ट नाही. पाठवण्यापूर्वी मानवी मंजुरी आवश्यक.",
    approveBtn: "मंजूर करा",
    sendBtn: "अलर्ट पाठवा",
    revokeBtn: "मंजुरी रद्द करा",
    aiPanelTitle: "🤖 ग्राउंडेड AI एजंट (Gemini)",
    aiMode: "मोड",
    aiModel: "मॉडेल",
    aiFallback: "फॉलबॅक वापरला",
    aiValidation: "व्हॅलिडेशन",
    aiGrounding: "स्रोत पडताळणी",
    aiGroundedOk: "अधिकृत सल्ला पत्रकाविरुद्ध पडताळले (आउटगोइंग अलर्टमधून औषधाची मात्रा वगळली)",
    aiNoSource: "—",
    aiYes: "हो",
    aiNo: "नाही",
    aiModeGrounded: "grounded_ai_agent (ग्राउंडेड)",
    aiModeFallback: "template_fallback (टेम्प्लेट फॉलबॅक)",
    aiValidationOk: "अधिकृत मजकुरात वाक्य सापडले=true; औषध मात्रा तपासणी=उत्तीर्ण",
    statusMap: {NOT_APPROVED:"मंजुरी नाही", ACTIVE:"सक्रिय", REVOKED:"रद्द", EXPIRED:"मुदत संपली", MAX_SENDS_REACHED:"जास्तीत जास्त पाठवणे झाले"},
    toastApproveTitle: "✅ मंजूर",
    toastApproveBody: "७ दिवसांसाठी मर्यादित मंजुरी सक्रिय (जास्तीत जास्त ५ मेसेज).",
    toastSentTitle: "📬 अलर्ट पाठवला",
    toastSentBody: "SNS ईमेल यशस्वीरित्या पाठवला.",
    toastAlreadyTitle: "⚠️ आधीच पाठवलेला",
    toastAlreadyBody: "Idempotency key मुळे डुप्लिकेट रोखले.",
    toastBlockedTitle: "⛔ पाठवणे थांबवले",
    toastRevokeTitle: "🛑 मंजुरी रद्द",
    toastRevokeBody: "पुढील सर्व मेसेज आता थांबवले आहेत.",
    toastErrorTitle: "❌ त्रुटी"
  }
};

let LANG = localStorage.getItem('ts_lang') || 'en';
if(!I18N[LANG]) LANG = 'en';
function t(k){ return (I18N[LANG] && I18N[LANG][k]) || I18N.en[k] || k; }

const MR_ADVISORY_BY_TYPE = {
  aphid_risk: "रब्बी ज्वारी: तापमान १५°से. पेक्षा कमी झाल्यास मावा किडीचा प्रादुर्भाव वाढू शकतो. अधिकृत कृषी सल्ला पत्रक किंवा स्थानिक कृषी कार्यालयाशी संपर्क साधा. (औषधाची मात्रा संदेशात दिलेली नाही.)",
  cold_night_livestock: "पशुधन व पोल्ट्री: थंडीच्या रात्री उबदार ठिकाणी ठेवा; अधिकृत कृषी सल्ला पत्रक पहा.",
  severe_cold: "तीव्र थंडी: पिके व पशुधनाची काळजी घ्या; अधिकृत कृषी सल्ला पत्रक पहा."
};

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
  setText('pillLoc', 'pillLoc');
  setText('pillThr', 'pillThr');
  setText('pillScope', 'pillScope');
  setText('footerText', 'footerText');
}

function mrAdvisoryText(p){
  if(MR_ADVISORY_BY_TYPE[p.alert_type]) return MR_ADVISORY_BY_TYPE[p.alert_type];
  return "अधिकृत कृषी सल्ला पत्रकातील माहिती; तपशीलासाठी पत्रक पहा.";
}
function statusText(s){ return (I18N[LANG].statusMap && I18N[LANG].statusMap[s]) || s; }

let toastTimer = null;
function showToast(title, body, kind, raw){
  const el = document.getElementById('toast');
  el.className = 'toast show ' + (kind || 'ok');
  document.getElementById('toastTitle').textContent = title;
  document.getElementById('toastBody').textContent = body || '';
  const rawEl = document.getElementById('toastRaw');
  if(raw){
    rawEl.style.display = 'block';
    rawEl.textContent = JSON.stringify(raw, null, 2);
  } else {
    rawEl.style.display = 'none';
    rawEl.textContent = '';
  }
  if(toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { hideToast(); }, 8000);
}
function hideToast(){
  const el = document.getElementById('toast');
  if(el) el.classList.remove('show');
  if(toastTimer){ clearTimeout(toastTimer); toastTimer = null; }
}

(function(){
  const canvas = document.getElementById('snow');
  const ctx = canvas.getContext('2d');
  let W = 0, H = 0, flakes = [];
  const pointer = { x: -9999, y: -9999, active: false };

  function resize(){
    W = canvas.width = window.innerWidth;
    H = canvas.height = window.innerHeight;
    init();
  }
  function init(){
    const density = Math.min(140, Math.max(70, Math.floor((W * H) / 14000)));
    flakes = [];
    for(let i = 0; i < density; i++){
      const depth = Math.random();
      flakes.push({
        x: Math.random() * W,
        y: Math.random() * H,
        depth: depth,
        r: 0.8 + depth * 3.0 + Math.random() * 0.9,
        speed: 0.35 + depth * 1.25 + Math.random() * 0.35,
        drift: (Math.random() - 0.5) * (0.35 + depth * 0.65),
        alpha: 0.28 + depth * 0.55,
        wobble: Math.random() * Math.PI * 2,
        wobbleSpeed: 0.008 + Math.random() * 0.015,
        melt: 0
      });
    }
  }
  function draw(){
    ctx.clearRect(0, 0, W, H);
    for(const f of flakes){
      const dx = f.x - pointer.x, dy = f.y - pointer.y;
      const dist = Math.hypot(dx, dy);
      const clearRadius = 95 + f.depth * 55;
      if(pointer.active && dist < clearRadius){
        const force = (1 - dist / clearRadius);
        f.x += (dx / (dist || 1)) * force * 2.4;
        f.y += (dy / (dist || 1)) * force * 1.8 - force * 0.5;
        f.melt = Math.min(1, f.melt + 0.12);
      } else {
        f.melt = Math.max(0, f.melt - 0.035);
      }
      f.wobble += f.wobbleSpeed;
      f.x += f.drift + Math.sin(f.wobble) * 0.18;
      f.y += f.speed * (1 - f.melt * 0.8);
      if(f.y > H + 12){ f.y = -12; f.x = Math.random() * W; f.melt = 0; }
      if(f.x < -12) f.x = W + 12;
      if(f.x > W + 12) f.x = -12;
      const a = f.alpha * (1 - f.melt * 0.9);
      if(a <= 0.02) continue;
      if(f.depth > 0.55){
        ctx.save();
        ctx.shadowColor = 'rgba(224,242,254,0.55)';
        ctx.shadowBlur = f.depth * 10;
        ctx.beginPath();
        ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(240,249,255,' + a + ')';
        ctx.fill();
        ctx.restore();
      } else {
        ctx.beginPath();
        ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(224,242,254,' + a + ')';
        ctx.fill();
      }
    }
    requestAnimationFrame(draw);
  }
  window.addEventListener('resize', resize);
  window.addEventListener('pointermove', (e) => {
    pointer.x = e.clientX; pointer.y = e.clientY; pointer.active = true;
  });
  window.addEventListener('pointerleave', () => { pointer.active = false; });
  window.addEventListener('pointerdown', (e) => {
    pointer.x = e.clientX; pointer.y = e.clientY; pointer.active = true;
  });
  resize();
  draw();
})();

function setupSnowCap(host){
  const canvas = host.querySelector('.snowcap');
  if(!canvas) return;
  const ctx = canvas.getContext('2d');
  let w = 0, h = 0, snowPixels = [];
  const pointer = { x: -9999, y: -9999, hover: false };
  function resize(){
    const rect = host.getBoundingClientRect();
    w = canvas.width = Math.max(160, Math.floor(rect.width - 24));
    h = canvas.height = 26;
    buildSnow();
  }
  function buildSnow(){
    snowPixels = [];
    let x = 0;
    while(x < w){
      const segW = 12 + Math.random() * 26;
      const bump = 6 + Math.random() * 14;
      snowPixels.push({
        x: x + segW / 2,
        y: bump,
        rx: segW / 2 + Math.random() * 5,
        ry: bump,
        cleared: 0
      });
      x += segW * 0.78;
    }
  }
  function draw(){
    ctx.clearRect(0, 0, w, h);
    ctx.save();
    ctx.fillStyle = 'rgba(240,249,255,0.92)';
    for(const b of snowPixels){
      if(b.cleared >= 1) continue;
      ctx.globalAlpha = (1 - b.cleared) * 0.95;
      ctx.beginPath();
      ctx.ellipse(b.x, 0, b.rx, b.ry, 0, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
    if(pointer.hover){
      for(const b of snowPixels){
        const d = Math.hypot(b.x - pointer.x, b.y - pointer.y);
        if(d < 55) b.cleared = Math.min(1, b.cleared + 0.14);
      }
    }
    for(const b of snowPixels){
      if(!pointer.hover && b.cleared > 0 && b.cleared < 1){
        b.cleared = Math.max(0, b.cleared - 0.004);
      }
    }
    requestAnimationFrame(draw);
  }
  host.addEventListener('pointermove', (e) => {
    const rect = canvas.getBoundingClientRect();
    pointer.x = e.clientX - rect.left;
    pointer.y = e.clientY - rect.top;
    pointer.hover = true;
  });
  host.addEventListener('pointerleave', () => { pointer.hover = false; });
  host.addEventListener('pointerenter', () => { pointer.hover = true; });
  resize();
  draw();
  window.addEventListener('resize', () => { resize(); });
}

async function load(){
  try {
    const r = await fetch('/api/proposals');
    const d = await r.json();
    const el = document.getElementById('app');
    if(!d.proposals || !d.proposals.length){
      el.innerHTML = '<div class="card"><p>' + t('noProposals') + '</p></div>';
      document.querySelectorAll('.snow-cap-host').forEach(setupSnowCap);
      return;
    }
    el.innerHTML = d.proposals.map(p => {
      const freshnessTxt = `${p.freshness.age_days}${t('daysOld')}`;
      const labelTxt = p.simulated ? t('simulated') : t('realData');

      const advisoryBody = LANG === 'mr'
        ? `${p.advisory_says.source} (दि. ${p.advisory_says.bulletin_date}); तापमान श्रेणी ${JSON.stringify(p.advisory_says.min_temp_c_range)}°C.<br>${mrAdvisoryText(p)}`
        : `${p.advisory_says.source} (dated ${p.advisory_says.bulletin_date}); min range ${JSON.stringify(p.advisory_says.min_temp_c_range)}°C.<br>${p.advisory_says.text}`;

      const forecastBody = `${p.forecast_now_says.source}, ${p.date} ${t('minTemp')} <b>${p.forecast_now_says.min_temp_c}°C</b><br>${t('threshold')} ${p.threshold_c}°C · ${t('agrees')} = ${p.forecast_now_says.agrees_with_advisory}`;

      const ai = p.ai_agent || {};
      const aiMode = ai.mode === 'grounded_ai_agent' ? t('aiModeGrounded') : (ai.mode === 'template_fallback' ? t('aiModeFallback') : (ai.mode || t('aiModeFallback')));
      const aiFallbackTxt = ai.fallback_used ? t('aiYes') : t('aiNo');
      const aiValidationTxt = ai.validation === 'source_sentence_in_official_text=true; chemical_dose_check=passed'
        ? t('aiValidationOk')
        : (ai.validation || t('aiNoSource'));
      const aiGroundingTxt = ai.source_sentence ? t('aiGroundedOk') : t('aiNoSource');

      const aiPanel = `
        <div class="panel ai-panel">
          <h3>${t('aiPanelTitle')}</h3>
          <p>
            <b>${t('aiMode')}:</b> ${aiMode} ·
            <b>${t('aiModel')}:</b> ${ai.model || 'n/a'} ·
            <b>${t('aiFallback')}:</b> ${aiFallbackTxt}<br>
            <b>${t('aiValidation')}:</b> ${aiValidationTxt}<br>
            <b>${t('aiGrounding')}:</b> ${aiGroundingTxt}
          </p>
        </div>`;

      const dryRunTxt = `<b>${t('dryRun')}:</b> ${t('willGoTo')} <b>${p.sample_recipients} ${t('sampleGroups')}</b> ${t('advisoryIs')} ${p.freshness.age_days} ${t('daysOld2')} ${t('forecastSays')} ${p.forecast_now_says.min_temp_c}°C ${t('vsThreshold')} ${p.threshold_c}°C.<br><span style="opacity:.85">${t('noChemical')}</span>`;

      return `
      <div class="card ${p.simulated ? 'sim-card' : 'real-card'} snow-cap-host">
        <canvas class="snowcap"></canvas>
        <div class="card-head">
          <h2>${p.alert_type} — ${p.district} (${p.district_mr || ''}) — ${p.date}</h2>
          <span class="badge ${p.simulated?'sim':'real'}">${labelTxt}</span>
          <span class="badge ${p.freshness.banner}">${freshnessTxt}</span>
          <span class="badge gray">${t('approvalLabel')}: ${statusText(p.approval_status)}</span>
        </div>

        <div class="marathi-box">
          <div class="marathi-label">${t('marathiBoxLabel')}</div>
          <p class="marathi-text">${p.message_mr}</p>
        </div>

        <div class="grid">
          <div class="panel">
            <h3>${t('advisoryTitle')}</h3>
            <p>${advisoryBody}</p>
          </div>
          <div class="panel">
            <h3>${t('forecastTitle')}</h3>
            <p>${forecastBody}</p>
          </div>
        </div>

        ${aiPanel}

        <div class="dry-run">${dryRunTxt}</div>

        <div class="actions">
          <button class="action approve" onclick="act('/api/approve','${p.proposal_id}')">${t('approveBtn')}</button>
          <button class="action send" onclick="act('/api/send','${p.proposal_id}')">${t('sendBtn')}</button>
          <button class="action revoke" onclick="act('/api/revoke','${p.proposal_id}')">${t('revokeBtn')}</button>
        </div>
        <div id="res-${CSS.escape(p.proposal_id)}" class="result"></div>
      </div>`;
    }).join('');

    document.querySelectorAll('.snow-cap-host').forEach(setupSnowCap);
  } catch (e) {
    const el = document.getElementById('app');
    if (el) el.innerHTML = '<div class="card"><p>Failed to load proposals: ' + e + '</p></div>';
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
      if(d.status === 'approved') showToast(t('toastApproveTitle'), t('toastApproveBody'), 'ok', d);
      else showToast(t('toastErrorTitle'), d.error || 'Approve failed', 'err', d);
    } else if(path.includes('send')){
      if(d.status === 'sent') showToast(t('toastSentTitle'), t('toastSentBody') + ' ' + (d.idempotency_key || ''), 'ok', d);
      else if(d.status === 'already_sent') showToast(t('toastAlreadyTitle'), t('toastAlreadyBody'), 'warn', d);
      else if(d.status === 'blocked') showToast(t('toastBlockedTitle'), 'Reason: ' + (d.reason || ''), 'err', d);
      else showToast(t('toastErrorTitle'), JSON.stringify(d), 'warn', d);
    } else if(path.includes('revoke')){
      showToast(t('toastRevokeTitle'), t('toastRevokeBody'), 'warn', d);
    } else {
      showToast('Response', JSON.stringify(d), 'ok', d);
    }
    await load();
  } catch (e) {
    showToast(t('toastErrorTitle'), String(e), 'err', null);
  }
}

document.getElementById('langBtn').addEventListener('click', () => {
  LANG = (LANG === 'en') ? 'mr' : 'en';
  localStorage.setItem('ts_lang', LANG);
  applyStaticLang();
  load();
});

applyStaticLang();
document.querySelectorAll('.snow-cap-host').forEach(setupSnowCap);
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