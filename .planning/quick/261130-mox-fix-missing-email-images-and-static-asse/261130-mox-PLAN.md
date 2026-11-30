---
phase: quick-261130-mox
plan: 01
type: execute
wave: 1
depends_on: []
files_modified:
  - custom_addons/pipeline_email_marketing/static/src/img/email/*
  - custom_addons/pipeline_email_marketing/models/mailing.py
  - custom_addons/pipeline_email_marketing/wizard/setup_wizard.py
  - custom_addons/pipeline_email_marketing/__manifest__.py
  - custom_addons/pipeline_email_marketing/tests/test_drip_core.py
autonomous: true
requirements: []
must_haves:
  truths:
    - "All 31 email image assets live under /pipeline_email_marketing/static/src/img/email/ so HTTP requests succeed instead of 404."
    - "Any template referencing /vhealth_email_marketing/static/src/img/email/ or matching /web/image/... filenames is automatically rewritten to /pipeline_email_marketing/static/src/img/email/."
    - "Gmail width/style rules apply to bundled images and stored templates are upgraded automatically."
---

<objective>
Restore missing static email image assets into `pipeline_email_marketing/static/src/img/email/`, rewrite legacy `/vhealth_email_marketing/static/src/img/email` and `/web/image/` URLs cleanly, and restore Gmail image sizing rules.
</objective>
