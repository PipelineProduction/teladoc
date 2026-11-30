---
phase: quick-261130-ovh
plan: 01
type: execute
completed: "2026-11-30"
status: complete
commit: 9d666ec
tags: [qweb, language-normalization, gmail-layout, design-element, pipeline_email_marketing]
---

# Quick Task 261130-ovh Summary: Fix Template QWeb Language Matching & Design-Element Gmail Layout

## Root Cause Found (From `#1email.html`, `actiongroup-setting.png`, `schedual-action-group.png`)
1. **Strict `t-if == 'Spanish'` / `t-elif == 'English'` Failed When Contact Language Was Blank/NULL:**
   - In [`#1email.html`](file:///home/elsner/Downloads/%231email.html), 10 of 11 conditional sections use `<t t-if="object.x_studio_aetna_language == 'Spanish'">` + `<t t-elif="object.x_studio_aetna_language == 'English'">`, while only the shared Mental Wellbeing paragraph (`lines 984-1012`) uses `<t t-else="">`.
   - When `x_studio_aetna_language` on existing PostgreSQL contacts was `NULL`/`False` (e.g. after switching column names from `x_drip_language` back to `x_studio_aetna_language` or blank values), every `t-if`/`t-elif` block evaluated to False across all templates (`#1`, `#2`, etc.), leaving only the identical Mental Wellbeing `<t t-else="">` text seen in `mail-spam.png`.
2. **Gmail Layout Wrapper Skipped `#1email.html` Because of `<style id="design-element">`:**
   - `_convert_o_layout_sections_to_gmail_table()` in [`mailing.py`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/models/mailing.py) did not match `.o_layout` wrappers containing `<style id="design-element">...</style>` before `.o_mail_wrapper`, leaving `<section>` blocks and CSS variables (`var(--...)`) un-converted.

## Changes Made (`v20.0.1.0.12`, Commit `9d666ec`)
- **[mailing_contact.py](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/models/mailing_contact.py)**: Added `normalize_aetna_language()` and `create`/`write` normalization so `x_studio_aetna_language` is always `'English'` or `'Spanish'`.
- **[imports.py](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/models/imports.py)**: Reused `normalize_aetna_language` instead of duplicate helper.
- **[setup_wizard.py](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/wizard/setup_wizard.py)**: Backfilled `x_studio_aetna_language` on existing `mailing_contact` rows (from legacy `x_drip_language` if present, defaulting `NULL`/empty/non-canonical values to `'English'`/`'Spanish'`) during `_cleanup_orphaned_legacy_views()`, and tightened `body_html` recovery to check `t-if=` specifically.
- **[mailing.py](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/models/mailing.py)**: Added pre-render contact language normalization guard in `_render_field()`, updated `_convert_o_layout_sections_to_gmail_table()` to handle `<style id="design-element">...</style>`, and ensured `.btn-primary`/`.btn-fill-primary` links receive inline `color: #FFFFFF;`.
- **[test_drip_core.py](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/tests/test_drip_core.py)** & **[__manifest__.py](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/__manifest__.py)**: Added `test_design_element_layout_and_t_elif_language_fallback` and bumped version to `20.0.1.0.12`.

## Verification
- Verified Python AST (`19` `.py`), XML (`17` `.xml`), manifest `v20.0.1.0.12`, `normalize_aetna_language`, and `fix_odoo_email_html_for_gmail` on `/home/elsner/Downloads/#1email.html` (`design-element` removed, `vh-container` present, `<section>` removed, balanced tags, inline `color: #FFFFFF;`).
- Odoo `TransactionCase` tests in [test_drip_core.py](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/tests/test_drip_core.py) not executed locally (no Odoo runtime in container).
