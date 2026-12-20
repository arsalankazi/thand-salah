# ❄️ Thand Salah (ठंड सल्ला)

<div align="center">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/AWS-Lambda-FF9900?style=for-the-badge&logo=awslambda&logoColor=white" alt="AWS Lambda" />
  <img src="https://img.shields.io/badge/Amazon-DynamoDB-4053D6?style=for-the-badge&logo=amazondynamodb&logoColor=white" alt="DynamoDB" />
  <img src="https://img.shields.io/badge/Amazon-S3-569A31?style=for-the-badge&logo=amazons3&logoColor=white" alt="S3" />
  <img src="https://img.shields.io/badge/Amazon-SNS-DD344C?style=for-the-badge&logo=amazonsns&logoColor=white" alt="SNS" />
  <img src="https://img.shields.io/badge/Google-Gemini-4285F4?style=for-the-badge&logo=google&logoColor=white" alt="Google Gemini" />
  <img src="https://img.shields.io/badge/Open--Meteo-Forecast-00A1E4?style=for-the-badge&logo=cloud&logoColor=white" alt="Open-Meteo" />
</div>

A cold-weather assistant that turns official **MPKV Rahuri** farm advisory PDFs plus a **real Open-Meteo forecast** into short **Marathi alerts** for farmers and livestock keepers around **Shirpur (Dhule, Maharashtra)** — with a **grounded AI agent (Google Gemini), coordinator approval, scoped approval, idempotent sends, and an audit ledger**.

The system is **quiet by default**: it only speaks when weather thresholds cross risky levels, and every alert is traceable back to an official advisory with a source and date.

---

## 📖 Project Overview

Official agromet advisories are published as PDFs that farmers rarely see or understand. Farmers need a timely local-language signal **only when weather thresholds cross risky levels** (quiet by default), not daily noise.

Thand Salah bridges that gap with a serverless pipeline:

- **Ingest:** Automatically scrapes the MPKV AgroAdd page for the latest Dhule English & Marathi bulletins, downloads them in binary mode (`%PDF-` verified), and stores them in S3.
- **Extract:** Parses official MPKV Rahuri AMFU Dhule bulletins (English & Marathi) into structured advisory records, and saves the extracted official text for AI grounding.
- **Enrich:** Pulls a real forecast for Shirpur from Open-Meteo.
- **Decide:** Applies cold-weather thresholds (in code) to decide *whether* an alert is warranted.
- **Draft (grounded AI agent):** Uses **Google Gemini** with only the official bulletin text + forecast numbers as grounding context, plus code-side validation (source-sentence check + chemical-dose block) and a Marathi template fallback drafted from the official bulletin (not yet reviewed by a native Marathi speaker).
- **Approve:** Requires **coordinator (human) approval** through a clean bilingual (English/मराठी) coordinator page with scoped, expiring, revocable permissions.
- **Deliver:** Sends a short Marathi alert over SNS Email, idempotently, with a full audit trail.
- **Audit:** Every proposal, approval, send, block, and revoke is logged to an S3 ledger queryable via Athena.

---

## 🎯 Problem

> Official agromet advisories are published as PDFs that farmers rarely see or understand. Farmers need a timely local-language signal only when weather thresholds cross risky levels (quiet by default), not daily noise. Forwarding chemical/pesticide doses from PDFs is also risky.

---

## 🔍 Real vs Simulated

| Component | Status | Notes |
| :--- | :--- | :--- |
| MPKV Rahuri AMFU Dhule bulletins (English & Marathi) | **Real** | Auto-ingested + parsed in S3 |
| Open-Meteo forecast for Shirpur (~21.35N, 74.88E) | **Real** | Live API |
| Google Gemini grounded drafting (`gemini-3-flash-preview`) | **Real AI** | Only grounded in official bulletin text + forecast numbers; source-validated; dose patterns blocked (best effort) |
| Farmer groups / recipients (3 sample groups) | **Simulated** | Labelled everywhere |
| Coordinator identity | **Simulated** | Labelled everywhere |
| SNS email recipient | **Simulated** | Labelled everywhere |
| Fault-switch cold night scenario | **Simulated** | Explicitly marked `SIMULATED / FAULT SWITCH` |

Every simulated or sample record is labelled in the UI, in the alert, and in the ledger.

---

## 🧩 Three Roles Kept Separate

| Question | Source of truth |
| :--- | :--- |
| **WHAT to do?** | Official advisory PDF (with source + date) |
| **WHEN to alert?** | Open-Meteo forecast + thresholds in code |
| **WHO gets it?** | Simulated farmer-group profile |

This separation is deliberate: the advisory never invents weather, the forecast never invents advice, the AI only drafts language from official text (with validation + fallback), and the group profile never decides *when* to speak.

---

## 🌡️ Alert Types & Thresholds

The aphid condition (below 15°C) comes from the official bulletin's own sentence for Rabi Jowar. The 10°C and 7°C thresholds are demo values, not official advice. All thresholds are implemented in code.

| Alert type | Trigger threshold | Applies to |
| :--- | :--- | :--- |
| **Rabi Jowar aphid risk** | `< 15°C` | Rabi Jowar growers |
| **Livestock cold stress** | `< 10°C` | Livestock keepers |
| **Severe cold** | `< 7°C` | All groups |

> Thresholds are configurable. Values above reflect the current implementation.

---

## 🛡️ Trust & Safety

- **Quiet by default** — no alert unless a threshold is crossed.
- **"Advisory says X / Forecast says Y"** — when the two disagree, confidence is lowered, and the UI/alert says so explicitly.
- **Freshness banner** (green / yellow / red) derived from advisory age in code.
- **Coordinator (human) approval required** before any send.
- **Scoped approval** — 1 alert type, 1 district, 1 template, 7-day expiry, max 5 sends, one-tap revoke.
- **Idempotent sends** — key format `district#alert_type#date#group`.
- **Dose handling:** Doses are blocked by the prompt and a regex check (best effort), and the coordinator reads every message before it is sent. The alert points to the official bulletin / agri office instead.
- **Sample / simulated data labelled everywhere** — UI, alert body, and ledger.
- **Grounded AI agent (Google Gemini):** receives only the official bulletin text + forecast numbers, returns strict JSON with the exact source sentence; code validates that the source sentence exists in the official text and blocks chemical/pesticide dose patterns; any failure falls back to Marathi templates drafted from the official bulletin (not yet reviewed by a native Marathi speaker).
- **Coordinator UI language toggle** — full English / मराठी page switch so coordinators can review proposals in their preferred language.
- **Winter theme UI** — interactive snow caps and subtle snowfall animation; pointer-events disabled so buttons stay usable; action feedback shown via concise 8-second popups.
- **Delivery is coordinator-mediated (SNS Email in demo)** — no direct-to-farmer real personal numbers are used.
- **Validation honesty:** Validation checks that the source sentence exists in the bulletin; it cannot prove the Marathi wording is perfect, which is why a human approves.
- **No login on approval page (demo only).**

### How to read the advisory card

- **Bulletin min-temp forecast: 13–16°C** means: in the official bulletin's 5-day weather table, the minimum temperatures are 16, 14, 13, 14, 16°C — the lowest is 13°C and the highest is 16°C.
- **Forecast says (live)** shows the current Open-Meteo minimum for the specific date, compared against the code threshold (e.g., 13.5°C vs threshold 15°C).
- **Freshness** shows advisory age in days (color-coded green/yellow/red).

### Why WhatsApp / SMS are not enabled right now

- **SMS:** In India, automated/bulk SMS requires TRAI DLT registration (registered sender ID, approved template, consent). Without DLT registration, messages are blocked. This cannot be completed within a 2-day student hackathon window.
- **WhatsApp:** WhatsApp Business Cloud API requires Meta Business verification, a dedicated business phone number, and pre-approved message templates. It also requires handling real user opt-ins/numbers, which is why we chose not to use real personal numbers in this demo.
- **Current demo delivery:** SNS Email to the coordinator/sample recipient, plus the coordinator approval web page. In a real deployment, the coordinator/agri-dealer would forward the approved Marathi message to local WhatsApp groups or announce it locally.
- **Future:** Telegram bot (no registration needed) or WhatsApp Business API (after business verification) can be plugged into the same notifier layer without changing approval/ledger logic.

### Freshness Banner

| Banner | Meaning | Advisory age |
| :--- | :--- | :--- |
| 🟢 Green | Fresh | ≤ 2 days |
| 🟡 Yellow | Aging | 3–7 days |
| 🔴 Red | Stale | > 7 days |

---

## 🏗️ Architecture (Mumbai — `ap-south-1`)

```mermaid
%%{init: {'themeVariables': {'edgeLabelBackground': '#0d3c61', 'textColor': '#ffffff'}, 'flowchart': {'nodeSpacing': 40, 'rankSpacing': 40}}}%%
flowchart TD
    Z["MPKV AgroAdd Page (mpkv.ac.in/Home/AgroAdd)"] --> Y["Lambda: thand-salah-ingest"]
    Y --> X["S3: raw-pdfs/ (dhule_latest_en/mr.pdf)"]
    X --> B["Lambda: thand-salah-parse"]
    B --> C["S3: parsed-json/ + parsed-text/"]
    B --> D["DynamoDB: thand-salah-advisories"]

    E["Open-Meteo API"] --> F["Lambda: thand-salah-forecast"]
    F --> G["S3: forecast/latest.json"]

    D --> H["Lambda: thand-salah-rule"]
    G --> H
    C --> H
    H <--> GM["Google Gemini API (grounded drafting, source-validated)"]
    H --> I["S3: proposals/latest.json"]

    I --> J["Lambda: thand-salah-approval<br/>(Function URL HTML + API + EN/MR UI)"]
    J --> K["DynamoDB: thand-salah-approvals"]
    K --> L["SNS: thand-salah-alerts (Email)"]
    L --> M["DynamoDB: thand-salah-sends"]
    M --> N["S3: audit/ledger/"]
    N --> O["Athena: thand_salah_audit.ledger"]

    P["EventBridge Scheduler<br/>daily ingest + 6h forecast/rule"] --> Y
    P --> F
    P --> H

    classDef source fill:#4a2600,stroke:#ff9800,stroke-width:2px,color:#ffffff;
    classDef process fill:#0d3c61,stroke:#0288d1,stroke-width:2px,color:#ffffff;
    classDef storage fill:#0d2e13,stroke:#388e3c,stroke-width:2px,color:#ffffff;
    classDef external fill:#2a1a4a,stroke:#8e44ad,stroke-width:2px,color:#ffffff;

    class Z,E source;
    class Y,B,F,H,J process;
    class X,C,D,G,I,K,M,N,O storage;
    class P,L,GM external;
```

### AWS Resources

All resources are deployed in **`ap-south-1` (Mumbai)**.

#### S3 — single bucket, prefixes for everything

One bucket (`thand-salah-data-arsalan-2026`) holds all artifacts, separated by prefix:

| Prefix | Purpose | Written by |
| :--- | :--- | :--- |
| `raw-pdfs/` | Raw MPKV Rahuri advisory PDFs (manual + auto-ingested `dhule_latest_en.pdf`, `dhule_latest_mr.pdf`, `latest_sources.json`) | Manual upload / `thand-salah-ingest` |
| `parsed-json/` | Parsed advisory JSON | `thand-salah-parse` |
| `parsed-text/` | Extracted official bulletin text used as grounding context for Gemini | `thand-salah-parse` |
| `forecast/` | Open-Meteo forecast snapshot (`forecast/latest.json`) | `thand-salah-forecast` |
| `config/` | Marathi templates (`config/marathi_templates.json`), config | Manual upload |
| `proposals/` | Rule-engine alert proposals (`proposals/latest.json`) | `thand-salah-rule` |
| `audit/ledger/` | Approval/send/revoke/block audit events (queried by Athena) | `thand-salah-approval` |
| `audit/proposals/` | Rule-engine proposal snapshots | `thand-salah-rule` |

#### Lambda functions

| Function | Runtime | Memory | Timeout | Key env vars | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `thand-salah-ingest` | Python 3.12 | 128 MB | 60 s | `BUCKET_NAME`, `PARSE_FUNCTION` | Scrapes MPKV AgroAdd page, downloads latest Dhule English & Marathi PDFs (binary, `%PDF-` checked) to `raw-pdfs/dhule_latest_*.pdf`, writes `latest_sources.json`, invokes parse Lambda |
| `thand-salah-parse` | Python 3.12 | 128 MB | 30 s | `BUCKET_NAME` | Parse PDFs (uses `pdf-parser-deps` Lambda layer) → `parsed-json/` + `parsed-text/` + advisories table |
| `thand-salah-forecast` | Python 3.12 | 128 MB | 30 s | `BUCKET_NAME` | Fetch Open-Meteo for Shirpur → `forecast/latest.json` |
| `thand-salah-rule` | Python 3.12 | 128 MB | 60 s | `BUCKET_NAME`, `BULLETIN_KEY`, `GEMINI_API_KEY`, `GEMINI_MODEL` | Apply thresholds → call grounded Gemini agent (source-validated; dose-pattern blocked; template fallback) → `proposals/` |
| `thand-salah-approval` | Python 3.12 | 128 MB | 30 s | `BUCKET_NAME`, `TOPIC_ARN`, `BULLETIN_KEY` | Function URL (Auth: NONE, Invoke mode: BUFFERED) serving clean bilingual approval HTML + API; sends SNS idempotently |

#### Other resources

| Service | Resource | Purpose | Key configuration / notes |
| :--- | :--- | :--- | :--- |
| **DynamoDB** | `thand-salah-advisories` | Parsed advisories | On-demand; stores source, date, language, text |
| **DynamoDB** | `thand-salah-approvals` | Approval records & scopes | On-demand; expiry checked in application code; scope + revoke state |
| **DynamoDB** | `thand-salah-sends` | Send records (idempotency) | On-demand; PK = idempotency key; conditional writes prevent duplicates |
| **SNS** | `thand-salah-alerts` | Email topic for alerts | Email subscription for demo; only approval Lambda publishes |
| **EventBridge Scheduler** | `thand-salah-ingest-schedule` | Trigger `thand-salah-ingest` daily | `rate(1 days)` |
| **EventBridge Scheduler** | `thand-salah-forecast-schedule` | Trigger `thand-salah-forecast` every 6 hours | `rate(6 hours)` |
| **EventBridge Scheduler** | `thand-salah-rule-schedule` | Trigger `thand-salah-rule` every 6 hours | `rate(6 hours)` |
| **Athena** | Database `thand_salah_audit`, table `ledger` | Audit queries over S3 ledger | External table over `s3://thand-salah-data-arsalan-2026/audit/ledger/`; columns `event_time`, `event_type`, `details` (struct) |
| **Google Gemini API** | `gemini-3-flash-preview` (via `GEMINI_API_KEY`) | Grounded AI agent for advisory extraction + Marathi drafting | Source-sentence validation in code; chemical/pesticide dose-pattern regex block (best effort); Marathi templates drafted from the official bulletin (not yet reviewed by a native Marathi speaker) fallback on any failure |
| **Amazon Bedrock** | Nova Lite | Initially selected | New-account allowlisting pending (Error 400 Operation not allowed); not used in current demo (Gemini is active) |
| **IAM** | Per-Lambda execution roles | Lambda permissions | Each Lambda has its own execution role with an inline least-privilege policy scoped to the required S3 prefixes, DynamoDB tables, SNS publish |

> **Least privilege:** Each Lambda has its own execution role with an inline least-privilege policy. Avoid wildcard `s3:*`, `dynamodb:*`, or `sns:*` permissions. The approval Lambda is the only component allowed to publish to SNS. `GEMINI_API_KEY` is stored only in Lambda environment variables, never in code or the repo.

---

## 🔄 End-to-End Workflow

### Automatic Ingest

`thand-salah-ingest` runs daily via EventBridge Scheduler, scrapes `mpkv.ac.in/Home/AgroAdd`, finds the Dhule row, downloads the latest timestamped English & Marathi PDFs in binary mode (`%PDF-` checked), stores them under `raw-pdfs/`, and invokes `thand-salah-parse`.

### Alert Decision Flow

```mermaid
flowchart LR
    Z["MPKV AgroAdd Page"] --> Y["Ingest Lambda"] --> X["S3 raw-pdfs/"]
    X --> A["Advisory PDF"]
    A --> B["Parse -> parsed-json + parsed-text"]
    B --> C["Structured advisory + official text"]
    D["Open-Meteo"] --> E["Forecast"]
    C --> F["Threshold check (code)"]
    E --> F
    F -->|threshold crossed| G["Proposal + grounded Gemini draft"]
    G --> V["Code validation: source sentence + dose-pattern block"]
    V -->|pass| P["Proposal ready"]
    V -->|fail| FB["Template fallback"]
    FB --> P
    F -->|below threshold| H["Quiet — no alert"]
    P --> I["Coordinator approval (scoped)"]
    I -->|approved| J["Idempotent SNS send"]
    I -->|rejected / expired / revoked| H
    J --> K["Audit ledger -> Athena"]
```

### 🔁 Idempotent Sends

Every send carries an idempotency key:

```text
district#alert_type#date#group
```

If the key already exists in `thand-salah-sends`, the send is skipped. This makes repeated scheduler runs and accidental re-approvals safe.

### 🔐 Scoped Approval

Approval is intentionally narrow — a coordinator cannot blanket-authorise everything.

| Scope field | Limit |
| :--- | :--- |
| Alert type | 1 |
| District | 1 |
| Template | 1 |
| Expiry | 7 days |
| Max sends | 5 |
| Revoke | One-tap revoke |

---

## 🤖 Grounded AI Agent (Google Gemini)

How the AI drafting works inside `thand-salah-rule`:

1. `thand-salah-parse` saves the extracted official bulletin text to `parsed-text/<name>.txt`.
2. `thand-salah-rule` calls Gemini (`gemini-3-flash-preview`) with:
   - **system instruction:** use only the official advisory text + forecast numbers; never invent; never include chemical/pesticide doses; return JSON only;
   - **user context:** official text snippet + forecast numbers (date, `min_temp_c`, `alert_type`, `threshold_c`, `simulated`).
3. Gemini returns strict JSON:

```json
{
  "source_sentence": "<exact sentence copied from official text>",
  "marathi_message": "<short Marathi alert without chemical doses>",
  "grounded": true
}
```

4. **Code-side validation:**
   - `source_sentence` must exist in the official bulletin text (normalized token-overlap check);
   - `marathi_message` must not contain chemical/pesticide dose patterns (मिली, ग्रॅम, mg, ml, chemical names, etc.);
   - message must be non-trivial.

If validation passes → proposal uses Gemini's Marathi message and records `mode: grounded_ai_agent`.
If any step fails (API error, invalid JSON, grounding fail, dose detected) → falls back to Marathi templates drafted from the official bulletin (`config/marathi_templates.json`; not yet reviewed by a native Marathi speaker) and records `mode: template_fallback`.

Thresholds, dates, district, and freshness always come from code — never from the LLM.

Only public bulletin text and forecast numbers are sent to Gemini; no personal data.

---

## 🗄️ Data Model (DynamoDB)

| Table | Key idea | Holds |
| :--- | :--- | :--- |
| `thand-salah-advisories` | Advisory identity | Parsed advisory text, source, date, language |
| `thand-salah-approvals` | Approval identity | Scope, expiry, send count, revoke state |
| `thand-salah-sends` | Idempotency key | `district#alert_type#date#group`, send metadata |

---

## 📂 Project Structure

Flat repo layout — one file per Lambda plus shared helpers and fixtures:

```text
thand-salah/
│
├── lambda_function.py          # thand-salah-parse (also writes parsed-text/)
├── fetch_forecast.py           # thand-salah-forecast
├── rule_engine.py              # thand-salah-rule (thresholds + grounded Gemini agent + validation)
├── approval_app.py             # thand-salah-approval (clean bilingual HTML + API + winter snow UI + 8s popups)
├── ingest_bulletin.py          # thand-salah-ingest (auto MPKV PDF download + parse trigger)
│
├── parse_bulletin.py           # shared PDF parser helpers (multi-backend)
├── check_pdf.py                # PDF sanity-check utility
├── test_parse_bulletin.py      # parser tests
│
├── marathi_templates.json      # Marathi alert templates drafted from the official bulletin (not yet reviewed by a native Marathi speaker); mirrored to S3 config/
├── fixtures/
│   ├── dec_en.txt              # English bulletin fixture
│   └── dec_mr.txt              # Marathi bulletin fixture
│
├── README.md
├── LICENSE
└── .gitignore                  # Excludes .env, AWS creds, *.pdf, *.zip, *.whl, layer/, generated artifacts
```

---

## 🛠️ Technology Stack

| Technology | Purpose |
| :--- | :--- |
| AWS Lambda | Serverless compute for ingest / parse / forecast / rule / approval |
| Amazon S3 | Single bucket `thand-salah-data-arsalan-2026` with per-artifact prefixes |
| Amazon DynamoDB | Advisories, approvals, sends |
| Amazon SNS | Email delivery of alerts |
| Amazon EventBridge Scheduler | Daily ingest + two 6-hourly schedules (forecast + rule) |
| Amazon Athena | Audit queries over `thand_salah_audit.ledger` |
| Google Gemini (`gemini-3-flash-preview`) | Grounded AI agent for advisory extraction + Marathi drafting (source-validated, dose-pattern blocked, template fallback) |
| Amazon Bedrock (Nova Lite) | Attempted; new-account allowlisting pending; not used in current demo |
| Open-Meteo API | Real forecast for Shirpur |
| MPKV Rahuri AMFU Dhule | Official advisory source (English & Marathi) |

---

## 🚀 Setup

### Prerequisites

- AWS account (region: `ap-south-1`, Mumbai)
- AWS CLI configured with sufficient permissions
- Python 3.12 (matches Lambda runtime)
- An email address subscribed to the SNS topic for demo delivery
- Google Gemini API key (AI Studio) for grounded drafting

### Steps

**Clone the repo**

```bash
git clone https://github.com/arsalankazi/thand-salah.git
cd thand-salah
```

**Configure environment variables** (set in Lambda console; never commit keys)

```env
AWS_REGION=ap-south-1
BUCKET_NAME=thand-salah-data-arsalan-2026
BULLETIN_KEY=parsed-json/dhule_latest_mr.json
PARSE_FUNCTION=thand-salah-parse
TOPIC_ARN=<your-sns-topic-arn>
GEMINI_API_KEY=<your-gemini-api-key>
GEMINI_MODEL=gemini-3-flash-preview
```

| Var | Used by | Purpose |
| :--- | :--- | :--- |
| `BUCKET_NAME` | all five Lambdas | Single bucket holding every prefix |
| `BULLETIN_KEY` | `thand-salah-rule`, `thand-salah-approval` | S3 key of the parsed bulletin JSON used by rule/approval Lambdas (e.g., `parsed-json/dhule_latest_mr.json`) |
| `PARSE_FUNCTION` | `thand-salah-ingest` | Parse Lambda name invoked after PDF ingest |
| `TOPIC_ARN` | `thand-salah-approval` | SNS topic ARN for alert delivery |
| `GEMINI_API_KEY` | `thand-salah-rule` | Google Gemini API key for grounded drafting (store only in env vars) |
| `GEMINI_MODEL` | `thand-salah-rule` | Gemini model ID (e.g., `gemini-3-flash-preview`) |

**Provision AWS resources**

- One S3 bucket (`thand-salah-data-arsalan-2026`) with prefixes: `raw-pdfs/`, `parsed-json/`, `parsed-text/`, `forecast/`, `config/`, `proposals/`, `audit/ledger/`, `audit/proposals/`.
- Three DynamoDB tables: `thand-salah-advisories`, `thand-salah-approvals`, `thand-salah-sends`.
- SNS topic `thand-salah-alerts` with an email subscription.
- Three EventBridge Scheduler schedules:
  - `thand-salah-ingest-schedule`, `rate(1 days)`
  - `thand-salah-forecast-schedule`, `rate(6 hours)`
  - `thand-salah-rule-schedule`, `rate(6 hours)`
- Athena database `thand_salah_audit` and table `ledger` over `s3://thand-salah-data-arsalan-2026/audit/ledger/` (columns: `event_time`, `event_type`, `details` struct).
- Per-Lambda execution roles with inline least-privilege policies:
  - `thand-salah-parse` writes `parsed-json/*` and `parsed-text/*`;
  - `thand-salah-rule` reads `parsed-json/*`, `parsed-text/*`, `forecast/*`, `config/*`; writes `proposals/*`, `audit/*`; puts to `thand-salah-advisories`;
  - `thand-salah-ingest` writes `raw-pdfs/*` and invokes parse Lambda;
  - `thand-salah-approval` reads `proposals/*`, `forecast/*`, `parsed-json/*`; writes `audit/ledger/*`; accesses `thand-salah-approvals` and `thand-salah-sends`; publishes to SNS topic.

**Deploy the Lambdas**

- `thand-salah-ingest`
- `thand-salah-parse` — attach the `pdf-parser-deps` Lambda layer
- `thand-salah-forecast`
- `thand-salah-rule` — set `GEMINI_API_KEY` and `GEMINI_MODEL` (timeout 60 s)
- `thand-salah-approval` — enable Function URL (Auth: NONE, Invoke mode: BUFFERED)

**Upload config & bulletin**

- Upload `marathi_templates.json` to `s3://thand-salah-data-arsalan-2026/config/marathi_templates.json`.
- Run `thand-salah-ingest` once (or upload raw PDF to `raw-pdfs/` and trigger parse), then set `BULLETIN_KEY` to the parsed JSON key that parse produced.
- Simulated sample farmer groups / recipients (`sample_group_1`, three sample recipients, `coordinator_sample_1`) and the `SIMULATED / FAULT SWITCH` cold-night scenario are defined in code and labelled as sample.

**Trigger a run**

Either wait for the daily `thand-salah-ingest-schedule` and the 6-hourly `thand-salah-forecast-schedule` / `thand-salah-rule-schedule`, or invoke `thand-salah-ingest`, `thand-salah-forecast`, and `thand-salah-rule` manually.

**Approve and send**

Open the approval Function URL, review the proposal (advisory vs forecast, freshness, Marathi alert, dry-run preview), switch UI language if needed (English/मराठी), and approve. Confirm the SNS email. Use Send (idempotent) and Revoke as needed.

> **Note:** Bedrock Nova Lite was attempted first but new-account allowlisting was pending (Error 400 Operation not allowed). The grounded AI agent is therefore Google Gemini (`gemini-3-flash-preview`) with source-sentence validation, dose-pattern blocking (best effort), and template fallback. `GEMINI_API_KEY` is only set in Lambda environment variables and never committed.

---

## 🔍 Verification

### Check ingest output (S3 — `raw-pdfs/`)

Confirm `raw-pdfs/dhule_latest_en.pdf`, `raw-pdfs/dhule_latest_mr.pdf`, and `raw-pdfs/latest_sources.json` exist after a `thand-salah-ingest` run.

### Check grounding text (S3 — `parsed-text/`)

Confirm `parsed-text/dhule_latest_mr.txt` exists and contains Marathi official bulletin text after `thand-salah-parse` runs.

### Check grounded AI agent result (S3 — `proposals/latest.json`)

For a real proposal, check:

- `ai_agent.mode = grounded_ai_agent` (or `template_fallback` if fallback used)
- `ai_agent.provider = Google Gemini`, `ai_agent.model = configured Gemini model`
- `ai_agent.validation = source_sentence_in_official_text=true; chemical_dose_check=passed`
- `message_mr` contains a short Marathi alert with dose patterns blocked (best effort by prompt + regex) and human-reviewed before send

### Check the audit ledger (Athena)

Database: `thand_salah_audit` · Table: `ledger` · Location: `s3://thand-salah-data-arsalan-2026/audit/ledger/` · Columns: `event_time`, `event_type`, `details` (struct).

```sql
SELECT event_type, count(*) AS events
FROM thand_salah_audit.ledger
WHERE event_type IS NOT NULL AND event_type <> ''
GROUP BY event_type
ORDER BY events DESC;
```

### Check idempotency (DynamoDB — `thand-salah-sends`)

Look up the idempotency key pattern:

```text
district#alert_type#date#group
```

Re-running the same send should produce no new record and no duplicate email.

### Check approvals (DynamoDB — `thand-salah-approvals`)

Verify:

- Scope = 1 alert type / 1 district / 1 template
- Expiry ≤ 7 days
- Send count ≤ 5
- Revoke state honoured

### Check freshness banner

Open the approval UI and confirm the banner matches the advisory age (green / yellow / red). The UI shows labels in clean form: e.g., `Based on latest forecast` (or `SIMULATED / FAULT SWITCH`), `5 days old`, `Bulletin min-temp forecast: 13–16°C`, and `Coordinator's approval required`.

---

## ⚠️ Limitations & Honesty

- **Grounded AI uses Google Gemini, not Bedrock:** Bedrock Nova Lite was selected initially, but new-account allowlisting was pending (Error 400 Operation not allowed). Gemini (`gemini-3-flash-preview`) is integrated as a grounded agent; system prompt + JSON schema + code-side source-sentence validation + chemical-dose regex block (best effort) + Marathi templates drafted from the official bulletin (not yet reviewed by a native Marathi speaker) fallback. Free-tier API rate limits apply.
- **`GEMINI_API_KEY` security:** stored only in Lambda environment variables; never committed to the repo (`.gitignore` excludes `.env`).
- **No SMS right now:** Automated SMS in India requires TRAI DLT registration (sender ID + template approval). Cannot be completed in the hackathon window; SMS is intentionally excluded.
- **No WhatsApp right now:** WhatsApp Business Cloud API requires Meta Business verification, dedicated number, approved templates, and real opt-ins. Not used in demo to avoid real personal data and verification delays; SNS Email + coordinator approval page is the current channel.
- Farmer groups, recipients, coordinator identity, and the SNS email recipient are simulated and labelled as such.
- The fault-switch cold-night scenario is simulated and explicitly marked `SIMULATED / FAULT SWITCH`.
- Doses are blocked by the prompt and a regex check (best effort), and the coordinator reads every message before it is sent. The alert points to the official bulletin or agri office.
- Forecast is stored as JSON (`forecast/latest.json`); Parquet is a future improvement, not the current format.
- MPKV AgroAdd scraping depends on the page's current HTML table layout; if the page structure changes, the selector may need updating.
- Validation checks that the source sentence exists in the bulletin; it cannot prove the Marathi wording is perfect, which is why a human approves.
- The approval page has no login (demo only).
- This is a demonstration system — not a production agri-advisory service.

---

## 🎓 Learning Outcomes

- Designing a serverless ETL + decision pipeline on AWS.
- Parsing multilingual (English + Marathi) PDF advisories into structured data and preserving official text for grounding.
- Combining an official advisory with a live forecast without conflating them.
- Implementing threshold-driven, quiet-by-default alerting.
- Grounding an LLM (Gemini) with strict instructions, JSON schema, source-sentence validation, and dose-pattern blocking + template fallback.
- Building human-in-the-loop coordinator approval with scoped, expiring, revocable permissions.
- Enforcing idempotent sends with a composite key.
- Maintaining an audit ledger queryable via Athena.
- Being explicit about simulated vs real data and model allowlisting constraints.

---

## 🔮 Future Improvements

- Add Bedrock Nova Lite once allowlisting completes, as an alternative grounded drafting model.
- Add WhatsApp Business Cloud API (and/or Telegram bot) for coordinator-mediated delivery, after Meta business verification and approved templates.
- Add SMS via a DLT-registered Indian provider (sender ID + approved templates), once registration is complete.
- Store forecast as Parquet (currently JSON at `forecast/latest.json`) for cheaper Athena queries.
- CloudWatch log retention (14 days) and alarms on Lambda errors/throttles and SNS publish failures.
- Retry with exponential backoff on Open-Meteo, Gemini, and SNS calls.
- Multi-district support — currently scoped to Shirpur / Dhule.
- Farmer-group onboarding — replace simulated groups with a real opt-in flow.
- Marathi UI polish — review copy with local agri extension officers.
- Automated tests — unit tests for thresholds, idempotency, scoped approval, and AI validation.
- Infrastructure as Code — commit Terraform/SAM/CDK for one-command deploy.

---

## 👨‍💻 Author & Maintainer

<p align="left">
  <img src="https://github.com/arsalankazi.png" width="90" style="border-radius:50%;" alt="Arsalan Kazi" />
</p>

**Kazi Arsalan Ajaj Ahmed**
Data Engineer | Web Scraping & ETL | Serverless Pipelines

[![GitHub](https://img.shields.io/badge/GitHub-Profile-181717?style=flat&logo=github)](https://github.com/arsalankazi)
[![LinkedIn](https://img.shields.io/badge/LinkedIn-Connect-0A66C2?style=flat&logo=linkedin)](https://www.linkedin.com/in/arsalankazi/)
[![Email](https://img.shields.io/badge/Email-Contact-D14836?style=flat&logo=gmail)](mailto:kaziarsalan810@gmail.com)

---

## 🙏 Credits & AI Tools

- **Data:** MPKV Rahuri (AMFU Dhule) bulletins; Open-Meteo forecast & providers.
- **Tools used:** AWS Console, DeepSeek, Claude, Google Gemini API (runtime), VS Code.

---

## 🎯 Core Engineering Focus

- **Serverless Pipelines:** AWS Lambda, EventBridge Scheduler, S3, DynamoDB, SNS.
- **Decision Systems:** Threshold-driven alerting, quiet-by-default design, advisory-vs-forecast reconciliation.
- **Trust & Safety:** Human-in-the-loop coordinator approval, scoped permissions, idempotency, audit ledger, grounded AI with source validation and dose blocking.
- **Data Engineering:** Multilingual PDF parsing, structured storage, Athena-based audit queries.