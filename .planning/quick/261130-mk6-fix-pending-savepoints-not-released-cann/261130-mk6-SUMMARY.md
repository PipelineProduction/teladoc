---
phase: quick-261130-mk6
plan: 01
type: execute
completed: "2026-11-30"
status: complete
commit: cbff66c
tags: [pipeline_email_marketing, cron, savepoint, mass_mailing]
---

# Quick Task 261130-mk6 Summary: Fix Savepoint Commit Error in Action Group Cron

## Root Cause
- Cycle 1 ran directly from `action_start()` without a savepoint, so `mailing.action_send_mail(res_ids)` committed and delivered all 5 emails cleanly.
- Cycle 2+ ran via `_cron_process_scheduled_action_groups()`, which wrapped `campaign._run_next_step()` inside `with self.env.cr.savepoint():`. When Odoo's `mass_mailing` `action_send_mail()` tried to commit internally, it raised `Pending savepoints not released, cannot commit!`.

## Fix Applied
- Updated [`_cron_process_scheduled_action_groups()`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/models/action_group_schedule.py#L453-L484) to execute campaigns directly with explicit `cr.commit()` / `cr.rollback()` isolation in production (keeping `with self.env.cr.savepoint():` only in Odoo test mode).
- Bumped `pipeline_email_marketing` version to `20.0.1.0.8` and expanded [`test_action_group_custom_interval_and_catchup`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/tests/test_drip_core.py#L172-L216) to assert Cycle 2 synchronous dispatch succeeds without leaving `in_queue` or `"Sync failed"`.

## Verification
- Verified Python AST (`19` `.py` files), XML parsing (`17` `.xml` files), and manifest `v20.0.1.0.8` (`cbff66c`).
- Odoo `TransactionCase` tests in [`test_drip_core.py`](file:///home/elsner/Documents/pipeline/teladoc/custom_addons/pipeline_email_marketing/tests/test_drip_core.py) not executed locally (no Odoo/PostgreSQL runtime in container).
