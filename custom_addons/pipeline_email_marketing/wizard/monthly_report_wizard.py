import base64
from datetime import date
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class DripMonthlyReportWizard(models.TransientModel):
    _name = "drip.monthly.report.wizard"
    _description = "Generate Monthly vHealth Excel Report"

    report_type = fields.Selection(
        [
            ("launch_emails", "Report 1: Launch Emails & Family Invites"),
            ("campaigns", "Report 2: Campaigns (Seasonal & Targeted Audiences)"),
        ],
        string="Report Type",
        default="launch_emails",
        required=True,
    )
    period_mode = fields.Selection(
        [
            ("month", "Specific Month (YYYY-MM)"),
            ("custom", "Custom Date Range"),
            ("all_time", "All Time"),
        ],
        string="Period Mode",
        default="month",
        required=True,
    )
    report_month = fields.Char(
        string="Report Month (YYYY-MM)",
        default=lambda self: fields.Date.context_today(self).strftime("%Y-%m"),
    )
    date_from = fields.Date(string="From Date")
    date_to = fields.Date(string="To Date")

    report_scope = fields.Selection(
        [
            ("", "Default for Report Type"),
            ("launch", "Launch Emails Only"),
            ("family_invite", "Family Invite Emails Only"),
            ("seasonal_registered", "Registered Seasonal Only"),
            ("seasonal_non_registered", "Non-Registered Seasonal Only"),
            ("targeted", "Targeted / Regional Campaigns Only"),
        ],
        string="Section / Scope Filter",
        default="",
    )
    mailing_list_id = fields.Many2one("mailing.list", string="Mailing List")
    action_group_id = fields.Many2one("drip.action.group", string="Action Group")
    mailing_ids = fields.Many2many(
        "mailing.mailing",
        string="Specific Mailings",
        domain="[('is_template', '=', False)]",
        help="Optional explicit mailings to include (leave blank to include all matching mailings in the period).",
    )
    country = fields.Char(string="Country Filter (e.g. Hong Kong)")
    sub_client = fields.Char(string="Sub-Client Filter")
    audience_tag = fields.Char(string="Audience / Region Tag (e.g. Hong Kong)")

    exclude_robot_clicks = fields.Boolean(string="Exclude Automated / Robot Clicks", default=True)
    robot_window_seconds = fields.Integer(string="Robot Burst Window (Seconds)", default=3, required=True)
    exclude_non_cta = fields.Boolean(string="Exclude Non-CTA / Footer Links", default=True)
    attribution_days = fields.Integer(string="Registration Attribution Window (Days)", default=7, required=True)

    static_total_eligible = fields.Integer(
        string="Total Eligible Members (Static)",
        help="Static Original Group Data count from client eligibility sheet (e.g. Aetna).",
    )
    static_marketable_members = fields.Integer(
        string="Marketable Members (Static)",
        help="Static Marketable Members count from client eligibility sheet.",
    )
    static_no_email_or_duplicate = fields.Integer(
        string="No Email / Duplicate Address Used",
        compute="_compute_static_derived",
    )
    static_no_email_pct = fields.Float(
        string="No Email / Duplicate (%)",
        digits=(6, 2),
        compute="_compute_static_derived",
    )
    static_note = fields.Char(
        string="Baseline Update Note",
        help="Optional reason/source stored in update history when saved.",
    )
    save_baseline_to_history = fields.Boolean(
        string="Save Static Baseline to History",
        default=True,
    )

    @api.depends("static_total_eligible", "static_marketable_members")
    def _compute_static_derived(self):
        for rec in self:
            te = max(rec.static_total_eligible or 0, 0)
            mm = max(rec.static_marketable_members or 0, 0)
            no_email = max(te - mm, 0)
            rec.static_no_email_or_duplicate = no_email
            rec.static_no_email_pct = round((float(no_email) / float(te)) * 100.0, 2) if te else 0.0

    @api.onchange("period_mode", "report_type", "report_month")
    def _onchange_period_mode(self):
        today = fields.Date.context_today(self)
        if self.period_mode == "custom" and not self.date_from:
            self.date_from = date(today.year, today.month, 1)
            self.date_to = today
        if self.report_type == "campaigns" and not self.static_total_eligible:
            month_key = (self.report_month or "").strip() if self.period_mode == "month" else None
            sb = self.env["drip.reporting.group.baseline"].sudo().get_active_baseline(month_key)
            if sb.get("has_data"):
                self.static_total_eligible = sb["total_eligible"]
                self.static_marketable_members = sb["marketable_members"]
                self.static_note = sb.get("note") or ""

    def _build_filters(self):
        self.ensure_one()
        if self.robot_window_seconds < 1:
            raise UserError(_("Robot Burst Window must be at least 1 second."))
        if self.attribution_days < 0:
            raise UserError(_("Attribution Window cannot be negative."))
        filters = {
            "date_preset": self.period_mode,
            "report_month": (self.report_month or "").strip(),
            "date_from": fields.Date.to_string(self.date_from) if self.date_from else "",
            "date_to": fields.Date.to_string(self.date_to) if self.date_to else "",
            "report_scope": self.report_scope or ("launch_report" if self.report_type == "launch_emails" else "campaigns_report"),
            "mailing_list_id": self.mailing_list_id.id if self.mailing_list_id else "",
            "action_group_id": self.action_group_id.id if self.action_group_id else "",
            "mailing_ids": self.mailing_ids.ids if self.mailing_ids else [],
            "country": (self.country or "").strip(),
            "sub_client": (self.sub_client or "").strip(),
            "audience_tag": (self.audience_tag or "").strip(),
            "exclude_robot_clicks": self.exclude_robot_clicks,
            "robot_window_seconds": self.robot_window_seconds,
            "exclude_non_cta": self.exclude_non_cta,
            "attribution_days": self.attribution_days,
            "static_total_eligible": self.static_total_eligible or "",
            "static_marketable_members": self.static_marketable_members or 0,
            "static_note": (self.static_note or "").strip(),
        }
        return filters

    def action_generate_xlsx(self):
        self.ensure_one()
        if (
            self.report_type == "campaigns"
            and self.save_baseline_to_history
            and self.static_total_eligible
        ):
            month_key = (self.report_month or "").strip() if self.period_mode == "month" else ""
            self.env["drip.reporting.dashboard"].save_static_group_baseline(
                self.static_total_eligible,
                self.static_marketable_members,
                report_month=month_key,
                note=self.static_note or "",
            )
        res = self.env["drip.reporting.excel"].generate_monthly_xlsx(
            report_type=self.report_type,
            filters=self._build_filters(),
        )
        attachment = self.env["ir.attachment"].sudo().create({
            "name": res["filename"],
            "type": "binary",
            "raw": base64.b64decode(res["content_b64"]),
            "mimetype": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "res_model": self._name,
            "res_id": self.id,
        })
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{attachment.id}?download=true",
            "target": "self",
        }
