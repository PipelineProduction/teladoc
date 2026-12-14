import hashlib
import hmac
from urllib.parse import quote_plus
from odoo import api, fields, models
from .config_utils import get_config_param


def normalize_aetna_language(value):
    """Return canonical 'Spanish' or 'English' for QWeb template equality checks."""
    if not value:
        return "English"
    cleaned = str(value).strip().lower()
    if cleaned in ("spanish", "es", "es_es", "es-es", "español", "espanol"):
        return "Spanish"
    return "English"


class MailingContact(models.Model):
    _inherit = "mailing.contact"

    # Top / List Summary Fields (Program Contact replaces vHealth Contact label for global use)
    x_studio_vhealth_contact = fields.Boolean(
        string="Program Contact",
        default=False,
        index=True,
    )
    x_studio_aetna_member_status = fields.Selection(
        [("Eligible", "Eligible"), ("Removed", "Removed")],
        string="AETNA Member Status",
        default="Eligible",
    )
    x_studio_cohort_group = fields.Char(
        string="Cohort Group",
        help="Flexible cohort or plan segment identifier used for mailing list routing.",
    )
    x_drip_cohort_selection = fields.Selection(
        selection="_get_cohort_group_selection",
        string="Cohort Group",
        compute="_compute_cohort_selection",
        inverse="_inverse_cohort_selection",
        store=False,
        help="Select a preset/mapped cohort or choose 'Other (Custom)...' to enter a custom value.",
    )

    # Email marketing: Primary Identity & Language
    x_studio_first_name = fields.Char(string="First Name")
    x_studio_last_name = fields.Char(string="Last Name")
    x_studio_aetna_language = fields.Selection(
        [("English", "English"), ("Spanish", "Spanish")],
        string="Aetna Language",
        default="English",
    )

    # Member data
    x_studio_aetna_access_code = fields.Char(string="Aetna - Access Code")
    x_studio_member_effective_date = fields.Date(string="Member Effective Date")
    x_studio_products_2 = fields.Many2many(
        "drip.product.mapping",
        "drip_contact_product_mapping_rel",
        "contact_id",
        "product_id",
        string="Products",
    )
    x_studio_sub_client = fields.Char(string="Sub-Client", index=True)
    x_studio_aetna_id = fields.Char(string="Aetna ID")
    x_studio_launch_date = fields.Date(string="Launch Date")
    x_studio_member_id = fields.Char(string="Member ID", index=True)
    x_studio_registration_date = fields.Date(string="Registration Date", index=True)
    x_studio_sub_group = fields.Char(string="Sub group")

    # Member Program / Lifecycle Fields
    x_studio_1st_email_non_email = fields.Char(string="1st email - non-email")
    x_studio_aetna_status_live = fields.Boolean(string="Aetna Status Live?", default=False)
    x_studio_app_unique_registered = fields.Selection(
        [("Not selected", "Not selected"), ("Yes", "Yes"), ("No", "No")],
        string="App - UNIQUE Registered",
        default="Not selected",
        index=True,
    )
    x_studio_client = fields.Selection([("Aetna", "Aetna"), ("AXA", "AXA")], string="Client")
    x_studio_do_you_have_children = fields.Selection(
        [("Not selected", "Not selected"), ("Yes", "Yes"), ("No", "No")],
        string="Do you have children?",
    )
    x_studio_dob = fields.Date(string="DOB")
    x_studio_gender = fields.Char(string="Gender")
    x_studio_is_group_talent_trust = fields.Selection(
        [("Talent Trust", "Talent Trust"), ("NOT TT", "NOT TT")],
        string="Is group: Talent Trust?",
    )
    x_studio_nationality = fields.Selection(
        [
            ("Algerian", "Algerian"),
            ("American", "American"),
            ("Angolan", "Angolan"),
            ("Argentine", "Argentine"),
            ("Australian", "Australian"),
        ],
        string="Nationality",
    )
    x_studio_send_launch_sms = fields.Boolean(string="Send Launch SMS")
    x_studio_sms_launch_no = fields.Selection(
        [
            ("Follow-up #1", "Follow-up #1"),
            ("Follow-up #2", "Follow-up #2"),
            ("Follow-up #3", "Follow-up #3"),
            ("Follow-up #4", "Follow-up #4"),
        ],
        string="SMS Launch No.",
    )
    x_studio_status = fields.Selection(
        [("Joiner", "Joiner"), ("Leaver", "Leaver"), ("Existing", "Existing")],
        string="Status",
    )
    x_studio_vhealth90 = fields.Boolean(string="vHealth90")
    x_studio_aetna_consultation = fields.Selection(
        [("Yes", "Yes"), ("No", "No")],
        string="[Aetna] Consultation",
    )
    x_studio_aetna_consultation_video = fields.Selection(
        [("1", "1"), ("2", "2"), ("3", "3"), ("4", "4"), ("5", "5")],
        string="[Aetna] Consultation - Video",
    )
    x_studio_aetna_email_template = fields.Selection(
        [("Template 1", "Invitation"), ("Template 2", "Flu Season")],
        string="Aetna - Email Template",
    )
    x_studio_app_registered = fields.Selection(
        [("Not Selected", "Not Selected"), ("Yes", "Yes"), ("No", "No")],
        string="App - Registered",
        default="Not Selected",
        index=True,
    )
    x_studio_are_you_registered_with_vhealth_by_aetna = fields.Selection(
        [("Yes", "Yes"), ("No", "No")],
        string="Are you registered with vHealth by Aetna?",
    )
    x_studio_created_date_import = fields.Boolean(string="Created Date Import")
    x_studio_family_status = fields.Selection(
        [("Not selected", "Not selected"), ("Family", "Family"), ("Single", "Single"), ("Couple", "Couple")],
        string="Family Status",
    )
    x_studio_invalid_phone_number = fields.Selection(
        [("Yes", "Yes")],
        string="Invalid Phone Number",
    )
    x_studio_member_type = fields.Selection(
        [("Primary", "Primary"), ("Dependent", "Dependent"), ("Unknown", "Unknown")],
        string="Member Type",
    )
    x_studio_not_registered_anymore = fields.Boolean(string="Not registered anymore")
    x_studio_sms_stop_opted_out = fields.Boolean(string="SMS - STOP Opted-out")
    x_studio_sms_status_report = fields.Selection(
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
    x_studio_what_is_your_marital_status = fields.Selection(
        [("Single", "Single"), ("Married", "Married")],
        string="What is your marital status?",
    )
    x_studio_aetna_consultation_call_back = fields.Selection(
        [("1", "1"), ("2", "2"), ("3", "3"), ("4", "4"), ("5", "5")],
        string="[Aetna] Consultation - Call Back",
    )

    # Dependent Fields
    x_studio_dependent_email = fields.Char(string="Dependent Email")
    x_studio_dependent_mobile_number = fields.Char(string="Dependent Mobile Number")
    x_studio_family_member_explicit_consent_1 = fields.Selection(
        [("I Consent", "I Consent")],
        string="Family Member - Explicit consent",
    )
    x_studio_dependent_first_name = fields.Char(string="Dependent First Name")
    x_studio_family_invite_form_url = fields.Char(string="Family Invite Form URL")
    x_studio_is_dependent_from_invite_form = fields.Boolean(string="Is dependent from invite form?")
    x_studio_primary_member_first_name = fields.Char(string="Primary member first name")

    # Uncategorized / Automation Controls
    x_studio_check_for_engagement = fields.Boolean(string="Check for engagement", default=False)
    x_studio_registered_manual_action = fields.Boolean(string="Registered - Manual Action", default=False)
    x_studio_location_us_or_canada = fields.Boolean(string="Location US or Canada?", default=False)

    # Additional Data & Global Fields
    x_studio_registered = fields.Selection([("Yes", "Yes"), ("No", "No")], string="Registered")
    x_studio_email = fields.Char(string="Email")
    x_studio_products = fields.Boolean(string="Products")
    x_studio_family_member_explicit_consent = fields.Boolean(string="Family Member - Explicit consent")
    x_studio_company = fields.Many2one("res.company", string="Company")
    x_studio_company_id = fields.Many2one("res.company", string="Company")
    x_drip_client_code = fields.Char(string="Organization / Client Code")
    x_drip_country = fields.Char(string="Country", index=True)
    x_drip_phone = fields.Char(string="Phone / Mobile")

    workflow_log_ids = fields.One2many("drip.workflow.log", "contact_id", string="Automation History", readonly=True)
    workflow_log_count = fields.Integer(string="Workflow Runs", compute="_compute_workflow_log_count")

    @api.depends("workflow_log_ids")
    def _compute_workflow_log_count(self):
        for rec in self:
            rec.workflow_log_count = len(rec.workflow_log_ids)

    @api.model
    def _get_cohort_group_selection(self):
        presets = ["TH", "MH", "PC", "TH + MH"]
        seen = set()
        options = []
        for val in presets:
            if val not in seen:
                seen.add(val)
                options.append((val, val))
        if "drip.product.mapping" in self.env:
            for prod in self.env["drip.product.mapping"].sudo().search([("cohort_name", "!=", False)]):
                cname = (prod.cohort_name or "").strip()
                if cname and cname not in seen:
                    seen.add(cname)
                    options.append((cname, cname))
        options.append(("__custom__", "Other (Custom)..."))
        return options

    @api.depends("x_studio_cohort_group")
    def _compute_cohort_selection(self):
        valid_keys = {key for key, _label in self._get_cohort_group_selection() if key != "__custom__"}
        for rec in self:
            val = (rec.x_studio_cohort_group or "").strip()
            if not val:
                rec.x_drip_cohort_selection = False
            elif val in valid_keys:
                rec.x_drip_cohort_selection = val
            else:
                rec.x_drip_cohort_selection = "__custom__"

    def _inverse_cohort_selection(self):
        for rec in self:
            sel = rec.x_drip_cohort_selection
            if sel == "__custom__":
                continue
            rec.x_studio_cohort_group = sel or False

    @api.onchange("x_drip_cohort_selection")
    def _onchange_drip_cohort_selection(self):
        for rec in self:
            if rec.x_drip_cohort_selection != "__custom__":
                rec.x_studio_cohort_group = rec.x_drip_cohort_selection or False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals["x_studio_aetna_language"] = normalize_aetna_language(vals.get("x_studio_aetna_language"))
        contacts = super().create(vals_list)
        if contacts and not self.env.context.get("skip_drip_workflows") and "drip.workflow" in self.env:
            self.env["drip.workflow"].sudo()._handle_contact_created(contacts, vals_list=vals_list)
        if contacts and not self.env.context.get("skip_drip_list_rules") and "drip.mailing.list.rule" in self.env:
            self.env["drip.mailing.list.rule"].sudo()._sync_rules_on_contact_write(contacts)
        return contacts

    def write(self, vals):
        if "x_studio_aetna_language" in vals:
            vals = dict(vals)
            vals["x_studio_aetna_language"] = normalize_aetna_language(vals["x_studio_aetna_language"])

        run_wf = bool(self and not self.env.context.get("skip_drip_workflows") and "drip.workflow" in self.env)
        before_map = {}
        before_list_map = {}
        written_keys = set(vals.keys())

        if run_wf:
            Workflow = self.env["drip.workflow"].sudo()
            watched_fields = Workflow._get_watched_field_names() & written_keys
            if watched_fields:
                for rec in self.sudo():
                    before_map[rec.id] = {f: rec[f] for f in watched_fields if f in rec._fields}
            if ("list_ids" in written_keys or "subscription_ids" in written_keys) and Workflow._has_active_triggers(("list_add", "list_remove")):
                for rec in self.sudo():
                    before_list_map[rec.id] = set(rec.list_ids.ids)

        res = super().write(vals)

        if run_wf:
            Workflow = self.env["drip.workflow"].sudo()
            if before_map:
                Workflow._handle_field_changes(before_map, written_keys)
            if before_list_map:
                Workflow._handle_list_changes(before_list_map)

        if (
            self
            and not self.env.context.get("skip_drip_list_rules")
            and "drip.mailing.list.rule" in self.env
            and not written_keys <= {"list_ids", "subscription_ids", "last_opened_datetime", "last_clicked_datetime", "last_replied_datetime"}
        ):
            self.env["drip.mailing.list.rule"].sudo()._sync_rules_on_contact_write(self)

        return res

    @api.model
    def get_views(self, views, options=None):
        """Auto-clean orphaned legacy views from uninstalled vhealth module before parsing."""
        self.env["drip.setup.wizard"].sudo()._ensure_clean_legacy_views()
        return super().get_views(views, options=options)

    def _get_landing_token(self):
        """Return a deterministic HMAC-SHA256 token for signing landing-page links for this contact."""
        self.ensure_one()
        secret = (get_config_param(self.env, "database.secret", "drip-landing-secret") or "drip-landing-secret").encode("utf-8")
        msg = f"drip_lp:{self.id}".encode("utf-8")
        return hmac.new(secret, msg, hashlib.sha256).hexdigest()[:32]

    def _verify_landing_token(self, token):
        self.ensure_one()
        if not token:
            return False
        return hmac.compare_digest(self._get_landing_token(), str(token).strip())

    def _get_landing_url(self, page_type, fallback_slug, client=None):
        self.ensure_one()
        Page = self.env["drip.landing.page"].sudo()
        client_val = (client if client is not None else (self.x_studio_sub_client or self.x_studio_client or "")).strip()
        page = Page._find_page(page_type=page_type, client_code=client_val)
        if page:
            return page._build_public_url(contact=self, client=client_val or None)
        base = (get_config_param(self.env, "web.base.url") or "").strip().rstrip("/")
        path = f"/vhealth/{fallback_slug}?cid={self.id}&tok={self._get_landing_token()}"
        if client_val:
            path += f"&client={quote_plus(client_val)}"
        return f"{base}{path}" if base else path

    def get_stop_register_url(self):
        return self._get_landing_url("stop_register", "stop-register")

    def get_family_invite_url(self, client=None):
        return self._get_landing_url("invite_family", "invite-family", client=client)

    def get_info_landing_url(self, client=None):
        return self._get_landing_url("info", "info", client=client)
