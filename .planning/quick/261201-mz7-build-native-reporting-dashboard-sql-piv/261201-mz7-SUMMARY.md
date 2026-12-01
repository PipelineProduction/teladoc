---
quick_id: 261201-mz7
description: Build Phase 1 Native Reporting Dashboard, SQL Views, Pivot/Graph/List Reports, and Step Funnel inside pipeline_email_marketing
date: 2026-12-01
commit: d796f5e
module_version: 20.0.1.0.17
status: complete
---

# Quick Task 261201-mz7 Summary

## What Was Built
Integrated **Phase 1 Email Marketing Reporting** directly inside `custom_addons/pipeline_email_marketing` (v`20.0.1.0.17`) reading live Odoo database tables (`mailing.mailing`, `mailing.trace`, `link.tracker`, `mailing.subscription`, `mailing.contact`, `drip.action.group`, `drip.action.group.schedule`, `drip.action.group.schedule.line`) with zero changes to existing sending, template rendering, imports, or Google Sheets sync flows.

### Backend & SQL Analytics Models
- [`custom_addons/pipeline_email_marketing/models/reporting_trace_sql.py`](custom_addons/pipeline_email_marketing/models/reporting_trace_sql.py)
  - `drip.mailing.trace.report` (`_auto = False`): PostgreSQL view joining `mailing_trace`, `mailing_mailing`, `drip_action_group_schedule`, `drip_action_group_schedule_line`, and `mailing_contact` with segment fields (`cohort_group`, `language`, `is_registered`) and additive measures (`total_count`, `sent_count`, `opened_count`, `clicked_count`, `replied_count`, `bounced_count`, `canceled_count`, `error_count`, `engaged_count`, `unsubscribed_count`, `registered_count`).
  - `drip.step.funnel.report` (`_auto = False`): PostgreSQL view joining `drip_action_group_schedule_line`, `drip_action_group_schedule`, and aggregated `mailing_trace` metrics per step (`affected_count`, `sent_count`, `opened_count`, `clicked_count`, `bounced_count`).
- [`custom_addons/pipeline_email_marketing/models/reporting_dashboard.py`](custom_addons/pipeline_email_marketing/models/reporting_dashboard.py)
  - `drip.reporting.dashboard` (`models.AbstractModel`) exposing `get_filter_options()`, `get_dashboard_data(filters)`, `get_campaigns_page(filters, offset, limit, search)`, `get_recipients_page(filters, offset, limit, search)`, and `export_report_csv(filters, section, search)`.
  - Computes real-time KPIs, period-over-period comparisons (`N` vs `N-1`), monthly stacked trend, cohort & language engagement + app registration breakdowns, top 10 mailings, mailings in preparation, top link trackers, bounce/failure reasons, and Action Group Step Funnel metrics.

### OWL Dashboard UI, Views, Menus & Security
- [`custom_addons/pipeline_email_marketing/static/src/dashboard/dashboard.js`](custom_addons/pipeline_email_marketing/static/src/dashboard/dashboard.js)
- [`custom_addons/pipeline_email_marketing/static/src/dashboard/dashboard.xml`](custom_addons/pipeline_email_marketing/static/src/dashboard/dashboard.xml)
- [`custom_addons/pipeline_email_marketing/static/src/dashboard/dashboard.scss`](custom_addons/pipeline_email_marketing/static/src/dashboard/dashboard.scss)
  - Interactive OWL dashboard (`pipeline_email_marketing.reporting_dashboard`) with global filters (period presets, custom dates, Action Group, Schedule, Mailing List, UTM Campaign, Responsible, Cohort, Language, Status), 4 tabs (`Overview`, `Campaigns & Mailings`, `Action Group Funnel`, `Recipient Log & App Status`), 4 Chart.js charts, pagination, drill-through buttons, and UTF-8 CSV export.
- [`custom_addons/pipeline_email_marketing/views/reporting_views.xml`](custom_addons/pipeline_email_marketing/views/reporting_views.xml) & [`custom_addons/pipeline_email_marketing/views/menus.xml`](custom_addons/pipeline_email_marketing/views/menus.xml)
  - Added top-level **Reporting** category (`sequence="25"`) with `Reporting Dashboard`, `Delivery & Engagement Analysis` (Pivot/Graph/List), `Action Group Step Funnel` (Pivot/Graph/List), and `Link Clicks & Trackers`.
- [`custom_addons/pipeline_email_marketing/security/ir.access.csv`](custom_addons/pipeline_email_marketing/security/ir.access.csv)
  - Added read (`r`) ACL entries for `drip.mailing.trace.report` and `drip.step.funnel.report` across `group_drip_marketing_user`, `group_drip_marketing_manager`, and `mass_mailing.group_mass_mailing_user`.
- [`custom_addons/pipeline_email_marketing/__manifest__.py`](custom_addons/pipeline_email_marketing/__manifest__.py)
  - Added `"web"` to `depends`, registered `views/reporting_views.xml` and `web.assets_backend` assets, and bumped version to `20.0.1.0.17`.

### Tests & Verification
- Added `test_reporting_dashboard_real_data_and_sql_views` in [`custom_addons/pipeline_email_marketing/tests/test_drip_core.py`](custom_addons/pipeline_email_marketing/tests/test_drip_core.py).
- Verified locally: Python AST (`21` files), XML parsing (`19` files), manifest data (`19` entries) and `web.assets_backend` (`3` assets), CSV ACL structure (`54` rules), menu-to-action ID references, and `node --check` JS syntax on `dashboard.js`.
- Note: Odoo/PostgreSQL runtime is not installed in this local container, so `TransactionCase` suite and Odoo XML RelaxNG / live view rendering must be exercised on the target Odoo instance during `-u pipeline_email_marketing` upgrade.
