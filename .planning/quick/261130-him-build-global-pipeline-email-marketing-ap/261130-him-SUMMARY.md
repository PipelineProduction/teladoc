---
phase: quick-261130-him
plan: 01
type: execute
completed: "2026-11-30"
status: complete
commit: 664eb50
tags: [pipeline_email_marketing, single-app, google-sheets, client-a-compat]
---

# Quick Task 261130-him Summary: Single Global App `Pipeline Email marketing` with Client A Compatibility

## What Was Built

Consolidated `custom_addons/` to a **single brand-neutral Odoo app (`pipeline_email_marketing` / "Pipeline Email marketing")** (commits `02094fb` and `664eb50`) after removing `vhealth_email_marketing` and `client_custom_example` from `custom_addons/`:

1. **Single App in Odoo Apps (`custom_addons/pipeline_email_marketing`):**
   - Neutral `drip.*` models, `x_drip_*` contact fields, menus, and security groups with zero `vHealth` / `Aetna` / `Teladoc` / `x_studio_` labels in any UI views, manifest, data, or ACLs.
2. **Client A Compatibility & Migration Support (`Configuration -> Setup Preset & Legacy Migration`):**
   - [`DripSetupWizard`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/wizard/setup_wizard.py) supports both:
     - **Apply Configuration Preset:** Idempotently configures Live Contacts list rule, Registered Members list rule, Product/Cohort mappings & per-cohort list rules (with automatic cohort swapping via `sync_removals_on_import=True`), a 6-step Action Group workflow, and an optional Google Sheet Push rule.
     - **Migrate Legacy Database Records:** Safely inspects PostgreSQL `information_schema` and copies any legacy `x_studio_*` contact fields, `x_product_number`, and `x_google_sheet_registr` records if present.
   - [`imports.py`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/models/imports.py) and [`member_removal.py`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/wizard/member_removal.py) accept Client A's existing CSV column headers transparently alongside generic headers.
3. **Configurable Google Sheet Connections (Push, Pull & Bidirectional):**
   - **Configuration -> Google Sheet Connections** & **Google Sheet Sync Rules** ([`gsheet_connection.py`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/models/gsheet_connection.py)) supporting Service Account API v4 (`cryptography` JWT + `requests`) and Apps Script Webhook fallback, worksheet discovery, header auto-loading, and rule-based Pull targets (`upsert_contacts`, `eligibility_batch`, `registration_batch`).
4. **Immediate Send, Testing Interval & Catch-Up:**
   - Synchronous dispatch (`action_send_mail()` + `process_email_queue()`) for small/test campaigns (`<= 50` recipients or `custom_interval_minutes > 0`), **Process Due Campaigns** catch-up button, and `ValidationError` import fix.

## Verification

- Verified `custom_addons/` contains strictly `pipeline_email_marketing` (`19` `.py` files, `16` `.xml` files with `62` record IDs/menu links, `17` manifest data files, `48` ACL rows).
- Verified `UI_BRAND_PURITY_OK`: zero occurrences of `vhealth`, `vhelth`, `aetna`, `teladoc`, or `x_studio_` in `views/`, `data/`, `security/`, or `__manifest__.py`.
- Odoo `TransactionCase` suite in [`test_drip_core.py`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/tests/test_drip_core.py) not executed locally (no Odoo/PostgreSQL runtime in container).
