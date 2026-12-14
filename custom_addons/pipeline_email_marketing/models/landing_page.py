from datetime import timedelta
import hmac
import hashlib
import logging
import re
from urllib.parse import quote_plus

from odoo import api, fields, models, tools, _
from odoo.exceptions import UserError, ValidationError
from .config_utils import get_config_param
from .imports import _get_or_create_list

_logger = logging.getLogger(__name__)

DEFAULT_PRIVACY_POLICY_URL = "https://vhealth-teladochealth.com/en/disclaimer"


def _slugify(value):
    clean = re.sub(r"[^a-z0-9-]+", "-", (value or "").strip().lower()).strip("-")
    return clean or "page"


def _default_info_body_html():
    return """
<div class="vhealth-lp-info">
    <section class="py-5 bg-white">
        <div class="container">
            <div class="text-center mb-4">
                <a href="https://spe5.app.link/vHealth" target="_blank" rel="noopener noreferrer">
                    <img src="/pipeline_email_marketing/static/src/img/email/20-vH_0395-New-App-Tile-1024x1024.png"
                         alt="vHealth Worldwide App" width="120" style="border-radius: 22px;"/>
                </a>
                <h2 class="mt-4 fw-bold" style="color: #2f2933;">Join vHealth and talk to a doctor anytime, anywhere</h2>
            </div>
            <div class="row align-items-center g-4 mt-2">
                <div class="col-lg-7 text-center">
                    <div class="ratio ratio-16x9 shadow-sm rounded overflow-hidden">
                        <iframe src="https://player.vimeo.com/video/487252154" allowfullscreen="allowfullscreen" title="What is vHealth Worldwide?"></iframe>
                    </div>
                </div>
                <div class="col-lg-5 fs-5" style="color: #444; line-height: 1.65;">
                    <p>At Aetna, we understand that busy schedules and changing environments mean it’s not always easy to manage your health.</p>
                    <p>So we created vHealth, giving you <strong>access to doctors 24 hours a day</strong>, from wherever you are in the world.</p>
                    <p>This benefit is <strong>free for you and all eligible family members</strong> to use, as often as you like.</p>
                    <p class="mb-0">So, if you’re too busy to get to the doctors, have a child at home whom you don’t want to take out, or you have an issue however small that’s been niggling away, then you can use vHealth.</p>
                </div>
            </div>
        </div>
    </section>

    <section class="py-5" style="background-color: #ebe2ef;">
        <div class="container">
            <h3 class="text-center mb-5 fw-semibold" style="color: #2f2933;">We invite you to register now, so you have access when you need us:</h3>
            <div class="row g-4">
                <div class="col-md-3 col-sm-6">
                    <div class="d-flex align-items-start gap-3">
                        <img src="/pipeline_email_marketing/static/src/img/landing/vHealth_icon_JOIN.png" alt="Join" width="41"/>
                        <div>
                            <h5 class="text-uppercase fw-bold">JOIN</h5>
                            <p class="mb-0">Download '<strong>vHealth Worldwide</strong>' in the <a href="https://apps.apple.com/app/vhealth-worldwide/id1297950853" target="_blank" rel="noopener noreferrer">App Store</a> or <a href="https://play.google.com/store/apps/details?id=com.aetna.vhealth" target="_blank" rel="noopener noreferrer">Google Play</a>; or visit our website <a href="https://vhealth-teladochealth.com" target="_blank" rel="noopener noreferrer">here</a>.</p>
                        </div>
                    </div>
                </div>
                <div class="col-md-3 col-sm-6">
                    <div class="d-flex align-items-start gap-3">
                        <img src="/pipeline_email_marketing/static/src/img/landing/vHealth_icon_CLICK.png" alt="Click" width="41"/>
                        <div>
                            <h5 class="text-uppercase fw-bold">CLICK</h5>
                            <p class="mb-0">Click on "<strong>Don't have an account?</strong>"</p>
                        </div>
                    </div>
                </div>
                <div class="col-md-3 col-sm-6">
                    <div class="d-flex align-items-start gap-3">
                        <img src="/pipeline_email_marketing/static/src/img/landing/vHealth_icon_ENTER.png" alt="Enter" width="41"/>
                        <div>
                            <h5 class="text-uppercase fw-bold">ENTER</h5>
                            <p class="mb-1">Enter your access code</p>
                            <p class="small text-muted mb-1">Your access code can be found in your invitation email.</p>
                            <p class="small text-muted mb-0">Contact your Plan Administrator, or <a href="mailto:vHealth@aetna.com">vHealth@aetna.com</a> if you cannot locate your access code.</p>
                        </div>
                    </div>
                </div>
                <div class="col-md-3 col-sm-6">
                    <div class="d-flex align-items-start gap-3">
                        <img src="/pipeline_email_marketing/static/src/img/landing/vHealth_icon_SHARE.png" alt="Share" width="41"/>
                        <div>
                            <h5 class="text-uppercase fw-bold">SHARE</h5>
                            <p class="mb-0">Share access code with eligible family members to extend coverage.</p>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    </section>

    <section class="py-4" style="background-color: #8546a0;">
        <div class="container">
            <div class="row g-3 text-center align-items-center">
                <div class="col-md-4">
                    <a href="https://apps.apple.com/app/vhealth-worldwide/id1297950853" target="_blank" rel="noopener noreferrer">
                        <img src="/pipeline_email_marketing/static/src/img/landing/download-app-store.png" alt="vHealth Worldwide - iOS App" width="230"/>
                    </a>
                </div>
                <div class="col-md-4">
                    <a href="https://play.google.com/store/apps/details?id=com.aetna.vhealth" target="_blank" rel="noopener noreferrer">
                        <img src="/pipeline_email_marketing/static/src/img/landing/download-google-play.png" alt="vHealth Worldwide - Google Play" width="230"/>
                    </a>
                </div>
                <div class="col-md-4">
                    <a href="https://vhealth-teladochealth.com" target="_blank" rel="noopener noreferrer">
                        <img src="/pipeline_email_marketing/static/src/img/landing/vhealth-access-via-website_large-v3.png" alt="vHealth Online Portal" width="230"/>
                    </a>
                </div>
            </div>
        </div>
    </section>

    <section class="py-5" style="background-color: #ebe2ef;">
        <div class="container">
            <div class="row g-5 text-center">
                <div class="col-md-6">
                    <img src="/pipeline_email_marketing/static/src/img/landing/icon-english-spanish.png" alt="Multilingual Doctors" width="130" class="mb-3"/>
                    <h4>Multilingual Doctors</h4>
                    <p>Video consultations are available in English and Spanish. Telephone consultations are available in a wide range of languages.</p>
                </div>
                <div class="col-md-6">
                    <img src="/pipeline_email_marketing/static/src/img/landing/icon-international-care.png" alt="International Level of Care" width="130" class="mb-3"/>
                    <h4>International Level of Care</h4>
                    <p>Receive consistent advice you can trust from our global team of doctors.</p>
                </div>
                <div class="col-md-6">
                    <img src="/pipeline_email_marketing/static/src/img/landing/icon-day-night.png" alt="Day &amp; Night" width="130" class="mb-3"/>
                    <h4>Day &amp; Night</h4>
                    <p>Our doctors are on standby to provide advice and support, 24 hours a day, 365 days a year.</p>
                </div>
                <div class="col-md-6">
                    <img src="/pipeline_email_marketing/static/src/img/landing/icon-home-away.png" alt="Home &amp; Away" width="130" class="mb-3"/>
                    <h4>Home &amp; Away</h4>
                    <p>Connect to a doctor from the comfort of your living room, hotel or office.</p>
                </div>
                <div class="col-md-6">
                    <img src="/pipeline_email_marketing/static/src/img/landing/icon-safe-sound.png" alt="Safe &amp; Sound" width="130" class="mb-3"/>
                    <h4>Safe &amp; Sound</h4>
                    <p>Your medical information is stored securely on the app. Access your prescriptions, referrals and treatment plans at the touch of a button.</p>
                </div>
                <div class="col-md-6">
                    <img src="/pipeline_email_marketing/static/src/img/landing/icon-health-wellbeing.png" alt="Health &amp; Wellbeing" width="130" class="mb-3"/>
                    <h4>Health &amp; Wellbeing</h4>
                    <p>Our doctors will advise you on all aspects of your mental and physical wellbeing, including stress, sleep and diet.</p>
                </div>
                <div class="col-md-6">
                    <img src="/pipeline_email_marketing/static/src/img/landing/icon-impartial-independent.png" alt="Impartial &amp; Independent" width="130" class="mb-3"/>
                    <h4>Impartial &amp; Independent</h4>
                    <p>vHealth is run independently of Aetna, so any information you share during a consultation will not affect your policy.</p>
                </div>
                <div class="col-md-6">
                    <img src="/pipeline_email_marketing/static/src/img/landing/icon-free-unlimited.png" alt="Free &amp; Unlimited" width="130" class="mb-3"/>
                    <h4>Free &amp; Unlimited</h4>
                    <p>Free access also extends to your loved ones. Any plan dependents over the age of 18 can register for their own account. You can book for plan dependents under the age of 18 using your own account.</p>
                </div>
            </div>
        </div>
    </section>

    <section class="py-5 bg-white text-center">
        <div class="container">
            <h4 class="mb-4">If you have any questions, or can't download the app, please contact us via:</h4>
            <p class="mb-1"><strong>Call</strong></p>
            <p class="mb-1">UK <a href="tel:00442034992851"><strong>+44 (0) 20 3499 2851</strong></a></p>
            <p class="mb-3">USA <a href="tel:0018572563784"><strong>+1 (0) 8572 563 784</strong></a></p>
            <p class="mb-1"><strong>Email</strong></p>
            <p class="mb-0"><a href="mailto:vhealth@teladochealth.com"><strong>vhealth@teladochealth.com</strong></a></p>
        </div>
    </section>
</div>
""".strip()


def _default_invite_body_html():
    return """
<section class="py-5 text-white" style="background-image: linear-gradient(rgba(40, 20, 58, 0.45), rgba(40, 20, 58, 0.55)), url('/pipeline_email_marketing/static/src/img/landing/am-aetna-bg-2.jpg'); background-size: cover; background-position: center;">
    <div class="container py-3">
        <div class="mb-3">
            <img src="/pipeline_email_marketing/static/src/img/email/20-vH_0395-New-App-Tile-1024x1024.png" alt="vHealth" width="108" style="border-radius: 20px;"/>
        </div>
        <div class="mb-3">
            <img src="/pipeline_email_marketing/static/src/img/landing/vhealth-invite-family-text_light-v2.png" alt="vHealth by Aetna - it's good to share" style="max-width: 100%; width: 680px;"/>
        </div>
        <div class="col-lg-8 px-0 fs-5">
            <p>vHealth is available to all family members covered by your Aetna Plan. Invite them to register using the short form below, and they’ll also receive free, uncapped appointments with doctors anytime, anywhere.</p>
            <p class="mb-0">Please note, it is not necessary to register accounts for family members under 18 years. You may book an appointment for children using your own account.</p>
        </div>
    </div>
</section>
""".strip()


def _default_stop_register_body_html():
    return """
<section class="min-vh-100 d-flex align-items-center justify-content-center text-white text-center" style="background-image: linear-gradient(rgba(38, 22, 54, 0.55), rgba(38, 22, 54, 0.65)), url('/pipeline_email_marketing/static/src/img/landing/vHealth_header-image.jpg'); background-size: cover; background-position: 43% 50%;">
    <div class="container py-5">
        <div class="mb-4">
            <img src="/pipeline_email_marketing/static/src/img/email/20-vH_0395-New-App-Tile-1024x1024.png" alt="vHealth (Worldwide)" width="150" style="border-radius: 28px;"/>
        </div>
        <h1 class="display-5 fw-bold mb-3">Thanks for letting us know.</h1>
        <h4 class="fw-normal opacity-90">You won't be asked to register for the vHealth App anymore.</h4>
    </div>
</section>
""".strip()


class DripLandingPage(models.Model):
    _name = "drip.landing.page"
    _description = "Email Marketing Landing Page"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "sequence asc, id asc"

    name = fields.Char(string="Page Name", required=True, tracking=True)
    active = fields.Boolean(default=True, tracking=True)
    sequence = fields.Integer(default=10)
    slug = fields.Char(
        string="URL Slug",
        required=True,
        index=True,
        copy=False,
        help="Public path under /vhealth/<slug> (e.g. 'info', 'invite-family', 'stop-register').",
    )
    page_type = fields.Selection(
        [
            ("info", "Information / App Download Page"),
            ("invite_family", "Family Invite Form Page"),
            ("stop_register", "Stop Registration Reminders Page"),
            ("custom", "Custom Landing Page"),
        ],
        string="Page Type",
        required=True,
        default="custom",
        tracking=True,
    )
    client_code = fields.Char(
        string="Client Code Override",
        index=True,
        help="Optional client identifier matched via ?client=... query parameter.",
    )
    custom_base_url = fields.Char(
        string="Custom Base URL (Optional)",
        help="Optional domain override (e.g. https://info.vhealth-teladochealth.com). Leave blank to use Odoo's base URL (e.g. https://teladoc.skysize.io).",
    )
    public_url = fields.Char(string="Public URL", compute="_compute_public_url")

    hero_title = fields.Char(string="Page Title / Meta Title")
    hero_subtitle = fields.Text(string="Subtitle")
    body_html = fields.Html(
        string="Page Content (English)",
        sanitize=False,
        sanitize_tags=False,
        sanitize_attributes=False,
        sanitize_style=False,
    )
    body_html_es = fields.Html(
        string="Page Content (Spanish, Optional)",
        sanitize=False,
        sanitize_tags=False,
        sanitize_attributes=False,
        sanitize_style=False,
    )

    # Family Invite Form Configuration
    privacy_policy_url = fields.Char(
        string="Privacy Policy URL",
        default=DEFAULT_PRIVACY_POLICY_URL,
        help="URL opened by the 'here' Privacy Policy link inside the Invite Family consent notice.",
    )
    form_heading_primary = fields.Char(string="Primary Section Heading", default="Your Information")
    form_heading_dependent = fields.Char(string="Family Member Section Heading", default="Your Family Member's Information")
    submit_button_label = fields.Char(string="Submit Button Label", default="Confirm and send invite")
    thank_you_title = fields.Char(string="Confirmation Title", default="Your family member has been invited!")
    thank_you_message = fields.Html(
        string="Confirmation Message",
        sanitize=False,
        default="<p>We have sent an invitation email to your family member with instructions on how to register for vHealth.</p><p>Want to invite another eligible family member over 18? Use the button below to submit another invitation.</p>",
    )
    family_invite_template_id = fields.Many2one(
        "mailing.mailing",
        string="Family Invite Email Template",
        domain="[('is_template', '=', True)]",
        ondelete="set null",
        help="Template sent automatically to the invited family member (e.g. 'vHealth Worldwide - Family Invited').",
    )
    auto_send_invite_email = fields.Boolean(
        string="Send Family Invite Email Automatically",
        default=True,
    )

    # Stop Register Configuration
    stop_register_update_fields = fields.Boolean(
        string="Mark Contact Registered & Stop Reminders",
        default=True,
        help="Updates App Registered, App UNIQUE Registered, Are you registered with vHealth by Aetna?, and Not registered anymore.",
    )
    stop_register_list_ids = fields.Many2many(
        "mailing.list",
        "drip_landing_stop_register_list_rel",
        "page_id",
        "list_id",
        string="Add Contact to Lists",
        help="Contacts clicking Stop Register are automatically added to these mailing lists in addition to configured rules.",
    )

    view_count = fields.Integer(string="Page Views", readonly=True, default=0)
    submission_count = fields.Integer(string="Submissions / Triggers", compute="_compute_submission_count")
    submission_ids = fields.One2many("drip.landing.submission", "landing_page_id", string="Submissions")

    @api.constrains("slug", "client_code")
    def _check_unique_slug(self):
        for rec in self:
            domain = [
                ("id", "!=", rec.id),
                ("slug", "=", rec.slug),
                ("client_code", "=", rec.client_code or False),
            ]
            if self.search_count(domain):
                raise ValidationError(_("Landing page slug '%s' must be unique per client code.") % rec.slug)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("slug"):
                vals["slug"] = _slugify(vals["slug"])
            elif vals.get("name"):
                vals["slug"] = _slugify(vals["name"])
        return super().create(vals_list)

    def write(self, vals):
        if "slug" in vals and vals["slug"]:
            vals = dict(vals)
            vals["slug"] = _slugify(vals["slug"])
        return super().write(vals)

    def _get_base_url(self):
        self.ensure_one()
        custom = (self.custom_base_url or "").strip().rstrip("/")
        if custom and custom.startswith(("http://", "https://")):
            return custom
        return (get_config_param(self.env, "web.base.url") or "").strip().rstrip("/")

    def _build_public_url(self, contact=None, client=None):
        self.ensure_one()
        base = self._get_base_url()
        path = f"/vhealth/{self.slug}"
        url = f"{base}{path}" if base else path
        params = []
        if contact:
            params.append(f"cid={contact.id}")
            params.append(f"tok={contact._get_landing_token()}")
        effective_client = client or self.client_code
        if effective_client:
            params.append(f"client={quote_plus(str(effective_client).strip())}")
        if params:
            url = f"{url}?{'&'.join(params)}"
        return url

    @api.depends("slug", "client_code", "custom_base_url")
    def _compute_public_url(self):
        base_default = (get_config_param(self.env, "web.base.url") or "").strip().rstrip("/")
        for rec in self:
            base = (rec.custom_base_url or "").strip().rstrip("/")
            if not base.startswith(("http://", "https://")):
                base = base_default
            path = f"/vhealth/{rec.slug or ''}"
            url = f"{base}{path}" if base else path
            if rec.client_code:
                url = f"{url}?client={quote_plus(rec.client_code.strip())}"
            rec.public_url = url

    @api.depends("submission_ids")
    def _compute_submission_count(self):
        for rec in self:
            rec.submission_count = len(rec.submission_ids)

    def action_open_public_url(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_url",
            "url": self.public_url,
            "target": "new",
        }

    def action_view_submissions(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Submissions: %s") % self.name,
            "res_model": "drip.landing.submission",
            "view_mode": "list,form",
            "domain": [("landing_page_id", "=", self.id)],
            "context": {"default_landing_page_id": self.id},
        }

    @api.model
    def _find_page(self, slug=None, page_type=None, client_code=None):
        Page = self.sudo()
        clean_client = (client_code or "").strip()
        if slug:
            clean_slug = _slugify(slug)
            if clean_client:
                rec = Page.search([("active", "=", True), ("slug", "=", clean_slug), ("client_code", "=ilike", clean_client)], limit=1)
                if rec:
                    return rec
            rec = Page.search([("active", "=", True), ("slug", "=", clean_slug), ("client_code", "=", False)], limit=1)
            if rec:
                return rec
            rec = Page.search([("active", "=", True), ("slug", "=", clean_slug)], limit=1)
            if rec:
                return rec
        if page_type:
            if clean_client:
                rec = Page.search([("active", "=", True), ("page_type", "=", page_type), ("client_code", "=ilike", clean_client)], limit=1)
                if rec:
                    return rec
            rec = Page.search([("active", "=", True), ("page_type", "=", page_type)], limit=1)
            if rec:
                return rec
        return Page.browse()

    def _find_family_invite_template(self):
        self.ensure_one()
        if self.family_invite_template_id:
            return self.family_invite_template_id.sudo()
        Mailing = self.env["mailing.mailing"].sudo()
        for domain in (
            [("is_template", "=", True), ("drip_report_category", "=", "family_invite")],
            [("is_template", "=", True), ("subject", "ilike", "family invited")],
            [("is_template", "=", True), ("subject", "ilike", "family")],
        ):
            tmpl = Mailing.search(domain, limit=1)
            if tmpl:
                return tmpl
        return Mailing.browse()

    def _send_family_invite_email(self, dependent_contact, primary_first_name=""):
        self.ensure_one()
        if not self.auto_send_invite_email or not dependent_contact:
            return self.env["mailing.mailing"]

        Mailing = self.env["mailing.mailing"].sudo()
        template = self._find_family_invite_template()
        invite_list = _get_or_create_list(self.env, "Family Invited")
        if invite_list not in dependent_contact.list_ids:
            dependent_contact.write({"list_ids": [(4, invite_list.id)]})

        mailing_model_id = (
            self.env.ref("mass_mailing.model_mailing_list", raise_if_not_found=False)
            or self.env["ir.model"]._get("mailing.list")
        )
        mail_server = (
            (template.mail_server_id if template else False)
            or self.env["ir.mail_server"].sudo().search([("active", "=", True)], order="sequence", limit=1)
        )
        email_from = (
            (template and template.email_from and template.email_from.strip())
            or (mail_server and mail_server.from_filter and "@" in mail_server.from_filter and mail_server.from_filter.strip())
            or (self.env.company and self.env.company.email_formatted)
            or (self.env.company and self.env.company.email)
            or "info@vhealth-teladochealth.com"
        )
        reply_to = (template and template.reply_to) or email_from

        common_vals = {
            "email_from": email_from,
            "is_template": False,
            "keep_archives": True,
            "mailing_model_id": mailing_model_id.id,
            "contact_list_ids": [(6, 0, [invite_list.id])],
            "mailing_domain": repr([("id", "=", dependent_contact.id)]),
            "drip_report_category": "family_invite",
            "schedule_type": "now",
            "schedule_date": False,
            "reply_to": reply_to,
        }
        if mail_server:
            common_vals["mail_server_id"] = mail_server.id

        if template:
            common_vals["subject"] = template.subject or _("You've been invited to vHealth")
            common_vals["drip_internal_name"] = template.drip_internal_name or "vHealth Worldwide - Family Invited"
            common_vals["drip_display_subject"] = template.drip_display_subject or common_vals["subject"]
            common_vals["drip_audience_tag"] = template.drip_audience_tag or False
            common_vals["reply_to_mode"] = template.reply_to_mode or "new"
            new_mailing = template.copy(default=common_vals)
        else:
            inviter = primary_first_name or dependent_contact.x_studio_primary_member_first_name or _("A family member")
            dep_name = dependent_contact.first_name or dependent_contact.name or ""
            access = dependent_contact.x_studio_aetna_access_code or ""
            access_line = f"<p>Your Access Code: <strong>{tools.html_escape(access)}</strong></p>" if access else ""
            fallback_html = (
                f"<p>Hi {tools.html_escape(dep_name)},</p>"
                f"<p>{tools.html_escape(inviter)} has invited you to register for vHealth Worldwide.</p>"
                f"{access_line}"
                "<p>Download the vHealth Worldwide app or visit "
                "<a href='https://vhealth-teladochealth.com'>vhealth-teladochealth.com</a> to get started.</p>"
            )
            common_vals.update({
                "subject": _("You've been invited to vHealth"),
                "drip_internal_name": "vHealth Worldwide - Family Invited",
                "body_arch": fallback_html,
                "body_html": fallback_html,
            })
            new_mailing = Mailing.create(common_vals)

        try:
            with self.env.cr.savepoint():
                new_mailing.action_launch()
        except Exception:
            try:
                with self.env.cr.savepoint():
                    new_mailing.action_put_in_queue()
            except Exception as exc:
                _logger.warning("Could not queue family invite mailing %s: %s", new_mailing.id, exc)
                return new_mailing

        try:
            with self.env.cr.savepoint():
                try:
                    new_mailing.action_send_mail([dependent_contact.id])
                except TypeError:
                    new_mailing.action_send_mail()
                mails = self.env["mail.mail"].sudo().search([
                    ("mailing_id", "=", new_mailing.id),
                    ("state", "=", "outgoing"),
                ])
                if mails:
                    try:
                        mails.send(raise_exception=False)
                    except TypeError:
                        mails.send()
                if not new_mailing._get_remaining_recipients() and new_mailing.state in ("draft", "in_queue", "sending"):
                    new_mailing.write({"state": "done", "sent_date": fields.Datetime.now()})
        except Exception as exc:
            _logger.warning("Synchronous family invite email dispatch warning (mailing %s): %s", new_mailing.id, exc)

        return new_mailing

    def _log_stop_register_submission(self, contact, source_url="", client_param=""):
        self.ensure_one()
        Submission = self.env["drip.landing.submission"].sudo()
        recent_cutoff = fields.Datetime.now() - timedelta(seconds=60)
        recent_sub = Submission.search([
            ("landing_page_id", "=", self.id),
            ("submission_type", "=", "stop_register"),
            ("primary_contact_id", "=", contact.id),
            ("create_date", ">=", recent_cutoff),
        ], limit=1)
        if recent_sub:
            return recent_sub
        return Submission.create({
            "landing_page_id": self.id,
            "submission_type": "stop_register",
            "primary_contact_id": contact.id,
            "primary_email": contact.email,
            "primary_first_name": contact.first_name or contact.x_studio_first_name or contact.name,
            "source_url": source_url or self.public_url,
            "client_param": client_param or "",
            "state": "done",
        })

    def _process_stop_register(self, contact, source_url="", client_param=""):
        self.ensure_one()
        Submission = self.env["drip.landing.submission"].sudo()
        ListRule = self.env["drip.mailing.list.rule"].sudo()
        List = self.env["mailing.list"].sudo()

        if not contact or not contact.exists():
            return Submission.browse()

        effective_url = source_url or self.public_url or "/vhealth/stop-register"
        wf_handled = False
        has_stop_wf = False
        if "drip.workflow" in self.env:
            Workflow = self.env["drip.workflow"].sudo()
            has_stop_wf = bool(Workflow.with_context(active_test=False).search_count([("code", "=", "wf_aetna_stop_register")]))
            wf_handled = bool(Workflow._handle_url_visit(contact, url=effective_url))

        # Only run legacy hardcoded fallback when no configurable Stop Register workflow is defined
        if not wf_handled and not has_stop_wf:
            if self.stop_register_update_fields:
                contact.sudo().write({
                    "x_studio_app_registered": "Yes",
                    "x_studio_app_unique_registered": "Yes",
                    "x_studio_are_you_registered_with_vhealth_by_aetna": "Yes",
                    "x_studio_not_registered_anymore": True,
                })

            ListRule._sync_contact_membership(contact)

            target_lists = self.stop_register_list_ids.sudo()
            for list_name in ("Members who are already registered (work/personal)", "All REGISTERED members"):
                lst = List.search([("name", "=ilike", list_name)], limit=1)
                if not lst:
                    lst = _get_or_create_list(self.env, list_name)
                target_lists |= lst

            if target_lists:
                contact.sudo().write({"list_ids": [(4, lst.id) for lst in target_lists]})

        return self._log_stop_register_submission(contact, source_url=effective_url, client_param=client_param)

    def _process_family_invite_submission(self, form_data, source_url="", client_param="", primary_contact=None):
        self.ensure_one()
        Contact = self.env["mailing.contact"].sudo()
        ListRule = self.env["drip.mailing.list.rule"].sudo()
        Submission = self.env["drip.landing.submission"].sudo()

        primary_first = (form_data.get("primary_first_name") or "").strip()
        primary_email_raw = (form_data.get("primary_email") or "").strip()
        dependent_first = (form_data.get("dependent_first_name") or "").strip()
        dependent_email_raw = (form_data.get("dependent_email") or "").strip()
        dependent_phone = (form_data.get("dependent_phone") or "").strip()
        consent_raw = str(form_data.get("consent") or "").strip().lower()
        consent_given = consent_raw in ("1", "true", "yes", "on", "i consent")

        primary_email = (tools.email_normalize(primary_email_raw, strict=False) or primary_email_raw).strip().lower()
        dependent_email = (tools.email_normalize(dependent_email_raw, strict=False) or dependent_email_raw).strip().lower()

        if not primary_first:
            raise ValidationError(_("Please enter your first name."))
        if not primary_email or "@" not in primary_email:
            raise ValidationError(_("Please enter a valid email address for yourself."))
        if not dependent_first:
            raise ValidationError(_("Please enter your family member's first name."))
        if not dependent_email or "@" not in dependent_email:
            raise ValidationError(_("Please enter a valid email address for your family member."))
        if not consent_given:
            raise ValidationError(_("Please confirm explicit consent before sending the invite."))

        if not primary_contact or not primary_contact.exists():
            primary_contact = Contact.search([("email", "=ilike", primary_email)], limit=1)

        if primary_contact and primary_contact.exists():
            p_updates = {
                "x_studio_dependent_first_name": dependent_first,
                "x_studio_dependent_email": dependent_email,
            }
            if dependent_phone:
                p_updates["x_studio_dependent_mobile_number"] = dependent_phone
            if not primary_contact.x_studio_primary_member_first_name:
                p_updates["x_studio_primary_member_first_name"] = primary_first
            primary_contact.write(p_updates)

        dependent = Contact.search([("email", "=ilike", dependent_email)], limit=1)
        dep_vals = {
            "first_name": dependent_first,
            "x_studio_first_name": dependent_first,
            "email": dependent_email,
            "x_studio_primary_member_first_name": primary_first,
            "x_studio_is_dependent_from_invite_form": True,
            "x_studio_member_type": "Dependent",
            "x_studio_vhealth_contact": True,
            "x_studio_aetna_member_status": "Eligible",
            "x_studio_family_member_explicit_consent": True,
            "x_studio_family_member_explicit_consent_1": "I Consent",
            "x_studio_family_invite_form_url": source_url or self.public_url,
        }
        if not dependent or not dependent.name or "@" in dependent.name:
            dep_vals["name"] = dependent_first
        if dependent_phone:
            dep_vals["x_drip_phone"] = dependent_phone

        if primary_contact and primary_contact.exists():
            inherit_fields = (
                "x_studio_aetna_access_code",
                "x_studio_client",
                "x_studio_sub_client",
                "x_studio_sub_group",
                "x_studio_cohort_group",
                "x_studio_aetna_language",
                "x_drip_country",
            )
            for fname in inherit_fields:
                if primary_contact[fname] and (not dependent or not dependent[fname]):
                    dep_vals[fname] = primary_contact[fname]
            if primary_contact.country_id and (not dependent or not dependent.country_id):
                dep_vals["country_id"] = primary_contact.country_id.id
            if primary_contact.x_studio_products_2 and (not dependent or not dependent.x_studio_products_2):
                dep_vals["x_studio_products_2"] = [(4, p.id) for p in primary_contact.x_studio_products_2]

        if client_param and not dep_vals.get("x_studio_sub_client") and (not dependent or not dependent.x_studio_sub_client):
            dep_vals["x_studio_sub_client"] = client_param

        if dependent:
            dependent.write(dep_vals)
        else:
            dependent = Contact.create(dep_vals)

        ListRule._sync_contact_membership(dependent)

        invite_mailing = self._send_family_invite_email(dependent, primary_first_name=primary_first)

        return Submission.create({
            "landing_page_id": self.id,
            "submission_type": "invite_family",
            "primary_contact_id": primary_contact.id if primary_contact else False,
            "primary_email": primary_email,
            "primary_first_name": primary_first,
            "dependent_contact_id": dependent.id,
            "dependent_first_name": dependent_first,
            "dependent_email": dependent_email,
            "dependent_phone": dependent_phone,
            "consent_given": True,
            "source_url": source_url or self.public_url,
            "client_param": client_param or "",
            "invite_mailing_id": invite_mailing.id if invite_mailing else False,
            "state": "done",
        })

    @api.model
    def _ensure_default_landing_pages_and_rules(self):
        """Idempotently seed the 3 standard landing pages and SharpSpring-parity registered rule."""
        List = self.env["mailing.list"].sudo()
        Rule = self.env["drip.mailing.list.rule"].sudo()
        Page = self.sudo()

        # 1. Ensure 'Members who are already registered (work/personal)' list & rule
        reg_list_name = "Members who are already registered (work/personal)"
        reg_list = List.search([("name", "=ilike", reg_list_name)], limit=1)
        if not reg_list:
            reg_list = List.create({"name": reg_list_name})
        rule = Rule.search([("name", "=ilike", reg_list_name)], limit=1)
        if not rule:
            Rule.create({
                "name": reg_list_name,
                "sequence": 25,
                "mailing_list_id": reg_list.id,
                "default_list_name": reg_list_name,
                "require_active_member": False,
                "filter_domain": "[('x_studio_are_you_registered_with_vhealth_by_aetna', '=', 'Yes'), ('x_studio_client', '=', 'Aetna')]",
                "auto_assign_on_import": True,
                "sync_removals_on_import": True,
                "remove_non_matching_on_rebuild": True,
                "description": "List of all Aetna users who have registered to the vHealth App",
            })

        # 2. Seed the 3 default landing pages if missing
        defaults = [
            {
                "name": "vHealth Info Landing Page",
                "slug": "info",
                "sequence": 10,
                "page_type": "info",
                "hero_title": "Join vHealth and talk to a doctor anytime, anywhere",
                "body_html": _default_info_body_html(),
            },
            {
                "name": "Invite Family Member",
                "slug": "invite-family",
                "sequence": 20,
                "page_type": "invite_family",
                "hero_title": "vHealth by Aetna - Invite Family",
                "privacy_policy_url": DEFAULT_PRIVACY_POLICY_URL,
                "body_html": _default_invite_body_html(),
            },
            {
                "name": "Stop Registration Reminders",
                "slug": "stop-register",
                "sequence": 30,
                "page_type": "stop_register",
                "hero_title": "Thanks for letting us know",
                "body_html": _default_stop_register_body_html(),
                "stop_register_update_fields": True,
                "stop_register_list_ids": [(6, 0, [reg_list.id])],
            },
        ]
        for vals in defaults:
            if not Page.search([("slug", "=", vals["slug"]), ("client_code", "=", False)], limit=1):
                Page.create(vals)

        if "drip.workflow" in self.env:
            self.env["drip.workflow"].sudo()._ensure_default_workflows()


class DripLandingSubmission(models.Model):
    _name = "drip.landing.submission"
    _description = "Landing Page Submission & Action Log"
    _order = "id desc"

    landing_page_id = fields.Many2one("drip.landing.page", string="Landing Page", required=True, ondelete="cascade", index=True)
    submission_type = fields.Selection(
        [("invite_family", "Family Invite Form"), ("stop_register", "Stop Register Click")],
        string="Action Type",
        required=True,
    )
    primary_contact_id = fields.Many2one("mailing.contact", string="Primary Contact", ondelete="set null")
    primary_first_name = fields.Char(string="Primary First Name")
    primary_email = fields.Char(string="Primary Email")

    dependent_contact_id = fields.Many2one("mailing.contact", string="Dependent Contact", ondelete="set null")
    dependent_first_name = fields.Char(string="Dependent First Name")
    dependent_email = fields.Char(string="Dependent Email")
    dependent_phone = fields.Char(string="Dependent Phone")
    consent_given = fields.Boolean(string="Explicit Consent")

    source_url = fields.Char(string="Referring / Form URL")
    client_param = fields.Char(string="Client Parameter")
    invite_mailing_id = fields.Many2one("mailing.mailing", string="Triggered Mailing", ondelete="set null")
    state = fields.Selection([("done", "Processed"), ("error", "Error")], default="done", required=True)
    error_message = fields.Text(string="Error Details")


class LinkTrackerClickStopRegister(models.Model):
    _inherit = "link.tracker.click"

    @api.model_create_multi
    def create(self, vals_list):
        clicks = super().create(vals_list)
        Page = self.env["drip.landing.page"].sudo()
        Contact = self.env["mailing.contact"].sudo()
        Workflow = self.env["drip.workflow"].sudo() if "drip.workflow" in self.env else None
        for click in clicks:
            try:
                raw_url = click.link_id.url or ""
                url_low = raw_url.lower()
                trace = click.mailing_trace_id
                if not trace:
                    continue
                contact = Contact.browse()
                if trace.model == "mailing.contact" and trace.res_id:
                    contact = Contact.browse(trace.res_id).exists()
                if not contact and trace.email:
                    contact = Contact.search([("email", "=ilike", trace.email.strip())], limit=1)
                if not contact:
                    continue

                wf_ran = 0
                if Workflow is not None and not self.env.context.get("skip_drip_workflows"):
                    with self.env.cr.savepoint():
                        wf_ran = Workflow._handle_url_visit(contact, url=raw_url, mailing_trace=trace)

                if "stop-register" in url_low:
                    stop_page = Page._find_page(page_type="stop_register")
                    if stop_page:
                        with self.env.cr.savepoint():
                            if wf_ran or (Workflow is not None and Workflow.with_context(active_test=False).search_count([("code", "=", "wf_aetna_stop_register")])):
                                stop_page._log_stop_register_submission(contact, source_url=raw_url)
                            else:
                                stop_page._process_stop_register(contact, source_url=raw_url)
            except Exception as exc:
                _logger.warning("URL visit / Stop register trigger via link.tracker.click failed: %s", exc)
        return clicks
