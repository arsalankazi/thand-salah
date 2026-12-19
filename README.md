# ❄️ Thand Salah (ठंड सलाह)

<div align="center">
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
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
    B --> C["S3: parsed JSON"]
    B --> D["DynamoDB: thand-salah-advisories"]

    E["Open-Meteo API"] --> F["Lambda: thand-salah-forecast"]
    F --> G["S3: forecast"]

    D --> H["Lambda: thand-salah-rule"]
    G --> H
    H --> I["S3: proposals"]

    I --> J["Lambda: thand-salah-approval<br/>(Function URL HTML + API)"]
    J --> K["DynamoDB: thand-salah-approvals"]
    K --> L["SNS: thand-salah-alerts"]
    L --> M["DynamoDB: thand-salah-sends"]
    M --> N["S3: audit ledger"]
    N --> O["Athena: audit queries"]

    P["EventBridge Scheduler<br/>every 6h"] --> F
    P --> H

    classDef source fill:#4a2600,stroke:#ff9800,stroke-width:2px,color:#ffffff;
    classDef process fill:#0d3c61,stroke:#0288d1,stroke-width:2px,color:#ffffff;
    classDef storage fill:#0d2e13,stroke:#388e3c,stroke-width:2px,color:#ffffff;
    classDef external fill:#2a1a4a,stroke:#8e44ad,stroke-width:2px,color:#ffffff;

    class A,E source;
    class B,F,H,J process;
    class C,D,G,I,K,M,N,O storage;
    class P,L external;