from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class DripRobotClickRule(models.Model):
    """Configurable rules to flag automated security-scanner clicks or non-CTA footer links."""

    _name = "drip.robot.click.rule"
    _description = "Robot Click & Link Exclusion Rule"
    _order = "sequence asc, id asc"

    name = fields.Char(string="Rule Name", required=True)
    active = fields.Boolean(string="Active", default=True)
    sequence = fields.Integer(string="Sequence", default=10)
    rule_purpose = fields.Selection(
        [
            ("robot_contact", "Robot / Automated Email or Domain"),
            ("non_cta_url", "Non-CTA / Footer Link Exclusion"),
        ],
        string="Rule Purpose",
        default="robot_contact",
        required=True,
    )
    match_type = fields.Selection(
        [
            ("email", "Exact Email"),
            ("domain", "Email Domain"),
            ("url_contains", "URL Contains"),
        ],
        string="Match Type",
        default="email",
        required=True,
    )
    pattern = fields.Char(
        string="Pattern",
        required=True,
        help="Email address, domain (e.g. 'scanner.example.com'), or URL substring (e.g. 'treasury.gov').",
    )
    notes = fields.Char(string="Notes")

    @api.constrains("pattern", "match_type", "rule_purpose")
    def _check_pattern(self):
        for rec in self:
            if not rec.pattern or not rec.pattern.strip():
                raise ValidationError(_("Pattern cannot be empty."))
            if rec.rule_purpose == "non_cta_url" and rec.match_type != "url_contains":
                raise ValidationError(_("Non-CTA / Footer Link rules must use Match Type 'URL Contains'."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("pattern"):
                vals["pattern"] = vals["pattern"].strip().lower()
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("pattern"):
            vals = dict(vals, pattern=vals["pattern"].strip().lower())
        return super().write(vals)
