---
phase: quick-261130-ovh
plan: 01
type: execute
wave: 1
depends_on: []
files_modified:
  - custom_addons/pipeline_email_marketing/models/mailing_contact.py
  - custom_addons/pipeline_email_marketing/models/mailing.py
  - custom_addons/pipeline_email_marketing/wizard/setup_wizard.py
  - custom_addons/pipeline_email_marketing/tests/test_drip_core.py
  - custom_addons/pipeline_email_marketing/__manifest__.py
autonomous: true
must_haves:
  truths:
    - "Contacts with blank/NULL/legacy x_studio_aetna_language normalize to 'English' or 'Spanish' so template t-if/t-elif conditions match reliably."
    - "Odoo design-element templates (<style id='design-element'> between .o_layout and .o_mail_wrapper) convert to Gmail-safe 600px table layout."
    - "btn-primary CTAs receive inline color: #FFFFFF; when CSS variables are stripped."
---

# Quick Task 261130-ovh Plan: Fix Template QWeb Rendering & Layout Compatibility

## Diagnosis
1. **Why `#1` and `#2` rendered only the 2-paragraph Mental Wellbeing snippet (`mail-spam.png`)**:
   In `#1email.html` (and `#2`), 10 out of 11 conditional blocks use `<t t-if="object.x_studio_aetna_language == 'Spanish'">` + `<t t-elif="object.x_studio_aetna_language == 'English'">`, while ONLY the shared Mental Wellbeing paragraph uses `<t t-else="">`. When `x_studio_aetna_language` on existing contacts is `False`/`NULL` (e.g. after switching column names back from `x_drip_language` or blank import) or non-canonical, all `t-if` / `t-elif` blocks evaluate to False and only `<t t-else="">` renders identically across steps.
2. **Why `body_html` recovery check could miss partially stripped templates**:
   Checking `t-out=` alongside `t-if=` could consider `body_html` intact even if `t-if=` blocks were missing.
3. **Why `_convert_o_layout_sections_to_gmail_table` skipped `#1email.html`**:
   `open_wrapper_re` did not allow `<style id="design-element">...</style>` between `.o_layout` and `.o_mail_wrapper`.

## Tasks
1. Normalize & backfill `x_studio_aetna_language` in `mailing_contact.py` (`create`/`write`), `setup_wizard.py` (upgrade SQL backfill from `x_drip_language` / `NULL` -> `'English'`), and `mailing.py` (`_render_field` pre-render guard).
2. Tighten QWeb recovery in `setup_wizard.py` to check `t-if=` specifically.
3. Update `mailing.py` (`_convert_o_layout_sections_to_gmail_table` & `_harden_gmail_inline_styles`) to match `.o_layout` + `<style id="design-element">` wrappers and inline `color: #FFFFFF;` on `.btn-primary` links.
4. Add unit test coverage in `test_drip_core.py`, bump `__manifest__.py` to `20.0.1.0.12`, verify AST/XML/HTML conversion on `#1email.html`, commit changes & update `STATE.md`.
