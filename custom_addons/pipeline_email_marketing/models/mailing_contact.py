from odoo import api, fields, models


class MailingContact(models.Model):
    _inherit = "mailing.contact"

    @api.model
    def get_views(self, views, options=None):
        """Auto-clean orphaned legacy/Studio views before Odoo parses list/form arch."""
        if "x_studio_vhealth_contact" not in self._fields:
            self.env["drip.setup.wizard"].sudo()._ensure_clean_legacy_views()
        return super().get_views(views, options=options)

    x_drip_first_name = fields.Char(string="First Name")
    x_drip_last_name = fields.Char(string="Last Name")
    x_drip_member_id = fields.Char(string="Member ID", index=True)
    x_drip_access_code = fields.Char(string="Access Code")
    x_drip_client_code = fields.Char(string="Organization / Client Code")
    x_drip_sub_client = fields.Char(string="Sub-Client")
    x_drip_sub_group = fields.Char(string="Sub-Group")

    x_drip_language = fields.Selection(
        [("English", "English"), ("Spanish", "Spanish")],
        string="Preferred Language",
        default="English",
    )
    x_drip_cohort_group = fields.Char(
        string="Cohort / Segment",
        help="Flexible cohort or plan segment identifier used for mailing list routing.",
    )
    x_drip_product_ids = fields.Many2many(
        "drip.product.mapping",
        "drip_contact_product_mapping_rel",
        "contact_id",
        "product_id",
        string="Products",
    )

    x_drip_member_status = fields.Selection(
        [("Eligible", "Eligible"), ("Removed", "Removed")],
        string="Member Status",
        default="Eligible",
    )
    x_drip_is_active_member = fields.Boolean(
        string="Active Program Contact",
        default=False,
        index=True,
    )
    x_drip_status_live = fields.Boolean(string="Status Live", default=False)
    x_drip_app_registered = fields.Selection(
        [("Not Selected", "Not Selected"), ("Yes", "Yes"), ("No", "No")],
        string="Registered",
        default="Not Selected",
        index=True,
    )
    x_drip_unique_registered = fields.Selection(
        [("Not Selected", "Not Selected"), ("Yes", "Yes"), ("No", "No")],
        string="Unique Registered",
        default="Not Selected",
    )
    x_drip_location_qualified = fields.Boolean(string="Location Qualified", default=False)
    x_drip_check_for_engagement = fields.Boolean(string="Check for Engagement", default=False)

    x_drip_launch_date = fields.Date(string="Launch Date")
    x_drip_member_effective_date = fields.Date(string="Effective Date")
    x_drip_registration_date = fields.Date(string="Registration Date")
    x_drip_dob = fields.Date(string="Date of Birth")
    x_drip_gender = fields.Char(string="Gender")
    x_drip_country = fields.Char(string="Country")
    x_drip_phone = fields.Char(string="Phone / Mobile")
