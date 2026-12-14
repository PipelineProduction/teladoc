import logging
import threading
from datetime import timedelta
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from .imports import _get_or_create_list

_logger = logging.getLogger(__name__)

STATE_SELECTION = [
    ("draft", "Draft"),
    ("running", "Running"),
    ("completed", "Completed"),
    ("cancelled", "Cancelled"),
]


class DripActionGroupSchedule(models.Model):
    _name = "drip.action.group.schedule"
    _description = "Scheduled Action Group Campaign"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "create_date desc, id desc"

    name = fields.Char(string="Campaign Name", compute="_compute_name", store=True, readonly=False)
    mailing_list_id = fields.Many2one("mailing.list", string="Mailing List", required=True, ondelete="cascade", tracking=True)
    action_group_id = fields.Many2one("drip.action.group", string="Action Group", required=True, ondelete="restrict", tracking=True)
    exclude_registered = fields.Boolean(string="Apply Exclusion Filter", related="action_group_id.exclude_registered", store=True)
    state = fields.Selection(STATE_SELECTION, string="Status", default="draft", required=True, tracking=True)

    schedule_type = fields.Selection(
        [("now", "As Soon as Possible"), ("scheduled", "Schedule for later")],
        string="Schedule Timing",
        default="now",
        required=True,
    )
    scheduled_datetime = fields.Datetime(string="Scheduled Start Date/Time", default=fields.Datetime.now)
    custom_interval_minutes = fields.Integer(
        string="Custom Delay Between Steps (Minutes)",
        default=0,
        tracking=True,
        help="Optional testing override: when > 0, waits this many minutes between non-immediate steps instead of the Action Group's Wait Days/Minutes.",
    )
    next_execution_date = fields.Datetime(string="Next Scheduled Step", index=True, tracking=True)

    current_step = fields.Integer(string="Current Cycle", default=0, tracking=True)
    last_step_id = fields.Many2one("drip.action.group.step", string="Last Executed Step", readonly=True, ondelete="set null")
    step_status_description = fields.Char(string="Step Status", compute="_compute_step_status_description")

    execution_line_ids = fields.One2many("drip.action.group.schedule.line", "schedule_id", string="Executed Steps", readonly=True)
    total_contacts_count = fields.Integer(string="Total Contacts", compute="_compute_contact_counts")
    active_contacts_count = fields.Integer(string="Eligible Recipients", compute="_compute_contact_counts")
    excluded_contacts_count = fields.Integer(string="Excluded Recipients", compute="_compute_contact_counts")
    execution_log = fields.Text(string="Execution History", readonly=True)

    @api.depends("action_group_id", "action_group_id.name", "mailing_list_id", "mailing_list_id.name")
    def _compute_name(self):
        for rec in self:
            label = rec.action_group_id.name if rec.action_group_id else _("Action Group")
            list_name = rec.mailing_list_id.name or _("New List")
            rec.name = f"{label} - {list_name}"

    @api.depends("mailing_list_id", "mailing_list_id.contact_ids", "action_group_id", "action_group_id.exclude_registered", "action_group_id.exclusion_domain")
    def _compute_contact_counts(self):
        Contact = self.env["mailing.contact"].sudo()
        for rec in self:
            if not rec.mailing_list_id:
                rec.total_contacts_count = 0
                rec.active_contacts_count = 0
                rec.excluded_contacts_count = 0
                continue
            total = Contact.search_count([("list_ids", "in", [rec.mailing_list_id.id])])
            eligible = Contact.search_count(rec._get_recipient_domain())
            rec.total_contacts_count = total
            rec.active_contacts_count = eligible
            rec.excluded_contacts_count = max(total - eligible, 0)

    @api.depends("current_step", "state", "next_execution_date", "last_step_id", "last_step_id.name")
    def _compute_step_status_description(self):
        for rec in self:
            if rec.state == "completed":
                rec.step_status_description = _("Campaign Completed")
            elif rec.state == "cancelled":
                rec.step_status_description = _("Campaign Cancelled")
            elif rec.current_step == 0:
                desc = _("Not Started")
                rec.step_status_description = f"{desc} | Next step due: {rec.next_execution_date}" if rec.next_execution_date else desc
            else:
                label = rec.last_step_id.name if rec.last_step_id else _("Step %d") % rec.current_step
                desc = _("Cycle %d Done (%s)") % (rec.current_step, label)
                rec.step_status_description = f"{desc} | Next step due: {rec.next_execution_date}" if rec.next_execution_date else desc

    @api.constrains("custom_interval_minutes")
    def _check_custom_interval_minutes(self):
        for rec in self:
            if rec.custom_interval_minutes < 0:
                raise ValidationError(_("Custom Delay Between Steps (Minutes) cannot be negative."))

    def _log(self, message):
        now_str = fields.Datetime.now().strftime("%Y-%m-%d %H:%M:%S UTC")
        entry = f"[{now_str}] {message}\n"
        for rec in self:
            rec.write({"execution_log": (rec.execution_log or "") + entry})

    def _get_recipient_domain(self):
        self.ensure_one()
        domain = [("list_ids", "in", [self.mailing_list_id.id])]
        if self.action_group_id:
            domain.extend(self.action_group_id._get_exclusion_domain())
            excluded_ids = self.action_group_id._get_excluded_contact_ids()
            if excluded_ids:
                domain.append(("id", "not in", excluded_ids))
        return domain

    def _get_target_contacts(self):
        self.ensure_one()
        return self.env["mailing.contact"].sudo().search(self._get_recipient_domain())

    def _step_wait_delta(self, step):
        has_delay = bool(step and (step.delay_days > 0 or step.delay_minutes > 0))
        if not has_delay:
            return None
        if self.custom_interval_minutes > 0:
            return timedelta(minutes=self.custom_interval_minutes)
        return timedelta(days=step.delay_days, minutes=step.delay_minutes)

    def action_start(self):
        for rec in self:
            if not rec.action_group_id.step_ids:
                raise UserError(_("Action Group '%s' has no steps configured.") % rec.action_group_id.name)
            now = fields.Datetime.now()
            if rec.schedule_type == "now" or not rec.scheduled_datetime or rec.scheduled_datetime <= now:
                rec.write({"state": "running"})
                rec._log(_("Campaign started immediately."))
                rec._run_next_step()
            else:
                rec.write({"state": "running", "next_execution_date": rec.scheduled_datetime})
                rec._log(_("Campaign scheduled. Step 1 will execute on %s.") % rec.scheduled_datetime)
        return True

    def action_run_step_now(self):
        for rec in self:
            if rec.state != "running":
                raise UserError(_("Campaign must be in 'Running' state to execute steps."))
            rec._log(_("Manual step trigger initiated by user."))
            rec._run_next_step()
        return True

    def action_cancel(self):
        for rec in self:
            rec.write({"state": "cancelled", "next_execution_date": False})
            rec._log(_("Campaign cancelled by user."))
        return True

    def action_resume(self):
        for rec in self:
            if rec.state == "cancelled":
                wait_delta = rec._step_wait_delta(rec.last_step_id)
                if wait_delta is None:
                    wait_delta = timedelta(minutes=rec.custom_interval_minutes) if rec.custom_interval_minutes > 0 else timedelta(days=7)
                rec.write({"state": "running", "next_execution_date": fields.Datetime.now() + wait_delta})
                rec._log(_("Campaign resumed."))
        return True

    def _is_in_test_mode(self):
        cr = self.env.cr
        commit_fn = getattr(cr, "commit", None)
        if getattr(commit_fn, "__name__", "") == "forbidden" or cr.__class__.__name__ == "TestCursor":
            return True
        try:
            from odoo.tools import config
            if config.get("test_enable"):
                return True
        except Exception:
            pass
        return bool(
            (hasattr(self.env.registry, "in_test_mode") and self.env.registry.in_test_mode())
            or getattr(threading.current_thread(), "testing", False)
        )

    def _recover_aborted_transaction(self):
        """Recover PostgreSQL cursor if an exception inside non-savepoint code aborted the transaction."""
        if self._is_in_test_mode():
            return False
        try:
            import psycopg2.extensions
            cnx = getattr(self.env.cr, "_cnx", None)
            if cnx and cnx.get_transaction_status() == psycopg2.extensions.TRANSACTION_STATUS_INERROR:
                self.env.cr.rollback()
                return True
        except Exception:
            pass
        return False

    def _dispatch_mailing_sync(self, mailing):
        """Synchronously execute a mailing, force-send outgoing mail.mail rows, and return diagnostic summary."""
        mailing = mailing.sudo()
        Mail = self.env["mail.mail"].sudo()
        res_ids = mailing._get_remaining_recipients() if hasattr(mailing, "_get_remaining_recipients") else self._get_target_contacts().ids
        if not res_ids:
            mailing.write({"state": "done", "sent_date": fields.Datetime.now()})
            return _("0 remaining recipients after mass_mailing opt-out/blacklist filters")

        try:
            mailing.action_send_mail(res_ids)
        except TypeError:
            mailing.action_send_mail()

        mails = Mail.search([("mailing_id", "=", mailing.id)])
        outgoing = mails.filtered(lambda m: m.state == "outgoing")
        if outgoing:
            try:
                outgoing.send(raise_exception=False)
            except TypeError:
                outgoing.send()
            except Exception as send_exc:
                _logger.warning("Direct mail.mail.send() warning for mailing %s: %s", mailing.id, send_exc)
                self._recover_aborted_transaction()
                if not mailing.exists():
                    return _("Send aborted; transaction recovered cleanly")

        remaining = mailing._get_remaining_recipients() if hasattr(mailing, "_get_remaining_recipients") else []
        if not remaining and mailing.state in ("draft", "in_queue", "sending"):
            mailing.write({"state": "done", "sent_date": fields.Datetime.now()})

        mails = Mail.search([("mailing_id", "=", mailing.id)])
        sent_cnt = len(mails.filtered(lambda m: m.state == "sent"))
        out_cnt = len(mails.filtered(lambda m: m.state == "outgoing"))
        err_mails = mails.filtered(lambda m: m.state in ("exception", "cancel"))
        err_cnt = len(err_mails)
        first_err = next((m.failure_reason for m in err_mails if m.failure_reason), "")
        srv_label = mailing.mail_server_id.name if mailing.mail_server_id else (
            self.env["ir.mail_server"].sudo().search([("active", "=", True)], order="sequence", limit=1).name or "NONE"
        )
        summary = _("Sync targets=%d | State=%s | Mail(sent=%d, out=%d, err=%d) | From=%s | Server=%s") % (
            len(res_ids), mailing.state, sent_cnt, out_cnt, err_cnt, mailing.email_from or "", srv_label
        )
        if first_err:
            summary += _(" | Error: %s") % first_err[:200]
        return summary

    def action_process_due_campaigns(self):
        """Manual catch-up action for overdue running campaigns and queued drip mailings."""
        processed = self._cron_process_scheduled_action_groups()
        flushed_mailings = 0
        try:
            queued_drip_mailings = self.env["mailing.mailing"].sudo().search([
                ("drip_action_group_schedule_id", "!=", False),
                ("state", "=", "in_queue"),
            ])
            for m in queued_drip_mailings:
                try:
                    m.drip_action_group_schedule_id._dispatch_mailing_sync(m)
                    flushed_mailings += 1
                except Exception as exc:
                    _logger.warning("Failed to flush queued drip mailing %s: %s", m.id, exc)
        except Exception as exc:
            _logger.warning("Could not query queued drip mailings: %s", exc)
        try:
            outgoing_mails = self.env["mail.mail"].sudo().search([
                ("mailing_id.drip_action_group_schedule_id", "!=", False),
                ("state", "=", "outgoing"),
            ])
            if outgoing_mails:
                outgoing_mails.send(raise_exception=False)
        except Exception as exc:
            _logger.warning("Could not process outgoing mail queue: %s", exc)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Action Group Catch-Up"),
                "message": _("Processed %d due campaign(s) and flushed %d queued mailing(s).") % (processed, flushed_mailings),
                "type": "success",
                "sticky": False,
            },
        }

    def _find_template_for_step(self, step):
        return step._find_template()

    def _create_and_send_mailing(self, cycle_number, template, step=None):
        self.ensure_one()
        eligible_contacts = self._get_target_contacts()
        if not eligible_contacts:
            self._log(_("Cycle %d: No eligible contacts remaining on list '%s'. No email sent.") % (cycle_number, self.mailing_list_id.name))
            return False

        mailing_model_id = self.env.ref("mass_mailing.model_mailing_list", raise_if_not_found=False) or self.env["ir.model"]._get("mailing.list")
        mail_server = template.mail_server_id or self.env["ir.mail_server"].sudo().search([("active", "=", True)], order="sequence", limit=1)

        email_from = (
            (self.action_group_id.default_email_from and self.action_group_id.default_email_from.strip())
            or (template.email_from and template.email_from.strip())
            or (mail_server and mail_server.from_filter and "@" in mail_server.from_filter and mail_server.from_filter.strip())
            or (self.env.user and self.env.user.email_formatted)
            or (self.env.user and self.env.user.email)
            or (self.env.company and self.env.company.email_formatted)
            or (self.env.company and self.env.company.email)
            or "noreply@example.com"
        )
        reply_to = (
            (self.action_group_id.default_reply_to and self.action_group_id.default_reply_to.strip())
            or template.reply_to
            or email_from
        )

        inferred_cat = self.action_group_id.report_category if self.action_group_id and self.action_group_id.report_category != "other" else False
        if not inferred_cat:
            subj_low = (template.subject or "").lower()
            ag_code = (self.action_group_id.code or "").lower() if self.action_group_id else ""
            if "family" in subj_low and "invit" in subj_low:
                inferred_cat = "family_invite"
            elif ag_code == "onboarding_launch" or "launch" in subj_low:
                inferred_cat = "launch"
            elif self.action_group_id and self.action_group_id.report_category:
                inferred_cat = self.action_group_id.report_category

        effective_internal, effective_subject = template._resolve_mapped_subject_and_internal(
            step=step,
            schedule_name=self.name or "",
        )
        effective_subject = effective_subject or template.subject

        mailing_vals = {
            "subject": effective_subject,
            "email_from": email_from,
            "is_template": False,
            "keep_archives": True,
            "mailing_model_id": mailing_model_id.id,
            "contact_list_ids": [(6, 0, [self.mailing_list_id.id])],
            "drip_action_group_schedule_id": self.id,
            "drip_step_number": cycle_number,
            "drip_report_category": template.drip_report_category or inferred_cat or "other",
            "drip_audience_tag": template.drip_audience_tag or (self.action_group_id and self.action_group_id.audience_tag) or False,
            "drip_internal_name": effective_internal or False,
            "drip_display_subject": template.drip_display_subject or False,
            "schedule_type": "now",
            "schedule_date": False,
            "reply_to": reply_to,
            "reply_to_mode": template.reply_to_mode or "new",
        }
        if mail_server:
            mailing_vals["mail_server_id"] = mail_server.id

        mailing_subject = effective_subject
        new_mailing = template.copy(default=mailing_vals)
        new_mailing.write({"mailing_domain": repr(self._get_recipient_domain())})

        # Transition through Odoo's standard launch/queue setup first so recipients & dates are valid
        try:
            with self.env.cr.savepoint():
                new_mailing.action_launch()
        except Exception:
            try:
                with self.env.cr.savepoint():
                    new_mailing.action_put_in_queue()
            except Exception as exc2:
                raise UserError(_("Failed to queue Step #%d mailing: %s") % (cycle_number, exc2))

        immediate_mode = bool(self.custom_interval_minutes > 0 or len(eligible_contacts) <= 50)
        sync_note = ""
        if immediate_mode:
            try:
                sync_detail = self._dispatch_mailing_sync(new_mailing)
                sync_note = f" | {sync_detail}"
            except Exception as exc:
                _logger.warning("Synchronous dispatch failed for mailing %s (%s), left in queue", new_mailing.id, exc)
                self._recover_aborted_transaction()
                sync_note = _(" | Sync failed (%s)") % exc

        mailing_exists = bool(new_mailing.exists())
        mailing_state = new_mailing.state if mailing_exists else "unknown"
        if not immediate_mode or mailing_state == "in_queue":
            for cron_xmlid in ("mass_mailing.ir_cron_mass_mailing_queue", "mail.ir_cron_mail_scheduler_action"):
                try:
                    with self.env.cr.savepoint():
                        cron = self.env.ref(cron_xmlid, raise_if_not_found=False)
                        if cron:
                            cron._trigger()
                except Exception:
                    pass

        self._log(_(
            "Cycle %d: Created mailing '%s' (ID %d) for %d eligible recipients%s."
        ) % (cycle_number, mailing_subject, new_mailing.id if mailing_exists else 0, len(eligible_contacts), sync_note))
        return new_mailing if mailing_exists else False

    def _execute_single_step(self, step, cycle_number):
        self.ensure_one()
        Contact = self.env["mailing.contact"].sudo()

        if step.action_type == "send_email":
            template = self._find_template_for_step(step)
            eligible_count = len(self._get_target_contacts())
            mailing = self._create_and_send_mailing(cycle_number, template, step=step)
            note = (
                _("Dispatched '%s' (Mailing ID %d, state: %s) for %d recipients.") % (mailing.subject, mailing.id, mailing.state, eligible_count)
                if mailing
                else _("Skipped email (0 eligible recipients).")
            )
            return mailing, eligible_count if mailing else 0, note

        if step.action_type == "update_contact":
            contacts = self._get_target_contacts()
            fname, parsed_val, updated_cnt = step._apply_contact_field_update(contacts)
            note = _("Updated '%s' = %r for %d of %d contacts.") % (fname, parsed_val, updated_cnt, len(contacts))
            self._log(_("Cycle %d: %s") % (cycle_number, note))
            return False, updated_cnt, note

        if step.action_type == "add_to_list":
            contacts = self._get_target_contacts()
            target_list = step.target_mailing_list_id or _get_or_create_list(self.env, step.target_list_name)
            if contacts and target_list:
                contacts.write({"list_ids": [(4, target_list.id)]})
            note = _("Added %d contacts to list '%s'.") % (len(contacts), target_list.name)
            self._log(_("Cycle %d: %s") % (cycle_number, note))
            return False, len(contacts), note

        if step.action_type == "remove_from_list":
            contacts = self._get_target_contacts()
            target_list = (
                step.target_mailing_list_id
                or (step.target_list_name and self.env["mailing.list"].sudo().search([("name", "=ilike", step.target_list_name)], limit=1))
                or self.mailing_list_id
            )
            if contacts and target_list:
                contacts.write({"list_ids": [(3, target_list.id)]})
            list_label = target_list.name if target_list else (step.target_list_name or self.mailing_list_id.name)
            note = _("Removed %d contacts from list '%s'.") % (len(contacts), list_label)
            self._log(_("Cycle %d: %s") % (cycle_number, note))
            return False, len(contacts), note

        if step.action_type == "exclude_from_action_group":
            contacts = self._get_target_contacts()
            groups = step._get_target_action_groups()
            if contacts and groups:
                self.env["drip.action.group.exclusion"].sudo().exclude_contacts(
                    groups, contacts, reason=self.name or _("Campaign Step"),
                )
            note = _("Excluded %d contacts from Action Group(s): %s.") % (
                len(contacts), ", ".join(groups.mapped("name")) or step.target_action_group_names or ""
            )
            self._log(_("Cycle %d: %s") % (cycle_number, note))
            return False, len(contacts), note

        if step.action_type == "gsheet_push":
            contacts = self._get_target_contacts()
            note = step._push_contacts_to_gsheet(contacts)
            self._log(_("Cycle %d: %s") % (cycle_number, note))
            return False, len(contacts), note

        if step.action_type == "webhook_post":
            contacts = self._get_target_contacts()
            note = step._post_contacts_webhook(contacts, action_group=self.action_group_id)
            self._log(_("Cycle %d: %s") % (cycle_number, note))
            return False, len(contacts), note

        if step.action_type == "sync_list_rules":
            contacts = self._get_target_contacts()
            ListRule = self.env["drip.mailing.list.rule"].sudo()
            for c in contacts:
                ListRule._sync_contact_membership(c)
            note = _("Synced Dynamic List Rules for %d contacts.") % len(contacts)
            self._log(_("Cycle %d: %s") % (cycle_number, note))
            return False, len(contacts), note

        if step.action_type == "trigger_action_group":
            contacts = self._get_target_contacts()
            if step.trigger_action_group_id:
                for c in contacts:
                    step.trigger_action_group_id.sudo().execute_for_contact(c)
            note = _("Executed Action Group '%s' for %d contacts.") % (
                step.trigger_action_group_id.name if step.trigger_action_group_id else "", len(contacts)
            )
            self._log(_("Cycle %d: %s") % (cycle_number, note))
            return False, len(contacts), note

        return False, 0, _("No action executed.")

    def _run_next_step(self):
        self.ensure_one()
        now = fields.Datetime.now()
        steps = list(self.action_group_id.step_ids.filtered(lambda s: s.active).sorted(key=lambda s: (s.sequence, s.id)))
        if not steps:
            raise UserError(_("Action Group has no steps configured."))

        start_idx = (steps.index(self.last_step_id) + 1) if (self.last_step_id and self.last_step_id in steps) else 0
        if start_idx >= len(steps):
            self.write({"state": "completed", "next_execution_date": False})
            self._log(_("Campaign already completed all configured steps."))
            return True

        cycle_number = self.current_step + 1
        vals = {"current_step": cycle_number}
        idx = start_idx
        last_executed = False
        next_date = False
        completed = False

        while idx < len(steps):
            step = steps[idx]
            mailing, affected_count, note = self._execute_single_step(step, cycle_number)
            last_executed = step

            self.env["drip.action.group.schedule.line"].sudo().create({
                "schedule_id": self.id,
                "cycle_number": cycle_number,
                "step_id": step.id,
                "step_name": step.name,
                "action_type": step.action_type,
                "executed_at": now,
                "affected_count": affected_count,
                "mailing_id": mailing.id if mailing else False,
                "note": note,
            })

            wait_delta = self._step_wait_delta(step)
            if idx == len(steps) - 1:
                completed = True
                next_date = False
                break
            elif wait_delta is not None:
                next_date = now + wait_delta
                break
            else:
                idx += 1

        if last_executed:
            vals["last_step_id"] = last_executed.id

        if completed:
            vals["state"] = "completed"
            vals["next_execution_date"] = False
            self.write(vals)
            self._log(_("Campaign completed successfully."))
        else:
            vals["next_execution_date"] = next_date
            self.write(vals)
            self._log(_("Cycle %d executed successfully. Next step scheduled for %s.") % (cycle_number, next_date))
        return True

    @api.model
    def _cron_process_scheduled_action_groups(self):
        now = fields.Datetime.now()
        due_campaigns = self.search([("state", "=", "running"), ("next_execution_date", "<=", now)])
        in_test = self._is_in_test_mode()
        processed = 0
        for campaign in due_campaigns:
            if in_test:
                try:
                    with self.env.cr.savepoint():
                        campaign._run_next_step()
                    processed += 1
                except Exception as exc:
                    _logger.exception("Action group schedule %s failed: %s", campaign.name, exc)
                    campaign._log(_("CRON ERROR on step execution: %s") % str(exc))
                continue

            # Production cron/catch-up: avoid wrapping action_send_mail() in a savepoint because
            # mass_mailing commits per batch and fails if an outer savepoint is open.
            try:
                campaign._run_next_step()
                self.env.cr.commit()
                processed += 1
            except Exception as exc:
                self.env.cr.rollback()
                _logger.exception("Action group schedule %s failed: %s", campaign.name, exc)
                try:
                    campaign._log(_("CRON ERROR on step execution: %s") % str(exc))
                    self.env.cr.commit()
                except Exception:
                    self.env.cr.rollback()
        return processed


class DripActionGroupScheduleLine(models.Model):
    _name = "drip.action.group.schedule.line"
    _description = "Action Group Execution Line"
    _order = "cycle_number asc, id asc"

    schedule_id = fields.Many2one("drip.action.group.schedule", required=True, ondelete="cascade", index=True)
    cycle_number = fields.Integer(string="Cycle #", readonly=True)
    step_id = fields.Many2one("drip.action.group.step", string="Step", ondelete="set null", readonly=True)
    step_name = fields.Char(string="Step Description", readonly=True)
    action_type = fields.Char(string="Action Type", readonly=True)
    executed_at = fields.Datetime(string="Executed At", readonly=True)
    affected_count = fields.Integer(string="Contacts Affected", readonly=True)
    mailing_id = fields.Many2one("mailing.mailing", string="Generated Mailing", readonly=True, ondelete="set null")
    note = fields.Char(string="Details", readonly=True)
