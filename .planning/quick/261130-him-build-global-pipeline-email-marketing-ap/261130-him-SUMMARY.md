---
phase: quick-261130-him
plan: 01
type: execute
completed: "2026-11-30"
status: complete
commit: 02094fb
tags: [pipeline_email_marketing, multi-client, google-sheets, action-groups]
---

# Quick Task 261130-him Summary: Global Pipeline Email marketing Core Addon & Configurable Google Sheets

## What Was Built

Created the brand-neutral global addon **`custom_addons/pipeline_email_marketing`** (`"Pipeline Email marketing"`) plus a reference extension addon **`custom_addons/client_custom_example`**, keeping `vhealth_email_marketing` untouched for Client A's live DB:

1. **Brand-Neutral Multi-Client Core (`pipeline_email_marketing`)**:
   - All models use neutral `drip.*` / `x_drip_*` identifiers (`drip.action.group`, `drip.action.group.step`, `drip.action.group.schedule`, `drip.mailing.list.rule`, `drip.product.mapping`, `drip.eligibility.import`, `drip.registration.import`, `drip.member.removal`, `drip.gsheet.*`) with zero `vHealth`, `AETNA`, `Teladoc`, or `x_studio_` strings.
   - Replaces the 69 `x_studio_*` contact fields with clean member automation fields (`x_drip_*`) and a generic `"Member Automation"` tab on `mailing.contact`.

2. **Configurable Google Sheet Connections (`Configuration -> Google Sheet Connections` & `Google Sheet Sync Rules`)**:
   - Supports **Google Service Account API v4** (pure-Python `cryptography` RS256 JWT + `requests`, no extra `pip` dependencies) and **Apps Script Webhook URL** fallback.
   - Lets any client connect any Spreadsheet URL/ID, click **Test Connection & Load Worksheets**, select any worksheet tab, **Load Headers from Sheet**, map columns to `mailing.contact` fields, and run **Push**, **Pull**, or **Bidirectional** sync manually or on cron.
   - Rule-based **Pull Target Behavior** (`pull_target_mode`): **Upsert Mailing Contacts Directly**, **Create Eligibility Import Batch**, or **Create Registration Import Batch** (configurable per rule).

3. **Data-Driven List Rebuild & Action Group Rules + Immediate Dispatch**:
   - **Mailing List Rules (`drip.mailing.list.rule`)** & **Rebuild Mailing Lists** wizard replace hardcoded list names/domains and preserve `mailing.subscription` opt-outs.
   - **Action Groups** support configurable `exclusion_domain` filters, `custom_interval_minutes` testing overrides, fixed `ValidationError` import, immediate synchronous dispatch via `action_send_mail()` + `process_email_queue()` for small/test batches (`<= 50` or `custom_interval_minutes > 0`), and a **Process Due Campaigns** catch-up button.

4. **Client Extension Blueprint (`client_custom_example`)**:
   - Shows how clients with unique requirements inherit `pipeline_email_marketing` models cleanly without modifying core.

## Verification

- Verified Python AST across `18` `.py` files in `pipeline_email_marketing` and `4` `.py` files in `client_custom_example`.
- Verified XML syntax (`15` XML files, `59` record IDs / menu parent+action references), manifest data paths (`16` entries), and `ir.access.csv`.
- Verified `BRAND_PURITY_OK`: zero occurrences of `vhealth`, `vhelth`, `aetna`, `teladoc`, or `x_studio_` in either new module.
- Wrote Odoo `TransactionCase` suite in `tests/test_drip_core.py` (not run in this container because no Odoo/PostgreSQL runtime is installed locally).
