---
phase: quick-261130-mox
plan: 01
type: execute
completed: "2026-11-30"
status: complete
commit: 6c90393
tags: [pipeline_email_marketing, email-images, gmail, static-assets]
---

# Quick Task 261130-mox Summary: Restore Bundled Email Images & Rewrite Static URLs

## Root Cause
- When `vhealth_email_marketing` was consolidated into `pipeline_email_marketing`, email templates referencing `/vhealth_email_marketing/static/src/img/email/...` (such as hero banners and instructions images) returned `404` because the image assets were no longer served under the module's static folder.

## Changes Made
1. **Static Image Assets Bundled ([static/src/img/email/](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/static/src/img/email)):**
   - Restored all `31` email image assets under `pipeline_email_marketing/static/src/img/email/`.
2. **Automatic URL Rewrite & Gmail Sizing ([models/mailing.py](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/models/mailing.py)):**
   - Added [`rewrite_email_image_urls()`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/models/mailing.py#L71-L86) to map `/vhealth_email_marketing/static/src/img/email/...` and matching `/web/image/...` filenames to `/pipeline_email_marketing/static/src/img/email/...` automatically in `_render_field()`, `fix_odoo_email_html_for_gmail()`, and `action_fix_gmail_layout()`.
   - Restored `_IMAGE_WIDTH_RULES` inside `_harden_gmail_inline_styles()` (`600px` banners, `274px` instruction steps, `260px` video GIF, `250px` CTA button, `165px` badges, `120px` app tile, `200px` logos).
   - Updated [`_cleanup_orphaned_legacy_views()`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/wizard/setup_wizard.py#L438-L453) to rewrite stored templates on upgrade.
3. **Version & Tests:**
   - Bumped `pipeline_email_marketing` to `20.0.1.0.9` and added `test_email_image_url_rewrite_and_width_rules` in [`test_drip_core.py`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/tests/test_drip_core.py#L393-L410).

## Verification
- Verified Python AST (`19` `.py` files), XML (`17` `.xml` files), `31` image files with `0` missing targets from `BUNDLED_IMAGE_FILENAME_MAP`, and manifest `v20.0.1.0.9` (`6c90393`).
- Odoo `TransactionCase` tests in [`test_drip_core.py`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/tests/test_drip_core.py) not executed locally (no Odoo runtime in container).
