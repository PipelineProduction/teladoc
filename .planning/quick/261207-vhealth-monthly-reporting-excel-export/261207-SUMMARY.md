---
quick_id: 261207-vhealth-monthly-reporting-excel-export
description: Implement vHealth Monthly Launch & Campaign Reporting, Robot-Click Filtering, Registration Attribution, Sub-Client Breakdown, and Client-Ready Excel Exports
date: 2026-12-07
module_version: 20.0.1.0.18
status: complete
---

# Quick Task 261207 Summary

## Summary of Changes
Implemented full SharpSpring-parity vHealth monthly reporting (Report 1: Launch Emails + Family Invites; Report 2: Campaigns + Targeted/Regional Audiences) inside `custom_addons/pipeline_email_marketing` (v`20.0.1.0.18`):

- **Campaign Classification & Upstream Ingestion:**
  - Added `report_category` (`launch`, `family_invite`, `seasonal_registered`, `seasonal_non_registered`, `targeted`, `other`) and `audience_tag` to `drip.action.group` and `mailing.mailing` (`drip_report_category`, `drip_audience_tag`) with propagation in `drip.action.group.schedule` and `setup_wizard.py`.
  - Mapped `x_studio_sub_client` (`Sub-Client`) and `x_studio_sub_group` (`Sub group`) in `DripEligibilityImport` and `DripRegistrationImport` ([`imports.py`](custom_addons/pipeline_email_marketing/models/imports.py)), and indexed reporting filter columns on `mailing.contact` ([`mailing_contact.py`](custom_addons/pipeline_email_marketing/models/mailing_contact.py)).
  - Added `drip.robot.click.rule` ([`reporting_robot_rule.py`](custom_addons/pipeline_email_marketing/models/reporting_robot_rule.py)) for configurable automated email/domain and non-CTA URL exclusions.

- **Reconciled SQL Views & Reporting Engine:**
  - Updated [`reporting_trace_sql.py`](custom_addons/pipeline_email_marketing/models/reporting_trace_sql.py) (`drip.mailing.trace.report`) and [`reporting_dashboard.py`](custom_addons/pipeline_email_marketing/models/reporting_dashboard.py) (`drip.reporting.dashboard`):
    - Automatic **±3s burst robot-click detection** on `link.tracker.click` + exclusion of bot-only opens.
    - Explicit separation of **Total Human Clicks** vs. **Unique Clickers** vs. **Unique Click Contacts** (preventing duplicate-click inflation).
    - **100% reconciled registration split** (`Clicked & Registered + Clicked & Non-Registered + Clicked & Unclassified == Unique Clickers`), plus configurable **0–7 day attribution window** using click & `x_studio_registration_date`.
    - **Hard vs. Soft Bounce** split, accurate mailing-scoped **Unsubscribes**, **CTOR**, **Sub-Client** & **Country** breakdowns, **Monthly (`YYYY-MM`)** filter preset, and **Audience Eligibility Reconciliation**.

- **Client-Ready Monthly `.xlsx` Export & Wizard:**
  - Added [`reporting_excel.py`](custom_addons/pipeline_email_marketing/models/reporting_excel.py) (`drip.reporting.excel`) using `xlsxwriter` to generate multi-tab `.xlsx` reports for **Report 1 (`Launch Emails`)** and **Report 2 (`Campaigns`)** (`Result`, `GroupDataHistory`, `SubClientBreakdown` / `CountryBreakdown` / `CohortBreakdown` / `LanguageBreakdown`, `ClicksOUTPUT`, `RobotClicksExcluded`, `ReportRaw`).
  - Added `drip.reporting.group.baseline` ([`reporting_group_baseline.py`](custom_addons/pipeline_email_marketing/models/reporting_group_baseline.py)) to store editable static `Total Eligible` & `Marketable Members` snapshots with automatic `No email addresses or duplicate email address used` counts/percentages, a Pie Chart on Dashboard + Report 2 `Result` sheet, and an append-only bottom-side update history table (`Reuse` creates a new timestamped snapshot).
  - Added [`monthly_report_wizard.py`](custom_addons/pipeline_email_marketing/wizard/monthly_report_wizard.py) (`drip.monthly.report.wizard`) and updated [`dashboard.js`](custom_addons/pipeline_email_marketing/static/src/dashboard/dashboard.js), [`dashboard.xml`](custom_addons/pipeline_email_marketing/static/src/dashboard/dashboard.xml), [`reporting_views.xml`](custom_addons/pipeline_email_marketing/views/reporting_views.xml), [`menus.xml`](custom_addons/pipeline_email_marketing/views/menus.xml), and [`ir.access.csv`](custom_addons/pipeline_email_marketing/security/ir.access.csv).

- **Verification:**
  - Added `test_vhealth_monthly_reporting_bot_filter_attribution_and_xlsx` and `test_static_group_baseline_history_and_campaigns_chart` in [`test_drip_core.py`](custom_addons/pipeline_email_marketing/tests/test_drip_core.py).
  - Verified Python AST (`25` files), XML parsing (`19` files), manifest data (`19` entries), CSV ACLs (`63` rules), XML menu-to-action references (`19` menu actions), OWL template guards, and JS syntax (`node --check` on `dashboard.js`). Live Odoo `TransactionCase` and `xlsxwriter` execution require upgrading `-u pipeline_email_marketing` on the target Odoo 20 server.
