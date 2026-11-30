---
phase: quick-261130-nr8
plan: 01
type: execute
completed: "2026-11-30"
status: complete
commit: 9cf6c11
tags: [deliverability, dmarc, spf, dkim, aws-ses, pipeline_email_marketing]
---

# Quick Task 261130-nr8 Summary: Diagnose Spam Placement & Add Action Group Sender Controls

## Root Cause Found (Live DNS + Sender Check)
1. **DMARC `p=quarantine` + Missing AWS SES SPF Alignment on `pipelinedigital.co.uk`:**
   - `_dmarc.pipelinedigital.co.uk` is configured as `v=DMARC1; p=quarantine; pct=100; rua=mailto:dmarc@pipelinedigital.co.uk` (which instructs Gmail/Outlook to quarantine **100%** of failing emails into Spam).
   - `pipelinedigital.co.uk` root SPF (`v=spf1 include:8973384.spf07.hubspotemail.net include:_spf.google.com include:spf.UK.exclaimer.net ~all`) does not include `amazonses.com`, and `_amazonses.pipelinedigital.co.uk` TXT is empty (only `bounce.pipelinedigital.co.uk` delegates to Stripe). Sending via Amazon SES SMTP without aligned Easy DKIM CNAMEs + Custom MAIL FROM on AWS SES triggers DMARC `quarantine` -> Spam.
2. **Sender Display Name / Brand Mismatch:**
   - Mailings fell back to `From="Production" <production@pipelinedigital.co.uk>` while body content displays `vHealth / Aetna International / Teladoc` branding and dev/trial links (`*.dev.skysize.io`).

## Changes Made
- Added `default_email_from` and `default_reply_to` fields on [`DripActionGroup`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/models/action_group.py#L35-L42) and [`action_group_views.xml`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/views/action_group_views.xml#L36-L42).
- Updated [`_create_and_send_mailing()`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/models/action_group_schedule.py#L272-L299) to prefer `action_group_id.default_email_from` and `action_group_id.default_reply_to`.
- Bumped `__manifest__.py` to `20.0.1.0.10` and added `test_action_group_default_sender_override` in [`test_drip_core.py`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/tests/test_drip_core.py#L412-L441).

## Verification
- Verified Python AST (`19` `.py` files), XML (`17` `.xml` files), and manifest `v20.0.1.0.10` (`9cf6c11`).
- Odoo `TransactionCase` tests in [`test_drip_core.py`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/tests/test_drip_core.py) not executed locally (no Odoo runtime in container).
