from odoo import api, fields, models


class DripProductMapping(models.Model):
    _name = "drip.product.mapping"
    _description = "Product & Cohort Mapping"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "sequence asc, name asc, id asc"

    name = fields.Char(string="Code / Short Name", required=True, tracking=True)
    active = fields.Boolean(string="Active", default=True)
    sequence = fields.Integer(string="Sequence", default=10)
    product_value = fields.Char(
        string="External Product Code",
        index=True,
        help="Optional external product code matched during registration imports.",
    )
    cohort_name = fields.Char(
        string="Cohort / Segment",
        help="Cohort or segment name assigned to contacts imported with this product.",
    )
    target_mailing_list_id = fields.Many2one(
        "mailing.list",
        string="Target Mailing List",
        ondelete="set null",
        help="Optional mailing list automatically assigned when this product is imported.",
    )

    @api.depends("name", "product_value")
    def _compute_display_name(self):
        for rec in self:
            if rec.name and rec.product_value and rec.product_value != rec.name:
                rec.display_name = f"{rec.name} ({rec.product_value})"
            else:
                rec.display_name = rec.name or rec.product_value or f"{rec._name},{rec.id}"
