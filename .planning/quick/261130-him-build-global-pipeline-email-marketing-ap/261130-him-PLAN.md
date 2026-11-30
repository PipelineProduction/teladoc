---
phase: quick-261130-him
plan: 01
type: execute
wave: 1
depends_on: []
files_modified:
  - custom_addons/pipeline_email_marketing/__manifest__.py
  - custom_addons/pipeline_email_marketing/__init__.py
  - custom_addons/pipeline_email_marketing/models/__init__.py
  - custom_addons/pipeline_email_marketing/models/mailing_contact.py
  - custom_addons/pipeline_email_marketing/models/product_mapping.py
  - custom_addons/pipeline_email_marketing/models/list_rule.py
  - custom_addons/pipeline_email_marketing/models/gsheet_connection.py
  - custom_addons/pipeline_email_marketing/models/imports.py
  - custom_addons/pipeline_email_marketing/models/action_group.py
  - custom_addons/pipeline_email_marketing/models/action_group_schedule.py
  - custom_addons/pipeline_email_marketing/models/mailing.py
  - custom_addons/pipeline_email_marketing/models/mailing_list.py
  - custom_addons/pipeline_email_marketing/wizard/__init__.py
  - custom_addons/pipeline_email_marketing/wizard/schedule_action_group_wizard.py
  - custom_addons/pipeline_email_marketing/wizard/rebuild_mailing_lists_wizard.py
  - custom_addons/pipeline_email_marketing/wizard/member_removal.py
  - custom_addons/pipeline_email_marketing/security/security.xml
  - custom_addons/pipeline_email_marketing/security/ir.access.csv
  - custom_addons/pipeline_email_marketing/data/ir_cron.xml
  - custom_addons/pipeline_email_marketing/views/*.xml
  - custom_addons/pipeline_email_marketing/tests/test_drip_core.py
  - custom_addons/client_custom_example/*
autonomous: true
requirements: []
must_haves:
  truths:
    - "Global addon `pipeline_email_marketing` displays as 'Pipeline Email marketing' with zero vHealth, Aetna, Teladoc, or x_studio_ identifiers."
    - "All core workflows (Eligibility Import, Registration Import, Member Removal, Product/Cohort Mapping, Action Groups, Mailing List Rebuild) work out-of-the-box for any client via configurable rules."
    - "Configuration -> Google Sheet Connections allows connecting any Spreadsheet + Worksheet tab for Push, Pull (upsert contacts or import batch based on rule), or Bidirectional sync via Service Account API or Webhook fallback."
    - "Immediate small-batch dispatch, ValidationError import fix, and Process Due Campaigns catch-up button are included."
    - "Existing `vhealth_email_marketing` stays untouched so Client A's live DB is never disrupted."
---

<objective>
Create the brand-neutral global addon `pipeline_email_marketing` ("Pipeline Email marketing"), configurable Google Sheet connections (Service Account Push/Pull + Webhook fallback), data-driven Mailing List & Action Group exclusion rules, immediate Launch dispatch + due-campaign catch-up, and a reference `client_custom_example` addon demonstrating per-client inheritance.
</objective>
