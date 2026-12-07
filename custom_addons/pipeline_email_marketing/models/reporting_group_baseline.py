from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class DripReportingGroupBaseline(models.Model):
    """Timestamped history of static group eligibility / marketable headcounts (e.g. Aetna roster)."""

    _name = "drip.reporting.group.baseline"
    _description = "Static Group Eligibility Baseline History"
    _order = "create_date desc, id desc"

    report_month = fields.Char(
        string="Month / Scope",
        default="Default",
        required=True,
        index=True,
        help="Target month in YYYY-MM format (e.g. '2026-09') or 'Default' for general campaigns.",
    )
    total_eligible = fields.Integer(string="Total Eligible Members", required=True, default=0)
    marketable_members = fields.Integer(string="Marketable Members", required=True, default=0)
    no_email_or_duplicate = fields.Integer(
        string="No Email / Duplicate Address",
        compute="_compute_derived",
        store=True,
    )
    no_email_or_duplicate_pct = fields.Float(
        string="No Email / Duplicate %",
        compute="_compute_derived",
        store=True,
        digits=(6, 2),
    )
    marketable_pct = fields.Float(
        string="Marketable %",
        compute="_compute_derived",
        store=True,
        digits=(6, 2),
    )
    note = fields.Char(string="Note / Reference")

    @api.depends("total_eligible", "marketable_members")
    def _compute_derived(self):
        for rec in self:
            tot = max(int(rec.total_eligible or 0), 0)
            mkt = max(int(rec.marketable_members or 0), 0)
            diff = max(tot - mkt, 0)
            rec.no_email_or_duplicate = diff
            if tot > 0:
                rec.no_email_or_duplicate_pct = round((diff / float(tot)) * 100.0, 2)
                rec.marketable_pct = round((mkt / float(tot)) * 100.0, 2)
            else:
                rec.no_email_or_duplicate_pct = 0.0
                rec.marketable_pct = 0.0

    @api.constrains("total_eligible", "marketable_members")
    def _check_counts(self):
        for rec in self:
            if rec.total_eligible < 0 or rec.marketable_members < 0:
                raise ValidationError(_("Total Eligible Members and Marketable Members cannot be negative."))
            if rec.marketable_members > rec.total_eligible:
                raise ValidationError(_("Marketable Members (%d) cannot exceed Total Eligible Members (%d).") % (
                    rec.marketable_members, rec.total_eligible
                ))

    def _to_dict(self):
        self.ensure_one()
        return {
            "id": self.id,
            "report_month": self.report_month or "Default",
            "total_eligible": int(self.total_eligible or 0),
            "marketable_members": int(self.marketable_members or 0),
            "no_email_or_duplicate": int(self.no_email_or_duplicate or 0),
            "no_email_or_duplicate_pct": float(self.no_email_or_duplicate_pct or 0.0),
            "marketable_pct": float(self.marketable_pct or 0.0),
            "note": self.note or "",
            "updated_on": fields.Datetime.to_string(self.create_date) if self.create_date else "",
            "updated_by": self.create_uid.name if self.create_uid else "",
        }

    @api.model
    def get_active_baseline(self, report_month=None):
        month_key = (report_month or "").strip()
        rec = self.browse()
        if month_key:
            rec = self.sudo().search([("report_month", "=", month_key)], order="create_date desc, id desc", limit=1)
        if not rec:
            rec = self.sudo().search([("report_month", "=", "Default")], order="create_date desc, id desc", limit=1)
        if not rec:
            rec = self.sudo().search([], order="create_date desc, id desc", limit=1)
        if not rec:
            return {
                "has_data": False,
                "id": False,
                "report_month": month_key or "Default",
                "total_eligible": 0,
                "marketable_members": 0,
                "no_email_or_duplicate": 0,
                "no_email_or_duplicate_pct": 0.0,
                "marketable_pct": 0.0,
                "note": "",
                "updated_on": "",
                "updated_by": "",
            }
        return {"has_data": True, **rec._to_dict()}

    @api.model
    def get_history_rows(self, report_month=None, limit=50):
        domain = [("report_month", "=", report_month.strip())] if (report_month and report_month.strip()) else []
        recs = self.sudo().search(domain, order="create_date desc, id desc", limit=int(limit))
        if not recs and domain:
            recs = self.sudo().search([], order="create_date desc, id desc", limit=int(limit))
        return [r._to_dict() for r in recs]
