# ❄️ Thand Salah (ठंड सलाह)

<div align="center">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/AWS-Lambda-FF9900?style=for-the-badge&logo=awslambda&logoColor=white" alt="AWS Lambda" />
  <img src="https://img.shields.io/badge/Amazon-DynamoDB-4053D6?style=for-the-badge&logo=amazondynamodb&logoColor=white" alt="DynamoDB" />
  <img src="https://img.shields.io/badge/Amazon-S3-569A31?style=for-the-badge&logo=amazons3&logoColor=white" alt="S3" />
  <img src="https://img.shields.io/badge/Amazon-SNS-DD344C?style=for-the-badge&logo=amazonsns&logoColor=white" alt="SNS" />
  <img src="https://img.shields.io/badge/Amazon-Bedrock-232F3E?style=for-the-badge&logo=amazonaws&logoColor=white" alt="Bedrock" />
  <img src="https://img.shields.io/badge/Open--Meteo-Forecast-00A1E4?style=for-the-badge&logo=cloud&logoColor=white" alt="Open-Meteo" />
</div>

A cold-weather assistant that turns official **MPKV Rahuri** farm advisory PDFs plus a **real Open-Meteo forecast** into short **Marathi alerts** for farmers and livestock keepers around **Shirpur (Dhule, Maharashtra)** — with **human approval, scoped approval, idempotent sends, and an audit ledger**.

The system is **quiet by default**: it only speaks when weather thresholds cross risky levels, and every alert is traceable back to an official advisory with a source and date.

---

## 📖 Project Overview

Official agromet advisories are published as PDFs that farmers rarely see or understand. Farmers need a timely local-language signal **only when weather thresholds cross risky levels** (quiet by default), not daily noise.

Thand Salah bridges that gap with a serverless pipeline:

- **Extract:** Parses official MPKV Rahuri AMFU Dhule bulletins (English & Marathi) into structured advisory records.
- **Enrich:** Pulls a real forecast for Shirpur from Open-Meteo.
- **Decide:** Applies cold-weather thresholds to decide *whether* an alert is warranted.
- **Approve:** Requires human approval (scoped, expiring, revocable) before any send.
- **Deliver:** Sends a short Marathi alert over SNS, idempotently, with a full audit trail.

---

## 🎯 Problem

> Official agromet advisories are published as PDFs that farmers rarely see or understand. Farmers need a timely local-language signal only when weather thresholds cross risky levels (quiet by default), not daily noise.

---

## 🔍 Real vs Simulated

| Component | Status | Notes |
| :--- | :--- | :--- |
| MPKV Rahuri AMFU Dhule bulletins (English & Marathi) | **Real** | Parsed in S3 |
| Open-Meteo forecast for Shirpur (~21.35N, 74.88E) | **Real** | Live API |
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

This separation is deliberate: the advisory never invents weather, the forecast never invents advice, and the group profile never decides *when* to speak.

---

## 🌡️ Alert Types & Thresholds

Thresholds live in code (not in the PDF), so alerting logic is auditable and testable.

| Alert type | Trigger threshold | Applies to |
| :--- | :--- | :--- |
| **Rabi Jowar aphid risk** | `< 15°C` | Rabi Jowar growers |
| **Livestock cold stress** | `< 10°C` | Livestock keepers |
| **Severe cold** | `< 7°C` | All groups |

> Thresholds are configurable. Values above reflect the current implementation.

---

## 🛡️ Trust & Safety

- **Quiet by default** — no alert unless a threshold is crossed.
- **"Advisory says X / Forecast now says Y"** — when the two disagree, confidence is lowered, and the alert says so explicitly.
- **Freshness banner** (green / yellow / red) derived from advisory age in code.
- **Human approval** required before any send.
- **Scoped approval** — 1 alert type, 1 district, 1 template, 7-day expiry, max 5 sends, one-tap revoke.
- **Idempotent sends** — key format `district#alert_type#date#group`.
- **No chemical / pesticide doses** in alerts; the alert points to the official bulletin / agri office instead.
- **Sample / simulated data labelled everywhere** — UI, alert body, and ledger.

### Freshness Banner

| Banner | Meaning | Advisory age |
| :--- | :--- | :--- |
| 🟢 Green | Fresh | Recent bulletin |
| 🟡 Yellow | Aging | Getting stale |
| 🔴 Red | Stale | Do not rely on it |

*(Exact cutoffs are defined in code and adjustable.)*

---

## 🏗️ Architecture (Mumbai — `ap-south-1`)

```mermaid
%%{init: {'themeVariables': {'edgeLabelBackground': '#0d3c61', 'textColor': '#ffffff'}, 'flowchart': {'nodeSpacing': 40, 'rankSpacing': 40}}}%%
flowchart TD
    A["MPKV Rahuri Advisory PDFs"] --> B["Lambda: thand-salah-parse"]
    B --> C["S3: parsed-json/"]
    B --> D["DynamoDB: thand-salah-advisories"]

    E["Open-Meteo API"] --> F["Lambda: thand-salah-forecast"]
    F --> G["S3: forecast/latest.json"]

    D --> H["Lambda: thand-salah-rule"]
    G --> H
    H --> I["S3: proposals/"]

    I --> J["Lambda: thand-salah-approval<br/>(Function URL HTML + API)"]
    J --> K["DynamoDB: thand-salah-approvals"]
    K --> L["SNS: thand-salah-alerts"]
    L --> M["DynamoDB: thand-salah-sends"]
    M --> N["S3: audit/ledger/"]
    N --> O["Athena: thand_salah_audit.ledger"]

    P["EventBridge Scheduler<br/>2 schedules, every 6h"] --> F
    P --> H

    classDef source fill:#4a2600,stroke:#ff9800,stroke-width:2px,color:#ffffff;
    classDef process fill:#0d3c61,stroke:#0288d1,stroke-width:2px,color:#ffffff;
    classDef storage fill:#0d2e13,stroke:#388e3c,stroke-width:2px,color:#ffffff;
    classDef external fill:#2a1a4a,stroke:#8e44ad,stroke-width:2px,color:#ffffff;

    class A,E source;
    class B,F,H,J process;
    class C,D,G,I,K,M,N,O storage;
    class P,L external;
```

### AWS Resources

All resources are deployed in **`ap-south-1` (Mumbai)**.

#### S3 — single bucket, prefixes for everything

One bucket (`thand-salah-data-arsalan-2026`) holds all artifacts, separated by prefix:

| Prefix | Purpose | Written by |
| :--- | :--- | :--- |
| `raw-pdfs/` | Raw MPKV Rahuri advisory PDFs | Manual upload |
| `parsed-json/` | Parsed advisory JSON | `thand-salah-parse` |
| `forecast/` | Open-Meteo forecast snapshot (`forecast/latest.json`) | `thand-salah-forecast` |
| `config/` | Marathi templates (`config/marathi_templates.json`), config | Manual upload |
| `proposals/` | Rule-engine alert proposals | `thand-salah-rule` |
| `audit/ledger/` | Audit ledger events (queried by Athena) | `thand-salah-approval` |

#### Lambda functions

| Function | Runtime | Memory | Timeout | Key env vars | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `thand-salah-parse` | Python 3.12 | 128 MB | 30 s | `BUCKET_NAME` | Parse PDFs (uses `pdf-parser-deps` Lambda layer) → `parsed-json/` + advisories table |
| `thand-salah-forecast` | Python 3.12 | 128 MB | 30 s | `BUCKET_NAME` | Fetch Open-Meteo for Shirpur → `forecast/latest.json` |
| `thand-salah-rule` | Python 3.12 | 128 MB | 30 s | `BUCKET_NAME`, `BULLETIN_KEY` | Apply thresholds → `proposals/` |
| `thand-salah-approval` | Python 3.12 | 128 MB | 30 s | `BUCKET_NAME`, `TOPIC_ARN`, `BULLETIN_KEY` | Function URL (Auth: NONE, Invoke mode: BUFFERED) serving approval HTML + API; sends SNS idempotently |

#### Other resources

| Service | Resource | Purpose | Key configuration / notes |
| :--- | :--- | :--- | :--- |
| **DynamoDB** | `thand-salah-advisories` | Parsed advisories | On-demand; stores source, date, language, text |
| **DynamoDB** | `thand-salah-approvals` | Approval records & scopes | On-demand; expiry checked in application code; scope + revoke state |
| **DynamoDB** | `thand-salah-sends` | Send records (idempotency) | On-demand; PK = idempotency key; conditional writes prevent duplicates |
| **SNS** | `thand-salah-alerts` | Email topic for alerts | Email subscription for demo; only approval Lambda publishes |
| **EventBridge Scheduler** | `thand-salah-forecast-schedule` | Trigger `thand-salah-forecast` every 6 hours | `rate(6 hours)` |
| **EventBridge Scheduler** | `thand-salah-rule-schedule` | Trigger `thand-salah-rule` every 6 hours | `rate(6 hours)` |
| **Athena** | Database `thand_salah_audit`, table `ledger` | Audit queries over S3 ledger | External table over `s3://thand-salah-data-arsalan-2026/audit/ledger/`; columns `event_time`, `event_type`, `details` (struct) |
| **Bedrock** | Amazon Nova Lite | Marathi alert generation | Selected model; new-account allowlisting pending; demo uses `config/marathi_templates.json` fallback |
| **IAM** | Per-Lambda execution roles | Lambda permissions | Each Lambda has its own execution role with an inline least-privilege policy scoped to the required S3 prefixes, DynamoDB tables, SNS publish, and Bedrock invoke only when enabled |

> **Least privilege:** Each Lambda has its own execution role with an inline least-privilege policy. Avoid wildcard `s3:*`, `dynamodb:*`, or `sns:*` permissions. The approval Lambda is the only component allowed to publish to SNS.

---

## 🔄 End-to-End Workflow

### Alert Decision Flow

```mermaid
flowchart LR
    A["Advisory PDF"] --> B["Parse"]
    B --> C["Structured advisory"]
    D["Open-Meteo"] --> E["Forecast"]
    C --> F["Threshold check"]
    E --> F
    F -->|threshold crossed| G["Proposal"]
    F -->|below threshold| H["Quiet — no alert"]
    G --> I["Human approval (scoped)"]
    I -->|approved| J["Idempotent SNS send"]
    I -->|rejected / expired| H
    J --> K["Audit ledger"]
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

## 🗄️ Data Model (DynamoDB)

| Table | Key idea | Holds |
| :--- | :--- | :--- |
| `thand-salah-advisories` | Advisory identity | Parsed advisory text, source, date, language |
| `thand-salah-approvals` | Approval identity | Scope, expiry, send count, revoke state |
| `thand-salah-sends` | Idempotency key | `district#alert_type#date#group`, send metadata |

*(Exact key schemas are defined in code; adjust the table above to match your IaC.)*

---

## 📂 Project Structure

Flat repo layout — one file per Lambda plus shared helpers and fixtures:

```text
thand-salah/
│
├── lambda_function.py          # thand-salah-parse
├── fetch_forecast.py           # thand-salah-forecast
├── rule_engine.py              # thand-salah-rule
├── approval_app.py             # thand-salah-approval (HTML + API)
│
├── parse_bulletin.py           # shared PDF parser helpers
├── check_pdf.py                # PDF sanity-check utility
├── test_parse_bulletin.py      # parser tests
│
├── marathi_templates.json      # Marathi alert templates (mirrored to S3 config/)
├── fixtures/
│   ├── dec_en.txt              # English bulletin fixture
│   └── dec_mr.txt              # Marathi bulletin fixture
│
├── README.md
├── LICENSE
└── .gitignore                  # Excludes .env, AWS creds, generated artifacts
```

---

## 🛠️ Technology Stack

| Technology | Purpose |
| :--- | :--- |
| AWS Lambda | Serverless compute for parse / forecast / rule / approval |
| Amazon S3 | Single bucket `thand-salah-data-arsalan-2026` with per-artifact prefixes |
| Amazon DynamoDB | Advisories, approvals, sends |
| Amazon SNS | Email delivery of alerts |
| Amazon EventBridge Scheduler | Two 6-hourly schedules (forecast + rule) |
| Amazon Athena | Audit queries over `thand_salah_audit.ledger` |
| Amazon Bedrock (Nova Lite) | Selected model — allowlisting pending; template fallback in use |
| Open-Meteo API | Real forecast for Shirpur |
| MPKV Rahuri AMFU Dhule | Official advisory source (English & Marathi) |

---

## 🚀 Setup

### Prerequisites

- AWS account (region: `ap-south-1`, Mumbai)
- AWS CLI configured with sufficient permissions
- Python 3.12 (matches Lambda runtime)
- An email address subscribed to the SNS topic for demo delivery

### Steps

**Clone the repo**

```bash
git clone https://github.com/arsalankazi/thand-salah.git
cd thand-salah
```

**Configure environment variables**

The Lambdas use a small, shared set of env vars (not 8 separate bucket vars):

```env
AWS_REGION=ap-south-1
BUCKET_NAME=thand-salah-data-arsalan-2026
BULLETIN_KEY=parsed-json/marathi dec 15.json
TOPIC_ARN=<your-sns-topic-arn>
```

| Var | Used by | Purpose |
| :--- | :--- | :--- |
| `BUCKET_NAME` | all four Lambdas | Single bucket holding every prefix |
| `BULLETIN_KEY` | `thand-salah-rule`, `thand-salah-approval` | S3 key of the parsed bulletin JSON used by rule/approval Lambdas |
| `TOPIC_ARN` | `thand-salah-approval` | SNS topic ARN for alert delivery |

**Provision AWS resources**

- One S3 bucket (`thand-salah-data-arsalan-2026`) with prefixes: `raw-pdfs/`, `parsed-json/`, `forecast/`, `config/`, `proposals/`, `audit/ledger/`.
- Three DynamoDB tables: `thand-salah-advisories`, `thand-salah-approvals`, `thand-salah-sends`.
- SNS topic `thand-salah-alerts` with an email subscription.
- Two EventBridge Scheduler schedules (`thand-salah-forecast-schedule`, `thand-salah-rule-schedule`), each `rate(6 hours)`.
- Athena database `thand_salah_audit` and table `ledger` over `s3://thand-salah-data-arsalan-2026/audit/ledger/` (columns: `event_time`, `event_type`, `details` struct).
- Per-Lambda execution roles with inline least-privilege policies.

**Deploy the Lambdas**

- `thand-salah-parse` — attach the `pdf-parser-deps` Lambda layer
- `thand-salah-forecast`
- `thand-salah-rule`
- `thand-salah-approval` — enable Function URL (Auth: NONE, Invoke mode: BUFFERED)

**Upload config & bulletin**

- Upload `marathi_templates.json` to `s3://thand-salah-data-arsalan-2026/config/marathi_templates.json`.
- Upload the raw bulletin PDF to `raw-pdfs/` and the parsed bulletin JSON to `parsed-json/`, then set `BULLETIN_KEY` to the parsed JSON key.
- Simulated sample farmer groups / recipients (`sample_group_1`, three sample recipients, `coordinator_sample_1`) and the `SIMULATED / FAULT SWITCH` cold-night scenario are defined in code and labelled as sample.

**Trigger a run**

Either wait for the 6-hourly EventBridge schedules, or invoke `thand-salah-forecast` and `thand-salah-rule` manually.

**Approve and send**

Open the approval Function URL, review the proposal (advisory vs forecast, freshness banner), and approve. Confirm the SNS email.

> **Note:** Bedrock Nova Lite is selected but new-account model allowlisting is pending; the demo uses the `config/marathi_templates.json` fallback. Once allowlisting completes, swap the template path for the Bedrock invocation.

---

## 🔍 Verification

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

Open the approval UI and confirm the banner matches the advisory age (green / yellow / red).

---

## ⚠️ Limitations & Honesty

- Bedrock Nova Lite is not yet active — new-account allowlisting pending; the demo uses the fixed official Marathi template fallback (`config/marathi_templates.json`).
- Farmer groups, recipients, coordinator identity, and the SNS email recipient are simulated and labelled as such.
- The fault-switch cold-night scenario is simulated and explicitly marked `SIMULATED / FAULT SWITCH`.
- Alerts do not contain chemical or pesticide doses; they point to the official bulletin or agri office.
- Forecast is stored as JSON (`forecast/latest.json`); Parquet is a future improvement, not the current format.
- This is a demonstration system — not a production agri-advisory service.

---

## 🎓 Learning Outcomes

- Designing a serverless ETL + decision pipeline on AWS.
- Parsing multilingual (English + Marathi) PDF advisories into structured data.
- Combining an official advisory with a live forecast without conflating them.
- Implementing threshold-driven, quiet-by-default alerting.
- Building human-in-the-loop approval with scoped, expiring, revocable permissions.
- Enforcing idempotent sends with a composite key.
- Maintaining an audit ledger queryable via Athena.
- Being explicit about simulated vs real data and model allowlisting constraints.

---

## 🔮 Future Improvements

- Activate Bedrock Nova Lite once allowlisting completes; move from fixed template to generated Marathi alerts with citation of the source advisory.
- Store forecast as Parquet (currently JSON at `forecast/latest.json`) for cheaper Athena queries.
- CloudWatch log retention (14 days) and alarms on Lambda errors/throttles and SNS publish failures.
- Retry with exponential backoff on Open-Meteo and SNS calls.
- Multi-district support — currently scoped to Shirpur / Dhule.
- Farmer-group onboarding — replace simulated groups with a real opt-in flow.
- Marathi UI polish — review copy with local agri extension officers.
- Automated tests — unit tests for thresholds, idempotency, and scoped approval.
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
- **AI tools used:** DeepSeek, Claude, AWS Console / VS Code.

---

## 🎯 Core Engineering Focus

- **Serverless Pipelines:** AWS Lambda, EventBridge Scheduler, S3, DynamoDB, SNS.
- **Decision Systems:** Threshold-driven alerting, quiet-by-default design, advisory-vs-forecast reconciliation.
- **Trust & Safety:** Human-in-the-loop approval, scoped permissions, idempotency, audit ledger.
- **Data Engineering:** Multilingual PDF parsing, structured storage, Athena-based audit queries.