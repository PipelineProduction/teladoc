from odoo import api, fields, models

LEGACY_CONTACT_FIELD_MAP = {
    "x_studio_first_name": "x_drip_first_name",
    "x_studio_last_name": "x_drip_last_name",
    "x_studio_member_id": "x_drip_member_id",
    "x_studio_aetna_access_code": "x_drip_access_code",
    "x_studio_aetna_id": "x_drip_aetna_id",
    "x_studio_sub_client": "x_drip_sub_client",
    "x_studio_sub_group": "x_drip_sub_group",
    "x_studio_aetna_language": "x_drip_language",
    "x_studio_cohort_group": "x_drip_cohort_group",
    "x_studio_aetna_member_status": "x_drip_member_status",
    "x_studio_vhealth_contact": "x_drip_is_active_member",
    "x_studio_aetna_status_live": "x_drip_status_live",
    "x_studio_app_registered": "x_drip_app_registered",
    "x_studio_app_unique_registered": "x_drip_unique_registered",
    "x_studio_location_us_or_canada": "x_drip_location_qualified",
    "x_studio_check_for_engagement": "x_drip_check_for_engagement",
    "x_studio_launch_date": "x_drip_launch_date",
    "x_studio_member_effective_date": "x_drip_member_effective_date",
    "x_studio_registration_date": "x_drip_registration_date",
    "x_studio_dob": "x_drip_dob",
    "x_studio_gender": "x_drip_gender",
    "x_studio_1st_email_non_email": "x_drip_1st_email_non_email",
    "x_studio_client": "x_drip_client",
    "x_studio_do_you_have_children": "x_drip_do_you_have_children",
    "x_studio_is_group_talent_trust": "x_drip_is_group_talent_trust",
    "x_studio_nationality": "x_drip_nationality",
    "x_studio_send_launch_sms": "x_drip_send_launch_sms",
    "x_studio_sms_launch_no": "x_drip_sms_launch_no",
    "x_studio_status": "x_drip_status",
    "x_studio_vhealth90": "x_drip_vhealth90",
    "x_studio_aetna_consultation": "x_drip_aetna_consultation",
    "x_studio_aetna_consultation_video": "x_drip_aetna_consultation_video",
    "x_studio_aetna_email_template": "x_drip_aetna_email_template",
    "x_studio_are_you_registered_with_vhealth_by_aetna": "x_drip_registered_with_vhealth",
    "x_studio_created_date_import": "x_drip_created_date_import",
    "x_studio_family_status": "x_drip_family_status",
    "x_studio_invalid_phone_number": "x_drip_invalid_phone_number",
    "x_studio_member_type": "x_drip_member_type",
    "x_studio_not_registered_anymore": "x_drip_not_registered_anymore",
    "x_studio_sms_stop_opted_out": "x_drip_sms_stop_opted_out",
    "x_studio_sms_status_report": "x_drip_sms_status_report",
    "x_studio_what_is_your_marital_status": "x_drip_what_is_your_marital_status",
    "x_studio_aetna_consultation_call_back": "x_drip_aetna_consultation_call_back",
    "x_studio_dependent_email": "x_drip_dependent_email",
    "x_studio_dependent_mobile_number": "x_drip_dependent_mobile_number",
    "x_studio_family_member_explicit_consent_1": "x_drip_family_member_explicit_consent_sel",
    "x_studio_dependent_first_name": "x_drip_dependent_first_name",
    "x_studio_family_invite_form_url": "x_drip_family_invite_form_url",
    "x_studio_is_dependent_from_invite_form": "x_drip_is_dependent_from_invite_form",
    "x_studio_primary_member_first_name": "x_drip_primary_member_first_name",
    "x_studio_registered_manual_action": "x_drip_registered_manual_action",
    "x_studio_registered": "x_drip_registered",
    "x_studio_email": "x_drip_email",
    "x_studio_products": "x_drip_products_flag",
    "x_studio_family_member_explicit_consent": "x_drip_family_member_explicit_consent",
    "x_studio_company": "x_drip_company_id",
}


class MailingContact(models.Model):
    _inherit = "mailing.contact"

    # Top / List Summary Fields (Program Contact replaces vHealth Contact for global use)
    x_drip_is_active_member = fields.Boolean(
        string="Program Contact",
        default=False,
        index=True,
    )
    x_drip_member_status = fields.Selection(
        [("Eligible", "Eligible"), ("Removed", "Removed")],
        string="AETNA Member Status",
        default="Eligible",
    )
    x_drip_cohort_group = fields.Char(
        string="Cohort Group",
        help="Flexible cohort or plan segment identifier used for mailing list routing.",
    )

    # Email marketing: Primary Identity & Language
    x_drip_first_name = fields.Char(string="First Name")
    x_drip_last_name = fields.Char(string="Last Name")
    x_drip_language = fields.Selection(
        [("English", "English"), ("Spanish", "Spanish")],
        string="Aetna Language",
        default="English",
    )

    # Member data
    x_drip_access_code = fields.Char(string="Aetna - Access Code")
    x_drip_member_effective_date = fields.Date(string="Member Effective Date")
    x_drip_product_ids = fields.Many2many(
        "drip.product.mapping",
        "drip_contact_product_mapping_rel",
        "contact_id",
        "product_id",
        string="Products",
    )
    x_drip_sub_client = fields.Char(string="Sub-Client")
    x_drip_aetna_id = fields.Char(string="Aetna ID")
    x_drip_launch_date = fields.Date(string="Launch Date")
    x_drip_member_id = fields.Char(string="Member ID", index=True)
    x_drip_registration_date = fields.Date(string="Registration Date")
    x_drip_sub_group = fields.Char(string="Sub group")

    # Member Program / Lifecycle Fields
    x_drip_1st_email_non_email = fields.Char(string="1st email - non-email")
    x_drip_status_live = fields.Boolean(string="Aetna Status Live?", default=False)
    x_drip_unique_registered = fields.Selection(
        [("Not selected", "Not selected"), ("Yes", "Yes"), ("No", "No")],
        string="App - UNIQUE Registered",
        default="Not selected",
    )
    x_drip_client = fields.Selection([("Aetna", "Aetna"), ("AXA", "AXA")], string="Client")
    x_drip_do_you_have_children = fields.Selection(
        [("Not selected", "Not selected"), ("Yes", "Yes"), ("No", "No")],
        string="Do you have children?",
    )
    x_drip_dob = fields.Date(string="DOB")
    x_drip_gender = fields.Char(string="Gender")
    x_drip_is_group_talent_trust = fields.Selection(
        [("Talent Trust", "Talent Trust"), ("NOT TT", "NOT TT")],
        string="Is group: Talent Trust?",
    )
    x_drip_nationality = fields.Selection(
        [
            ("Algerian", "Algerian"),
            ("American", "American"),
            ("Angolan", "Angolan"),
            ("Argentine", "Argentine"),
            ("Australian", "Australian"),
        ],
        string="Nationality",
    )
    x_drip_send_launch_sms = fields.Boolean(string="Send Launch SMS")
    x_drip_sms_launch_no = fields.Selection(
        [
            ("Follow-up #1", "Follow-up #1"),
            ("Follow-up #2", "Follow-up #2"),
            ("Follow-up #3", "Follow-up #3"),
            ("Follow-up #4", "Follow-up #4"),
        ],
        string="SMS Launch No.",
    )
    x_drip_status = fields.Selection(
        [("Joiner", "Joiner"), ("Leaver", "Leaver"), ("Existing", "Existing")],
        string="Status",
    )
    x_drip_vhealth90 = fields.Boolean(string="vHealth90")
    x_drip_aetna_consultation = fields.Selection(
        [("Yes", "Yes"), ("No", "No")],
        string="[Aetna] Consultation",
    )
    x_drip_aetna_consultation_video = fields.Selection(
        [("1", "1"), ("2", "2"), ("3", "3"), ("4", "4"), ("5", "5")],
        string="[Aetna] Consultation - Video",
    )
    x_drip_aetna_email_template = fields.Selection(
        [("Template 1", "Invitation"), ("Template 2", "Flu Season")],
        string="Aetna - Email Template",
    )
    x_drip_app_registered = fields.Selection(
        [("Not Selected", "Not Selected"), ("Yes", "Yes"), ("No", "No")],
        string="App - Registered",
        default="Not Selected",
        index=True,
    )
    x_drip_registered_with_vhealth = fields.Selection(
        [("Yes", "Yes"), ("No", "No")],
        string="Are you registered with vHealth by Aetna?",
    )
    x_drip_created_date_import = fields.Boolean(string="Created Date Import")
    x_drip_family_status = fields.Selection(
        [("Not selected", "Not selected"), ("Family", "Family"), ("Single", "Single"), ("Couple", "Couple")],
        string="Family Status",
    )
    x_drip_invalid_phone_number = fields.Selection(
        [("Yes", "Yes")],
        string="Invalid Phone Number",
    )
    x_drip_member_type = fields.Selection(
        [("Primary", "Primary"), ("Dependent", "Dependent"), ("Unknown", "Unknown")],
        string="Member Type",
    )
    x_drip_not_registered_anymore = fields.Boolean(string="Not registered anymore")
    x_drip_sms_stop_opted_out = fields.Boolean(string="SMS - STOP Opted-out")
    x_drip_sms_status_report = fields.Selection(
        [
            ("Delivered", "Delivered"),
            ("Expired", "Expired"),
            ("Failed", "Failed"),
            ("Rejected", "Rejected"),
            ("Sent", "Sent"),
            ("Undeliverable", "Undeliverable"),
            ("Unknown", "Unknown"),
        ],
        string="SMS Status Report",
    )
    x_drip_what_is_your_marital_status = fields.Selection(
        [("Single", "Single"), ("Married", "Married")],
        string="What is your marital status?",
    )
    x_drip_aetna_consultation_call_back = fields.Selection(
        [("1", "1"), ("2", "2"), ("3", "3"), ("4", "4"), ("5", "5")],
        string="[Aetna] Consultation - Call Back",
    )

    # Dependent Fields
    x_drip_dependent_email = fields.Char(string="Dependent Email")
    x_drip_dependent_mobile_number = fields.Char(string="Dependent Mobile Number")
    x_drip_family_member_explicit_consent_sel = fields.Selection(
        [("I Consent", "I Consent")],
        string="Family Member - Explicit consent",
    )
    x_drip_dependent_first_name = fields.Char(string="Dependent First Name")
    x_drip_family_invite_form_url = fields.Char(string="Family Invite Form URL")
    x_drip_is_dependent_from_invite_form = fields.Boolean(string="Is dependent from invite form?")
    x_drip_primary_member_first_name = fields.Char(string="Primary member first name")

    # Uncategorized / Automation Controls
    x_drip_check_for_engagement = fields.Boolean(string="Check for engagement", default=False)
    x_drip_registered_manual_action = fields.Boolean(string="Registered - Manual Action", default=False)
    x_drip_location_qualified = fields.Boolean(string="Location US or Canada?", default=False)

    # Additional Data & Global Fields
    x_drip_registered = fields.Selection([("Yes", "Yes"), ("No", "No")], string="Registered")
    x_drip_email = fields.Char(string="Email")
    x_drip_products_flag = fields.Boolean(string="Products")
    x_drip_family_member_explicit_consent = fields.Boolean(string="Family Member - Explicit consent")
    x_drip_client_code = fields.Char(string="Organization / Client Code")
    x_drip_country = fields.Char(string="Country")
    x_drip_phone = fields.Char(string="Phone / Mobile")
    x_drip_company_id = fields.Many2one("res.company", string="Company")

    @api.model
    def get_views(self, views, options=None):
        """Auto-clean orphaned legacy/Studio views before Odoo parses list/form arch."""
        if "x_studio_vhealth_contact" not in self._fields:
            self.env["drip.setup.wizard"].sudo()._ensure_clean_legacy_views()
        return super().get_views(views, options=options)
