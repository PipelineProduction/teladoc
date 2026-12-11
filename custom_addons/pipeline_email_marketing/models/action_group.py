from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from .list_rule import _parse_domain_safely

STEP_ACTION_TYPES = [
    ("send_email", "Send Email"),
    ("update_contact", "Update Contact Field"),
    ("add_to_list", "Add to Mailing List"),
    ("remove_from_list", "Remove from Mailing List"),
]

REPORT_CATEGORY_SELECTION = [
    ("launch", "Launch Email"),
    ("family_invite", "Family Invite Email"),
    ("seasonal_registered", "Registered Seasonal Campaign"),
    ("seasonal_non_registered", "Non-Registered Seasonal Campaign"),
    ("targeted", "Targeted / Regional Campaign"),
    ("other", "Other"),
]


class DripActionGroup(models.Model):
    _name = "drip.action.group"
    _description = "Drip Action Group"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "sequence asc, name asc, id asc"

    name = fields.Char(string="Action Group Name", required=True, tracking=True)
    code = fields.Char(string="Technical Code", index=True, copy=False)
    sequence = fields.Integer(string="Sequence", default=10)
    active = fields.Boolean(string="Active", default=True, tracking=True)
    report_category = fields.Selection(
        REPORT_CATEGORY_SELECTION,
        string="Report Category",
        default="other",
        tracking=True,
        help="Classifies mailings created by this Action Group into monthly Launch, Family Invite, Seasonal, or Targeted reports.",
    )
    audience_tag = fields.Char(
        string="Audience / Region Tag",
        help="Optional segment label (e.g. 'Hong Kong', 'Global') inherited by generated mailings for targeted reporting.",
    )
    description = fields.Text(string="Description")
    exclude_registered = fields.Boolean(
        string="Apply Exclusion Filter",
        default=True,
        tracking=True,
        help="When enabled, contacts matching the negated Exclusion Domain (default: exclude Registered = 'Yes') are skipped.",
    )
    exclusion_domain = fields.Char(
        string="Eligible Contact Filter Domain",
        default="[('x_studio_app_registered', '!=', 'Yes'), ('x_studio_not_registered_anymore', '!=', True)]",
        help="Additional Odoo domain applied to recipients when Apply Exclusion Filter is enabled (e.g. [('x_studio_app_registered', '!=', 'Yes'), ('x_studio_not_registered_anymore', '!=', True)]).",
    )
    default_email_from = fields.Char(
        string="Default Email From",
        help="Optional verified sender address (e.g. 'Member Support <info@yourdomain.com>'). Overrides generic template/user defaults when set.",
    )
    default_reply_to = fields.Char(
        string="Default Reply-To",
        help="Optional Reply-To address used on mailings created by this Action Group.",
    )

    step_ids = fields.One2many("drip.action.group.step", "action_group_id", string="Action Steps", copy=True)
    step_count = fields.Integer(string="Steps", compute="_compute_step_count")
    schedule_ids = fields.One2many("drip.action.group.schedule", "action_group_id", string="Scheduled Campaigns")
    schedule_count = fields.Integer(string="Scheduled Campaigns", compute="_compute_schedule_count")

    @api.constrains("exclusion_domain")
    def _check_exclusion_domain(self):
        for rec in self:
            if rec.exclusion_domain:
                _parse_domain_safely(rec.exclusion_domain)

    def _get_exclusion_domain(self):
        self.ensure_one()
        if not self.exclude_registered:
            return []
        return _parse_domain_safely(self.exclusion_domain, fallback=[("x_studio_app_registered", "!=", "Yes")])

    @api.depends("step_ids")
    def _compute_step_count(self):
        for rec in self:
            rec.step_count = len(rec.step_ids)

    @api.depends("schedule_ids")
    def _compute_schedule_count(self):
        for rec in self:
            rec.schedule_count = len(rec.schedule_ids)

    def action_view_schedules(self):
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "pipeline_email_marketing.action_drip_action_group_schedule"
        )
        action["domain"] = [("action_group_id", "=", self.id)]
        action["context"] = {"default_action_group_id": self.id}
        return action


class DripActionGroupStep(models.Model):
    _name = "drip.action.group.step"
    _description = "Drip Action Group Step"
    _order = "sequence asc, id asc"

    action_group_id = fields.Many2one("drip.action.group", string="Action Group", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(string="Step #", default=10, required=True)
    name = fields.Char(string="Step Label", compute="_compute_name", store=True, readonly=False)
    action_type = fields.Selection(STEP_ACTION_TYPES, string="Action Type", required=True, default="send_email")
    delay_days = fields.Integer(
        string="Wait Days After Step",
        default=7,
        help="Days to wait after this step runs before running the next step. Set 0 to chain immediately in the same cycle.",
    )
    delay_minutes = fields.Integer(
        string="Wait Minutes After Step",
        default=0,
        help="Additional minutes to wait after this step before running the next step (useful for testing).",
    )

    mailing_template_id = fields.Many2one(
        "mailing.mailing",
        string="Email Template",
        domain="[('is_template', '=', True)]",
        ondelete="set null",
    )
    template_subject_pattern = fields.Char(
        string="Fallback Template Subject",
        help="Used when Email Template is blank: exact or partial subject lookup in Email Marketing > Templates.",
    )
    internal_email_name = fields.Char(
        string="Internal Email Name",
        help="Optional internal name stored on generated mailings for reports (e.g. 'vHealth - Launch #2 (2025)').",
    )
    email_subject_override = fields.Char(
        string="Outgoing Email Subject",
        help="Optional dynamic subject sent to recipients instead of the template's subject (e.g. 'Free vHealth cover for you and the family').",
    )

    field_id = fields.Many2one(
        "ir.model.fields",
        string="Contact Field",
        domain="[('model', '=', 'mailing.contact'), ('store', '=', True), ('readonly', '=', False)]",
        ondelete="set null",
    )
    field_name = fields.Char(string="Technical Field Name")
    field_value = fields.Char(string="Field Value")

    target_mailing_list_id = fields.Many2one("mailing.list", string="Target Mailing List", ondelete="set null")
    target_list_name = fields.Char(string="Target List Name (Fallback)")

    @api.depends(
        "action_type",
        "mailing_template_id",
        "mailing_template_id.subject",
        "template_subject_pattern",
        "field_id",
        "field_id.field_description",
        "field_name",
        "field_value",
        "target_mailing_list_id",
        "target_mailing_list_id.name",
        "target_list_name",
    )
    def _compute_name(self):
        for rec in self:
            if rec.action_type == "send_email":
                label = (rec.mailing_template_id and rec.mailing_template_id.subject) or rec.template_subject_pattern or _("Email")
                rec.name = _("Send Email: %s") % label
            elif rec.action_type == "update_contact":
                fname = (rec.field_id and rec.field_id.field_description) or rec.field_name or _("Field")
                rec.name = _("Update Contact: %s = %s") % (fname, rec.field_value or "")
            elif rec.action_type == "add_to_list":
                lname = (rec.target_mailing_list_id and rec.target_mailing_list_id.name) or rec.target_list_name or _("List")
                rec.name = _("Add to List: %s") % lname
            elif rec.action_type == "remove_from_list":
                lname = (rec.target_mailing_list_id and rec.target_mailing_list_id.name) or rec.target_list_name or _("Source List")
                rec.name = _("Remove from List: %s") % lname
            else:
                rec.name = rec.action_type or _("Step")

    @api.constrains("delay_days", "delay_minutes", "action_type", "mailing_template_id", "template_subject_pattern", "field_id", "field_name", "target_mailing_list_id", "target_list_name")
    def _check_step_configuration(self):
        for rec in self:
            if rec.delay_days < 0 or rec.delay_minutes < 0:
                raise ValidationError(_("Wait Days and Wait Minutes After Step cannot be negative."))
            if rec.action_type == "send_email" and not (rec.mailing_template_id or (rec.template_subject_pattern and rec.template_subject_pattern.strip())):
                raise ValidationError(_("Send Email steps require an Email Template or a Fallback Template Subject."))
            if rec.action_type == "update_contact" and not (rec.field_id or (rec.field_name and rec.field_name.strip())):
                raise ValidationError(_("Update Contact Field steps require a Contact Field."))
            if rec.action_type == "add_to_list" and not (rec.target_mailing_list_id or (rec.target_list_name and rec.target_list_name.strip())):
                raise ValidationError(_("Add to Mailing List steps require a Target Mailing List or Target List Name."))

    def _parse_field_value(self, ContactModel):
        self.ensure_one()
        fname = (self.field_id and self.field_id.name) or self.field_name
        if not fname or fname not in ContactModel._fields:
            raise ValidationError(_("Field '%s' does not exist on mailing.contact.") % (fname or ""))

        field = ContactModel._fields[fname]
        raw_str = "" if self.field_value is False or self.field_value is None else str(self.field_value).strip()
        if field.type == "boolean":
            return raw_str.lower() in ("1", "true", "yes", "y", "on")
        if field.type == "integer":
            return int(raw_str) if raw_str else 0
        if field.type in ("float", "monetary"):
            return float(raw_str) if raw_str else 0.0
        if field.type == "many2one":
            if not raw_str:
                return False
            if raw_str.isdigit():
                return int(raw_str)
            target = self.env[field.comodel_name].sudo().search([("display_name", "=", raw_str)], limit=1)
            return target.id if target else False
        if field.type == "selection":
            if not raw_str:
                return False
            selection = field.selection(ContactModel) if callable(field.selection) else field.selection
            keys = {k: k for k, _lbl in selection}
            labels = {str(lbl).lower(): k for k, lbl in selection}
            return keys.get(raw_str) or labels.get(raw_str.lower()) or raw_str
        return raw_str or False

    def _describe_step(self):
        self.ensure_one()
        if self.action_type == "send_email":
            target = (self.mailing_template_id and self.mailing_template_id.subject) or self.template_subject_pattern or _("Email")
            return _('Send email "%s"') % target
        if self.action_type == "update_contact":
            fname = (self.field_id and self.field_id.field_description) or self.field_name
            return _('Set contact field "%s" to %s') % (fname, self.field_value or "")
        if self.action_type == "add_to_list":
            lname = (self.target_mailing_list_id and self.target_mailing_list_id.name) or self.target_list_name
            return _('Add eligible contacts to "%s"') % lname
        if self.action_type == "remove_from_list":
            lname = (self.target_mailing_list_id and self.target_mailing_list_id.name) or self.target_list_name or _("source list")
            return _('Remove eligible contacts from "%s"') % lname
        return self.name or ""
