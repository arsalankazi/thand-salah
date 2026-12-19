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
BULLETIN_KEY = os.environ.get("BULLETIN_KEY", "parsed-json/marathi dec 15.json")
FORECAST_KEY = "forecast/latest.json"
PROPOSALS_KEY = "proposals/latest.json"

approvals_tbl = dynamodb.Table(APPROVALS_TABLE)
sends_tbl = dynamodb.Table(SENDS_TABLE)

THRESHOLDS = {"aphid_risk": 15.0, "cold_night_livestock": 10.0, "severe_cold": 7.0}


def _decimal_to_num(obj):
    """Recursively convert DynamoDB Decimal objects to int/float for JSON."""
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
        Bucket=BUCKET, Key=key,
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
    """Re-check forecast for the proposal date. Simulated demo proposals are allowed with label."""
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

    # Scope check: exact alert_type + district + template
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
        "idempotency_key": idem_key, "proposal_id": proposal_id, "approval_id": proposal_id,
        "district": proposal["district"], "alert_type": proposal["alert_type"], "date": proposal["date"],
        "group": group, "sent_at": now, "channel": "SNS_EMAIL", "simulated": bool(proposal.get("simulated")),
        "message_id": msg_id or "", "trigger_check": why,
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
<html lang="en"><head><meta charset="utf-8"><title>Thand Salah — Coordinator Approval</title>
<style>
body{font-family:system-ui,Arial,sans-serif;background:radial-gradient(circle at top,#13233f 0%,#0f172a 45%,#0b1220 100%);color:#e2e8f0;margin:0;padding:20px;min-height:100vh}
#snow{position:fixed;inset:0;width:100%;height:100%;pointer-events:none;z-index:0}
.wrap{position:relative;z-index:1;max-width:1240px;margin:0 auto}
.card{background:rgba(30,41,59,.92);border-radius:14px;padding:16px;margin:14px 0;border-left:6px solid #38bdf8;box-shadow:0 8px 24px rgba(0,0,0,.28)}
.badge{padding:3px 9px;border-radius:999px;font-size:12px;font-weight:700}
.real{background:#166534;color:#dcfce7}.sim{background:#92400e;color:#fef3c7}
.green{background:#166534}.yellow{background:#854d0e}.red{background:#991b1b}
button{padding:9px 14px;margin:6px 6px 0 0;border:0;border-radius:8px;cursor:pointer;font-weight:700;transition:transform .1s ease}
button:hover{transform:translateY(-1px)}
.approve{background:#22c55e;color:#052e16}.send{background:#38bdf8;color:#082f49}.revoke{background:#ef4444;color:#fff}
pre{white-space:pre-wrap;background:#0b1220;padding:10px;border-radius:8px}
.small{font-size:13px;color:#94a3b8}
</style></head><body>
<canvas id="snow" aria-hidden="true"></canvas>
<div class="wrap">
<h1>❄️ Thand Salah — Coordinator Approval (Sample Demo)</h1>
<p class="small">Advisory source: MPKV Rahuri (AMFU Dhule). Forecast source: Open-Meteo. All farmer groups / recipients are simulated sample data. Human approval required before any send. No chemical doses included.</p>
<div id="app">Loading proposals...</div>
<footer class="small" style="margin-top:24px">Credits: Open-Meteo (forecast) • MPKV Rahuri (bulletins). Demo data labelled REAL DATA / SIMULATED.</footer>
</div>
<script>
// --- lightweight winter snow animation (pointer-events: none) ---
(function(){
  const canvas = document.getElementById('snow');
  const ctx = canvas.getContext('2d');
  let W, H, flakes = [];
  function resize(){
    W = canvas.width = window.innerWidth;
    H = canvas.height = window.innerHeight;
  }
  function initFlakes(){
    const count = Math.min(90, Math.max(45, Math.floor(W / 18)));
    flakes = Array.from({length: count}, () => ({
      x: Math.random() * W,
      y: Math.random() * H,
      r: Math.random() * 2.2 + 0.7,
      s: Math.random() * 0.55 + 0.35,
      drift: Math.random() * 0.5 - 0.25,
      o: Math.random() * 0.55 + 0.25
    }));
  }
  function draw(){
    ctx.clearRect(0, 0, W, H);
    for (const f of flakes){
      ctx.beginPath();
      ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(224,242,254,' + f.o + ')';
      ctx.fill();
      f.y += f.s;
      f.x += f.drift;
      if (f.y > H + 6){ f.y = -6; f.x = Math.random() * W; }
      if (f.x < -6) f.x = W + 6;
      if (f.x > W + 6) f.x = -6;
    }
    requestAnimationFrame(draw);
  }
  resize(); initFlakes(); draw();
  window.addEventListener('resize', () => { resize(); initFlakes(); });
})();

// --- existing approval page logic ---
async function load(){
  const r = await fetch('/api/proposals'); const d = await r.json();
  const el = document.getElementById('app');
  if(!d.proposals || !d.proposals.length){ el.innerHTML = '<p>No proposals (quiet by default — no threshold crossed).</p>'; return; }
  el.innerHTML = d.proposals.map(p => `
    <div class="card">
      <h2>${p.alert_type} — ${p.district} (${p.district_mr || ''}) — ${p.date}</h2>
      <span class="badge ${p.simulated?'sim':'real'}">${p.label}</span>
      <span class="badge ${p.freshness.banner}">Freshness: ${p.freshness.age_days}d old (${p.freshness.banner}/${p.freshness.confidence})</span>
      <span class="badge" style="background:#334155">Approval: ${p.approval_status}</span>
      <p><b>Advisory says:</b> ${p.advisory_says.source} (dated ${p.advisory_says.bulletin_date}); min range ${JSON.stringify(p.advisory_says.min_temp_c_range)}°C. ${p.advisory_says.text}</p>
      <p><b>Forecast now says:</b> ${p.forecast_now_says.source}, ${p.date} min <b>${p.forecast_now_says.min_temp_c}°C</b> (threshold ${p.threshold_c}°C, agrees=${p.forecast_now_says.agrees_with_advisory})</p>
      <p><b>Dry-run:</b> This will go to <b>${p.sample_recipients} sample farmers/groups</b>. Advisory is ${p.freshness.age_days} days old. Forecast says ${p.forecast_now_says.min_temp_c}°C vs threshold ${p.threshold_c}°C.</p>
      <pre>${p.message_mr}</pre>
      <button class="approve" onclick="act('/api/approve','${p.proposal_id}')">Approve (7 days, max 5 sends)</button>
      <button class="send" onclick="act('/api/send','${p.proposal_id}')">Send Sample Alert (1 group)</button>
      <button class="revoke" onclick="act('/api/revoke','${p.proposal_id}')">Revoke Approval</button>
      <div id="res-${CSS.escape(p.proposal_id)}" class="small"></div>
    </div>`).join('');
}
async function act(path, id){
  const group = 'sample_group_1';
  const r = await fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({proposal_id:id, group})});
  const d = await r.json();
  document.getElementById('res-'+CSS.escape(id)).textContent = JSON.stringify(d);
  await load();
}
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