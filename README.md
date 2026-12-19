# ❄️ Thand Salah (ठंड सलाह)

A cold-weather assistant that turns official MPKV Rahuri farm advisory PDFs plus a real Open-Meteo forecast into short Marathi alerts for farmers and livestock keepers around Shirpur (Dhule, Maharashtra) — with human approval, scoped approval, idempotent sends, and an audit ledger.

## Problem
Official agromet advisories are published as PDFs that farmers rarely see or understand. Farmers need a timely local-language signal only when weather thresholds cross risky levels (quiet by default), not daily noise.

## Real vs simulated
- **Real:** MPKV Rahuri AMFU Dhule bulletins (English & Marathi, parsed in S3), Open-Meteo forecast for Shirpur (~21.35N, 74.88E).
- **Simulated/sample:** farmer groups, recipients (3 sample groups), coordinator identity, SNS email recipient. Fault-switch cold night is clearly labelled `SIMULATED / FAULT SWITCH`.

## Three roles kept separate
| Question | Source |
|---|---|
| WHAT to do? | Official advisory PDF (with source + date) |
| WHEN to alert? | Open-Meteo forecast + thresholds in code (<15°C Rabi Jowar aphid risk, <10°C livestock, <7°C severe) |
| WHO gets it? | Simulated farmer-group profile |

## Trust & safety
- Quiet by default.
- "Advisory says X / Forecast now says Y"; disagreement lowers confidence.
- Freshness banner (green/yellow/red) from advisory age in code.
- Human approval before any send.
- Scoped approval: 1 alert type, 1 district, 1 template, 7-day expiry, max 5 sends, one-tap revoke.
- Idempotent sends: `district#alert_type#date#group`.
- No chemical/pesticide doses in alerts; point to official bulletin/agri office.
- Sample/simulated data labelled everywhere.

## AWS Architecture (Mumbai ap-south-1)
- S3: raw PDFs, parsed JSON, forecast, config, proposals, audit ledger
- Lambda: `thand-salah-parse`, `thand-salah-forecast`, `thand-salah-rule`, `thand-salah-approval` (Function URL HTML + API)
- DynamoDB: `thand-salah-advisories`, `thand-salah-approvals`, `thand-salah-sends`
- SNS: email topic `thand-salah-alerts`
- EventBridge Scheduler: every 6h forecast + rule
- Athena: audit queries over S3 ledger
- Bedrock: Amazon Nova Lite selected; new-account model allowlisting pending, so demo uses fixed official Marathi template fallback.

## Credits & AI tools
- Data: MPKV Rahuri (AMFU Dhule) bulletins; Open-Meteo forecast & providers.
- AI tools used: DeepSeek, Claude, AWS Console/VS Code.