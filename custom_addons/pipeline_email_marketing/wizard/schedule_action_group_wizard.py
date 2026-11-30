from markupsafe import escape
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class DripScheduleActionGroupWizard(models.TransientModel):
    _name = "drip.schedule.action.group.wizard"
    _description = "Schedule Action Group for Mailing List Wizard"

    @api.model
    def _default_action_group_id(self):
        ag = self.env["drip.action.group"].sudo().search([("active", "=", True)], limit=1)
        return ag.id if ag else False

    mailing_list_id = fields.Many2one(
        "mailing.list",
        string="Mailing List",
        required=True,
        default=lambda self: self.env.context.get("active_id"),
    )
    action_group_id = fields.Many2one(
        "drip.action.group",
        string="Action Group",
        required=True,
        domain="[('active', '=', True)]",
        default=_default_action_group_id,
    )
    schedule_type = fields.Selection(
        [("now", "As Soon as Possible"), ("scheduled", "Schedule for later")],
        string="When would you like this action to take place?",
        default="now",
        required=True,
    )
    scheduled_datetime = fields.Datetime(
        string="Date and Time",
        default=fields.Datetime.now,
    )
    custom_interval_minutes = fields.Integer(
        string="Custom Delay Between Steps (Minutes)",
        default=0,
        help="Optional testing override: e.g. set 10 to wait 10 minutes between non-immediate steps instead of configured days. Leave 0 for production schedule.",
    )

    total_contacts = fields.Integer(string="Total Contacts", compute="_compute_list_summary")
    active_contacts = fields.Integer(string="Eligible Recipients", compute="_compute_list_summary")
    excluded_contacts = fields.Integer(string="Excluded Recipients", compute="_compute_list_summary")
    summary_html = fields.Html(string="Summary", compute="_compute_list_summary")

    @api.depends("mailing_list_id", "action_group_id", "schedule_type", "scheduled_datetime", "custom_interval_minutes")
    def _compute_list_summary(self):
        Contact = self.env["mailing.contact"].sudo()
        for rec in self:
            if not rec.mailing_list_id:
                rec.total_contacts = 0
                rec.active_contacts = 0
                rec.excluded_contacts = 0
                rec.summary_html = _("<p>Please select a mailing list.</p>")
                continue

            ag = rec.action_group_id
            total = Contact.search_count([("list_ids", "in", [rec.mailing_list_id.id])])
            elig_domain = [("list_ids", "in", [rec.mailing_list_id.id])]
            if ag and ag.exclude_registered:
                elig_domain.extend(ag._get_exclusion_domain())
            eligible = Contact.search_count(elig_domain)
            excluded = max(total - eligible, 0)

            rec.total_contacts = total
            rec.active_contacts = eligible
            rec.excluded_contacts = excluded

            ag_name = escape(ag.name if ag else _("Action Group"))
            list_name = escape(rec.mailing_list_id.name or "")
            timing_text = (
                _("immediately upon scheduling")
                if rec.schedule_type == "now"
                else _("on <b>%s</b>") % escape(str(rec.scheduled_datetime or _("selected time")))
            )
            excl_note = (
                _(" (%d excluded by Action Group filter)") % excluded
                if ag and ag.exclude_registered
                else _(" (all members included)")
            )

            step_lines = []
            if ag and ag.step_ids:
                steps = ag.step_ids.sorted(key=lambda s: (s.sequence, s.id))
                offset_min = 0
                custom_min = rec.custom_interval_minutes or 0
                for idx, step in enumerate(steps):
                    if offset_min == 0:
                        when_label = _("Start")
                    else:
                        days, mins = divmod(offset_min, 1440)
                        parts = []
                        if days:
                            parts.append(_("%d day") % days if days == 1 else _("%d days") % days)
                        if mins:
                            parts.append(_("%d min") % mins)
                        when_label = "+%s" % " ".join(parts)
                    step_lines.append(f"• <b>{escape(when_label)}:</b> {escape(step._describe_step())}<br/>")
                    has_delay = (step.delay_days > 0 or step.delay_minutes > 0)
                    if idx < len(steps) - 1 and has_delay:
                        offset_min += custom_min if custom_min > 0 else (step.delay_days * 1440) + step.delay_minutes
            else:
                step_lines.append(f"• {escape(_('No steps configured yet on this Action Group.'))}<br/>")

            rec.summary_html = f"""
            <div class="alert alert-info py-2 px-3 mb-2" role="alert">
                <p class="mb-1">
                    This action will schedule <b>{ag_name}</b> for
                    <b>{eligible}</b> eligible members of list <b>"{list_name}"</b>{escape(excl_note)}.
                </p>
                <p class="mb-1">First step will run: <b>{timing_text}</b>.</p>
                <hr class="my-2"/>
                <p class="mb-0 small text-muted">
                    <b>Action Group Workflow Sequence:</b><br/>
                    {"".join(step_lines)}
                </p>
            </div>
            """

    def action_schedule(self):
        self.ensure_one()
        if not self.mailing_list_id:
            raise UserError(_("Please select a mailing list."))
        if not self.action_group_id:
            raise UserError(_("Please select an Action Group."))
        if not self.action_group_id.step_ids:
            raise UserError(_("Action Group '%s' has no steps configured.") % self.action_group_id.name)
        if self.custom_interval_minutes < 0:
            raise UserError(_("Custom Delay Between Steps (Minutes) cannot be negative."))

        existing_running = self.env["drip.action.group.schedule"].search([
            ("mailing_list_id", "=", self.mailing_list_id.id),
            ("action_group_id", "=", self.action_group_id.id),
            ("state", "=", "running"),
        ], limit=1)
        if existing_running:
            raise UserError(_(
                "A running campaign '%s' already exists for list '%s'."
            ) % (existing_running.name, self.mailing_list_id.name))

        campaign = self.env["drip.action.group.schedule"].create({
            "mailing_list_id": self.mailing_list_id.id,
            "action_group_id": self.action_group_id.id,
            "schedule_type": self.schedule_type,
            "scheduled_datetime": self.scheduled_datetime if self.schedule_type == "scheduled" else fields.Datetime.now(),
            "custom_interval_minutes": self.custom_interval_minutes,
        })
        campaign.action_start()
        return {
            "name": _("Scheduled Action Group"),
            "type": "ir.actions.act_window",
            "res_model": "drip.action.group.schedule",
            "res_id": campaign.id,
            "view_mode": "form",
            "target": "current",
        }
