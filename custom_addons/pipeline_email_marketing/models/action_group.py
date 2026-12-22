import json
import logging
from datetime import timedelta
from urllib.parse import quote

import requests
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from .imports import _get_or_create_list
from .list_rule import _parse_domain_safely

_logger = logging.getLogger(__name__)

STEP_ACTION_TYPES = [
    ("send_email", "Send Email"),
    ("update_contact", "Update Contact Field"),
    ("add_to_list", "Add to Mailing List"),
    ("remove_from_list", "Remove from Mailing List"),
    ("exclude_from_action_group", "Exclude from Action Group(s)"),
    ("gsheet_push", "Push to Google Sheet"),
    ("webhook_post", "Post Webhook (JSON)"),
    ("sync_list_rules", "Sync Dynamic Mailing List Rules"),
    ("trigger_action_group", "Run Action Group"),
]

REPORT_CATEGORY_SELECTION = [
    ("launch", "Launch Email"),
    ("family_invite", "Family Invite Email"),
    ("seasonal_registered", "Registered Seasonal Campaign"),
    ("seasonal_non_registered", "Non-Registered Seasonal Campaign"),
    ("targeted", "Targeted / Regional Campaign"),
    ("other", "Other"),
]


class DripActionStepMixin(models.AbstractModel):
    """Shared action-step schema and execution helpers for Action Groups and Visual Workflows."""

    _name = "drip.action.step.mixin"
    _description = "Drip Action Step Mixin"

    sequence = fields.Integer(string="Step #", default=10, required=True)
    active = fields.Boolean(string="Active", default=True)
    name = fields.Char(string="Step Label", compute="_compute_name", store=True, readonly=False)
    action_type = fields.Selection(STEP_ACTION_TYPES, string="Action Type", required=True, default="send_email")
    delay_days = fields.Integer(
        string="Wait Days After Step",
        default=0,
        help="Days to wait after this step runs before running the next step. Set 0 to chain immediately.",
    )
    delay_minutes = fields.Integer(
        string="Wait Minutes After Step",
        default=0,
        help="Additional minutes to wait after this step before running the next step.",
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
        help="Optional dynamic subject sent to recipients instead of the template's subject.",
    )

    field_id = fields.Many2one(
        "ir.model.fields",
        string="Contact Field",
        domain="[('model', '=', 'mailing.contact'), ('store', '=', True), ('readonly', '=', False)]",
        ondelete="set null",
    )
    field_name = fields.Char(string="Technical Field Name")
    field_value = fields.Char(string="Field Value")
    update_mode = fields.Selection(
        [
            ("overwrite", "Always Overwrite"),
            ("if_empty", "Only If Empty (Do Not Overwrite)"),
            ("append", "Append Value if Missing"),
        ],
        string="Update Mode",
        default="overwrite",
        required=True,
    )

    target_mailing_list_id = fields.Many2one("mailing.list", string="Target Mailing List", ondelete="set null")
    target_list_name = fields.Char(string="Target List Name (Fallback)")

    target_action_group_names = fields.Char(
        string="Target Action Group Names (Fallback)",
        help="Comma-separated Action Group names matched case-insensitively if Target Action Groups is empty.",
    )
    trigger_action_group_id = fields.Many2one(
        "drip.action.group",
        string="Action Group to Run",
        ondelete="set null",
    )

    gsheet_connection_id = fields.Many2one(
        "drip.gsheet.connection",
        string="Google Sheet Connection",
        ondelete="set null",
    )
    gsheet_worksheet_name = fields.Char(
        string="Worksheet / Tab Name",
        default="Sheet1",
    )
    gsheet_field_map = fields.Text(
        string="Column Mapping (Header=field_name)",
        help="One mapping per line (e.g. Email=email\\nGroup=x_studio_sub_client) or JSON dict. Blank uses Email, First Name, Last Name, Sub-Client, Cohort Group.",
    )

    webhook_url = fields.Char(string="Webhook URL")
    webhook_payload_template = fields.Text(
        string="Webhook Payload Mapping (Optional)",
        help="Optional key=field_name lines or JSON dict. Blank sends standard contact JSON payload.",
    )

    def _get_target_action_groups(self):
        self.ensure_one()
        groups = self.target_action_group_ids.sudo() if "target_action_group_ids" in self._fields else self.env["drip.action.group"].browse()
        raw_names = (self.target_action_group_names or "").strip()
        if raw_names:
            AG = self.env["drip.action.group"].sudo()
            for part in raw_names.split(","):
                clean = part.strip()
                if not clean:
                    continue
                found = AG.search([("name", "=ilike", clean)], limit=1)
                if found:
                    groups |= found
        return groups

    @api.depends(
        "action_type",
        "mailing_template_id",
        "mailing_template_id.subject",
        "template_subject_pattern",
        "field_id",
        "field_id.field_description",
        "field_name",
        "field_value",
        "update_mode",
        "target_mailing_list_id",
        "target_mailing_list_id.name",
        "target_list_name",
        "target_action_group_names",
        "gsheet_connection_id",
        "gsheet_connection_id.name",
        "gsheet_worksheet_name",
        "webhook_url",
        "trigger_action_group_id",
        "trigger_action_group_id.name",
    )
    def _compute_name(self):
        for rec in self:
            if rec.action_type == "send_email":
                label = (rec.mailing_template_id and rec.mailing_template_id.subject) or rec.template_subject_pattern or _("Email")
                rec.name = _("Send Email: %s") % label
            elif rec.action_type == "update_contact":
                fname = (rec.field_id and rec.field_id.field_description) or rec.field_name or _("Field")
                suffix = _(" (if empty)") if rec.update_mode == "if_empty" else ""
                rec.name = _("Update Contact: %s = %s%s") % (fname, rec.field_value or "", suffix)
            elif rec.action_type == "add_to_list":
                lname = (rec.target_mailing_list_id and rec.target_mailing_list_id.name) or rec.target_list_name or _("List")
                rec.name = _("Add to List: %s") % lname
            elif rec.action_type == "remove_from_list":
                lname = (rec.target_mailing_list_id and rec.target_mailing_list_id.name) or rec.target_list_name or _("Source List")
                rec.name = _("Remove from List: %s") % lname
            elif rec.action_type == "exclude_from_action_group":
                gnames = rec.target_action_group_names or _("Action Groups")
                if "target_action_group_ids" in rec._fields and rec.target_action_group_ids:
                    gnames = ", ".join(rec.target_action_group_ids.mapped("name"))
                rec.name = _("Exclude from Action Groups: %s") % gnames
            elif rec.action_type == "gsheet_push":
                cname = (rec.gsheet_connection_id and rec.gsheet_connection_id.name) or _("Google Sheet")
                ws = rec.gsheet_worksheet_name or "Sheet1"
                rec.name = _("Push to Google Sheet: %s (%s)") % (cname, ws)
            elif rec.action_type == "webhook_post":
                rec.name = _("Post Webhook: %s") % (rec.webhook_url or _("URL"))
            elif rec.action_type == "sync_list_rules":
                rec.name = _("Sync Dynamic Mailing List Rules")
            elif rec.action_type == "trigger_action_group":
                ag_name = (rec.trigger_action_group_id and rec.trigger_action_group_id.name) or _("Action Group")
                rec.name = _("Run Action Group: %s") % ag_name
            else:
                rec.name = rec.action_type or _("Step")

    @api.constrains(
        "delay_days",
        "delay_minutes",
        "action_type",
        "active",
        "mailing_template_id",
        "template_subject_pattern",
        "field_id",
        "field_name",
        "target_mailing_list_id",
        "target_list_name",
        "trigger_action_group_id",
    )
    def _check_step_configuration(self):
        for rec in self:
            if rec.delay_days < 0 or rec.delay_minutes < 0:
                raise ValidationError(_("Wait Days and Wait Minutes After Step cannot be negative."))
            if not rec.active:
                continue
            if rec.action_type == "send_email" and not (rec.mailing_template_id or (rec.template_subject_pattern and rec.template_subject_pattern.strip())):
                raise ValidationError(_("Send Email steps require an Email Template or a Fallback Template Subject."))
            if rec.action_type == "update_contact" and not (rec.field_id or (rec.field_name and rec.field_name.strip())):
                raise ValidationError(_("Update Contact Field steps require a Contact Field."))
            if rec.action_type == "add_to_list" and not (rec.target_mailing_list_id or (rec.target_list_name and rec.target_list_name.strip())):
                raise ValidationError(_("Add to Mailing List steps require a Target Mailing List or Target List Name."))
            if rec.action_type == "trigger_action_group" and not rec.trigger_action_group_id:
                raise ValidationError(_("Run Action Group steps require an Action Group to Run."))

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

    def _apply_contact_field_update(self, contacts):
        """Apply update_contact respecting update_mode (overwrite, if_empty, append)."""
        self.ensure_one()
        Contact = self.env["mailing.contact"].sudo()
        fname = (self.field_id and self.field_id.name) or self.field_name
        parsed_val = self._parse_field_value(Contact)
        updated_count = 0
        mode = self.update_mode or "overwrite"

        if mode == "overwrite":
            if contacts:
                contacts.write({fname: parsed_val})
                updated_count = len(contacts)
            return fname, parsed_val, updated_count

        for contact in contacts:
            cur_val = contact[fname]
            if mode == "if_empty":
                is_empty = cur_val is False or cur_val is None or (isinstance(cur_val, str) and not cur_val.strip())
                if is_empty:
                    contact.write({fname: parsed_val})
                    updated_count += 1
            elif mode == "append":
                field = Contact._fields[fname]
                if field.type in ("char", "text"):
                    cur_str = (cur_val or "").strip()
                    add_str = "" if parsed_val is False or parsed_val is None else str(parsed_val).strip()
                    if not add_str:
                        continue
                    existing_parts = [p.strip().lower() for p in cur_str.split(",") if p.strip()]
                    if add_str.lower() not in existing_parts:
                        new_val = f"{cur_str}, {add_str}" if cur_str else add_str
                        contact.write({fname: new_val})
                        updated_count += 1
                elif not cur_val:
                    contact.write({fname: parsed_val})
                    updated_count += 1
        return fname, parsed_val, updated_count

    def _serialize_contact_field(self, contact, fname):
        if not fname or not hasattr(contact, fname):
            return ""
        val = contact[fname]
        if val is False or val is None:
            return ""
        if hasattr(val, "strftime"):
            return val.strftime("%Y-%m-%d")
        if isinstance(val, bool):
            return "Yes" if val else "No"
        if hasattr(val, "mapped"):
            return ", ".join(val.mapped("display_name"))
        if hasattr(val, "display_name"):
            return val.display_name or ""
        return str(val)

    def _parse_key_field_map(self, raw_text, defaults):
        text = (raw_text or "").strip()
        if not text:
            return defaults
        if text.startswith("{"):
            try:
                loaded = json.loads(text)
                if isinstance(loaded, dict):
                    return [(str(k), str(v)) for k, v in loaded.items()]
            except Exception:
                pass
        pairs = []
        for line in text.splitlines():
            clean = line.strip()
            if not clean or clean.startswith("#"):
                continue
            if "=" in clean:
                k, v = clean.split("=", 1)
                pairs.append((k.strip(), v.strip()))
            elif ":" in clean:
                k, v = clean.split(":", 1)
                pairs.append((k.strip(), v.strip()))
        return pairs or defaults

    def _push_contacts_to_gsheet(self, contacts):
        self.ensure_one()
        conn = self.gsheet_connection_id.sudo() if self.gsheet_connection_id else False
        if not conn:
            return _("Skipped Google Sheet push (no connection configured).")
        ws_name = (self.gsheet_worksheet_name or "Sheet1").strip()
        mapping = self._parse_key_field_map(
            self.gsheet_field_map,
            [
                ("Email", "email"),
                ("First Name", "x_studio_first_name"),
                ("Last Name", "x_studio_last_name"),
                ("Sub Client", "x_studio_sub_client"),
                ("Cohort Group", "x_studio_cohort_group"),
            ],
        )
        headers = [h for h, _f in mapping]
        rows = [
            [self._serialize_contact_field(c, f) for _h, f in mapping]
            for c in contacts
        ]
        if not rows:
            return _("Skipped Google Sheet push (0 contacts).")

        if conn.auth_type == "webhook":
            if not conn.webhook_url:
                raise UserError(_("Webhook URL is missing on Google Sheet connection '%s'.") % conn.name)
            resp = requests.post(
                conn.webhook_url.strip(),
                json={
                    "action": "push",
                    "worksheet": ws_name,
                    "headers": headers,
                    "rows": rows,
                    "secret": conn.webhook_secret or "",
                },
                timeout=20,
            )
            resp.raise_for_status()
            return _("Pushed %d row(s) to Google Sheet webhook '%s' (%s).") % (len(rows), conn.name, ws_name)

        safe_tab = ws_name.replace("'", "''")
        range_a1 = quote(f"'{safe_tab}'!A1", safe="!' :")
        header_range = quote(f"'{safe_tab}'!1:1", safe="!' :")
        try:
            check = conn._sheets_request("GET", f"/values/{header_range}")
            has_header = bool(check.get("values"))
        except Exception:
            has_header = True
        values_to_append = rows if has_header else ([headers] + rows)
        conn._sheets_request(
            "POST",
            f"/values/{range_a1}:append",
            params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
            json_body={"values": values_to_append},
        )
        return _("Appended %d row(s) to Google Sheet '%s' (%s).") % (len(rows), conn.name, ws_name)

    def _post_contacts_webhook(self, contacts, workflow=None, action_group=None):
        self.ensure_one()
        url = (self.webhook_url or "").strip()
        if not url:
            return _("Skipped Webhook POST (no URL configured).")
        mapping = self._parse_key_field_map(
            self.webhook_payload_template,
            [
                ("contact_id", "id"),
                ("email", "email"),
                ("first_name", "x_studio_first_name"),
                ("last_name", "x_studio_last_name"),
                ("sub_client", "x_studio_sub_client"),
                ("cohort_group", "x_studio_cohort_group"),
                ("app_registered", "x_studio_app_registered"),
            ],
        )
        sent = 0
        for contact in contacts:
            payload = {
                k: (contact.id if f == "id" else self._serialize_contact_field(contact, f))
                for k, f in mapping
            }
            if workflow:
                payload["workflow_name"] = workflow.name
            if action_group:
                payload["action_group_name"] = action_group.name
            resp = requests.post(url, json=payload, timeout=15)
            resp.raise_for_status()
            sent += 1
        return _("Posted %d webhook payload(s) to %s.") % (sent, url)

    def _find_template(self):
        self.ensure_one()
        if self.mailing_template_id:
            return self.mailing_template_id.sudo()
        Mailing = self.env["mailing.mailing"].sudo()
        pattern = (self.template_subject_pattern or "").strip()
        if pattern:
            for domain in (
                [("is_template", "=", True), ("subject", "=ilike", pattern)],
                [("is_template", "=", True), ("subject", "ilike", pattern)],
                [("subject", "=ilike", pattern)],
                [("subject", "ilike", pattern)],
            ):
                tmpl = Mailing.search(domain, limit=1)
                if tmpl:
                    return tmpl
        raise UserError(_("Could not find template '%s' in Email Marketing > Templates.") % (pattern or self.name or _("Unknown")))

    def _send_single_contact_email(self, contact, action_group=None):
        self.ensure_one()
        template = self._find_template()
        mailing_model_id = (
            self.env.ref("mass_mailing.model_mailing_contact", raise_if_not_found=False)
            or self.env["ir.model"]._get("mailing.contact")
        )
        mail_server = (
            template.mail_server_id
            or self.env["ir.mail_server"].sudo().search([("active", "=", True)], order="sequence", limit=1)
        )
        email_from = (
            (action_group and action_group.default_email_from and action_group.default_email_from.strip())
            or (template.email_from and template.email_from.strip())
            or (mail_server and mail_server.from_filter and "@" in mail_server.from_filter and mail_server.from_filter.strip())
            or (self.env.user and self.env.user.email_formatted)
            or (self.env.company and self.env.company.email_formatted)
            or "noreply@example.com"
        )
        reply_to = (
            (action_group and action_group.default_reply_to and action_group.default_reply_to.strip())
            or template.reply_to
            or email_from
        )
        effective_internal, effective_subject = template._resolve_mapped_subject_and_internal(
            step=self,
            schedule_name=(action_group.name if action_group else self.name) or "",
        )
        effective_subject = effective_subject or template.subject

        mailing_vals = {
            "subject": effective_subject,
            "email_from": email_from,
            "is_template": False,
            "keep_archives": True,
            "mailing_model_id": mailing_model_id.id,
            "mailing_domain": repr([("id", "=", contact.id)]),
            "drip_report_category": template.drip_report_category or (action_group.report_category if action_group else "other") or "other",
            "drip_audience_tag": template.drip_audience_tag or (action_group.audience_tag if action_group else False) or False,
            "drip_internal_name": effective_internal or False,
            "drip_display_subject": template.drip_display_subject or False,
            "schedule_type": "now",
            "schedule_date": False,
            "reply_to": reply_to,
            "reply_to_mode": template.reply_to_mode or "new",
        }
        if mail_server:
            mailing_vals["mail_server_id"] = mail_server.id

        new_mailing = template.copy(default=mailing_vals)
        try:
            with self.env.cr.savepoint():
                new_mailing.action_launch()
        except Exception:
            with self.env.cr.savepoint():
                new_mailing.action_put_in_queue()
        try:
            with self.env.cr.savepoint():
                try:
                    new_mailing.action_send_mail([contact.id])
                except TypeError:
                    new_mailing.action_send_mail()
                outgoing = self.env["mail.mail"].sudo().search([
                    ("mailing_id", "=", new_mailing.id),
                    ("state", "=", "outgoing"),
                ])
                if outgoing:
                    try:
                        outgoing.send(raise_exception=False)
                    except TypeError:
                        outgoing.send()
                if not new_mailing._get_remaining_recipients() and new_mailing.state in ("draft", "in_queue", "sending"):
                    new_mailing.write({"state": "done", "sent_date": fields.Datetime.now()})
        except Exception as exc:
            _logger.warning("Single-contact workflow email dispatch warning (mailing %s): %s", new_mailing.id, exc)
        return new_mailing

    def _resolve_target_mailing_list(self, create=False):
        """Resolve target_mailing_list_id or fall back to target_list_name lookup/creation."""
        self.ensure_one()
        if self.target_mailing_list_id:
            return self.target_mailing_list_id
        clean_name = (self.target_list_name or "").strip()
        if not clean_name:
            return self.env["mailing.list"]
        if create:
            return _get_or_create_list(self.env, clean_name)
        return self.env["mailing.list"].sudo().search([("name", "=ilike", clean_name)], limit=1)

    def _execute_for_contact(self, contact, workflow=None, action_group=None):
        """Execute this single step for a single mailing.contact."""
        self.ensure_one()
        if not self.active or not contact or not contact.exists():
            return _("Skipped inactive step or missing contact.")

        if self.action_type == "send_email":
            mailing = self._send_single_contact_email(contact, action_group=action_group)
            return _("Sent email '%s' (Mailing ID %d).") % (mailing.subject, mailing.id)

        if self.action_type == "update_contact":
            fname, parsed_val, cnt = self._apply_contact_field_update(contact)
            if cnt:
                return _("Set %s = %r.") % (fname, parsed_val)
            return _("Kept existing %s (not overwritten).") % fname

        if self.action_type == "add_to_list":
            target_list = self._resolve_target_mailing_list(create=True)
            if target_list and target_list not in contact.list_ids:
                contact.sudo().write({"list_ids": [(4, target_list.id)]})
            return _("Added to list '%s'.") % (target_list.name if target_list else "")

        if self.action_type == "remove_from_list":
            target_list = self._resolve_target_mailing_list(create=False)
            if target_list and target_list in contact.list_ids:
                contact.sudo().write({"list_ids": [(3, target_list.id)]})
            return _("Removed from list '%s'.") % (target_list.name if target_list else (self.target_list_name or ""))

        if self.action_type == "exclude_from_action_group":
            groups = self._get_target_action_groups()
            if groups:
                self.env["drip.action.group.exclusion"].sudo().exclude_contacts(
                    groups,
                    contact,
                    workflow=workflow,
                    reason=(workflow.name if workflow else (action_group.name if action_group else "Workflow Exclusion")),
                )
            return _("Excluded from Action Group(s): %s.") % (", ".join(groups.mapped("name")) or self.target_action_group_names or "")

        if self.action_type == "gsheet_push":
            return self._push_contacts_to_gsheet(contact)

        if self.action_type == "webhook_post":
            return self._post_contacts_webhook(contact, workflow=workflow, action_group=action_group)

        if self.action_type == "sync_list_rules":
            added = self.env["drip.mailing.list.rule"].sudo()._sync_contact_membership(contact)
            return _("Synced Dynamic List Rules (added: %s).") % (", ".join(added.mapped("name")) or "none")

        if self.action_type == "trigger_action_group":
            if self.trigger_action_group_id:
                return self.trigger_action_group_id.sudo().execute_for_contact(contact, workflow=workflow)
            return _("No Action Group selected.")

        return _("No action executed.")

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
            return _('Add contacts to "%s"') % lname
        if self.action_type == "remove_from_list":
            lname = (self.target_mailing_list_id and self.target_mailing_list_id.name) or self.target_list_name or _("source list")
            return _('Remove contacts from "%s"') % lname
        return self.name or ""


class DripActionGroup(models.Model):
    _name = "drip.action.group"
    _description = "Drip Action Group"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "sequence asc, name asc, id asc"

    name = fields.Char(string="Action Group Name", required=True, tracking=True)
    code = fields.Char(string="Technical Code", index=True, copy=False)
    sequence = fields.Integer(string="Sequence", default=10)
    active = fields.Boolean(string="Active", default=True, tracking=True)
    usage_scope = fields.Selection(
        [
            ("both", "Campaigns & Visual Workflows"),
            ("campaign", "Scheduled Campaigns Only"),
            ("workflow", "Visual Workflows Only"),
        ],
        string="Usage Scope",
        default="both",
        required=True,
    )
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
        help="Additional Odoo domain applied to recipients when Apply Exclusion Filter is enabled.",
    )
    default_email_from = fields.Char(
        string="Default Email From",
        help="Optional verified sender address (e.g. 'Member Support <info@yourdomain.com>').",
    )
    default_reply_to = fields.Char(
        string="Default Reply-To",
        help="Optional Reply-To address used on mailings created by this Action Group.",
    )

    step_ids = fields.One2many("drip.action.group.step", "action_group_id", string="Action Steps", copy=True)
    step_count = fields.Integer(string="Steps", compute="_compute_step_count")
    schedule_ids = fields.One2many("drip.action.group.schedule", "action_group_id", string="Scheduled Campaigns")
    schedule_count = fields.Integer(string="Scheduled Campaigns", compute="_compute_schedule_count")
    exclusion_ids = fields.One2many("drip.action.group.exclusion", "action_group_id", string="Excluded Contacts")
    exclusion_count = fields.Integer(string="Excluded Contacts", compute="_compute_exclusion_count")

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

    def _get_excluded_contact_ids(self):
        self.ensure_one()
        return self.env["drip.action.group.exclusion"].sudo().search([
            ("action_group_id", "=", self.id),
        ]).mapped("contact_id").ids

    @api.depends("step_ids")
    def _compute_step_count(self):
        for rec in self:
            rec.step_count = len(rec.step_ids)

    @api.depends("schedule_ids")
    def _compute_schedule_count(self):
        for rec in self:
            rec.schedule_count = len(rec.schedule_ids)

    @api.depends("exclusion_ids")
    def _compute_exclusion_count(self):
        for rec in self:
            rec.exclusion_count = len(rec.exclusion_ids)

    def action_view_schedules(self):
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "pipeline_email_marketing.action_drip_action_group_schedule"
        )
        action["domain"] = [("action_group_id", "=", self.id)]
        action["context"] = {"default_action_group_id": self.id}
        return action

    def action_view_exclusions(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Excluded Contacts: %s") % self.name,
            "res_model": "drip.action.group.exclusion",
            "view_mode": "list,form",
            "domain": [("action_group_id", "=", self.id)],
            "context": {"default_action_group_id": self.id},
        }

    def execute_for_contact(self, contact, workflow=None):
        """Execute all active steps of this Action Group for a single contact (workflow mode)."""
        self.ensure_one()
        if not self.active or not contact or not contact.exists():
            return _("Skipped inactive Action Group.")
        if self.env["drip.action.group.exclusion"].sudo().search_count([
            ("action_group_id", "=", self.id),
            ("contact_id", "=", contact.id),
        ]):
            return _("Contact excluded from Action Group '%s'.") % self.name

        steps = self.step_ids.filtered(lambda s: s.active).sorted(key=lambda s: (s.sequence, s.id))
        summaries = []
        Pending = self.env["drip.workflow.pending.step"].sudo() if "drip.workflow.pending.step" in self.env else None
        now = fields.Datetime.now()
        cumulative_delay = timedelta(0)

        for idx, step in enumerate(steps):
            if cumulative_delay.total_seconds() > 0 and Pending is not None:
                Pending.create({
                    "workflow_id": workflow.id if workflow else False,
                    "action_group_id": self.id,
                    "action_group_step_id": step.id,
                    "contact_id": contact.id,
                    "scheduled_at": now + cumulative_delay,
                })
                summaries.append(_("Scheduled '%s' for %s") % (step.name, now + cumulative_delay))
            else:
                summaries.append(step._execute_for_contact(contact, workflow=workflow, action_group=self))

            if idx < len(steps) - 1 and (step.delay_days > 0 or step.delay_minutes > 0):
                cumulative_delay += timedelta(days=step.delay_days, minutes=step.delay_minutes)

        return " | ".join(s for s in summaries if s)


class DripActionGroupStep(models.Model):
    _name = "drip.action.group.step"
    _description = "Drip Action Group Step"
    _inherit = ["drip.action.step.mixin"]
    _order = "sequence asc, id asc"

    action_group_id = fields.Many2one("drip.action.group", string="Action Group", required=True, ondelete="cascade", index=True)
    target_action_group_ids = fields.Many2many(
        "drip.action.group",
        "drip_ag_step_exclude_group_rel",
        "step_id",
        "target_group_id",
        string="Target Action Groups",
    )


class DripActionGroupExclusion(models.Model):
    _name = "drip.action.group.exclusion"
    _description = "Action Group Contact Exclusion"
    _order = "excluded_at desc, id desc"

    action_group_id = fields.Many2one("drip.action.group", string="Action Group", required=True, ondelete="cascade", index=True)
    contact_id = fields.Many2one("mailing.contact", string="Contact", required=True, ondelete="cascade", index=True)
    email = fields.Char(related="contact_id.email", string="Email", store=True, readonly=True)
    workflow_id = fields.Many2one("drip.workflow", string="Excluded By Workflow", ondelete="set null")
    reason = fields.Char(string="Reason")
    excluded_at = fields.Datetime(string="Excluded At", default=fields.Datetime.now, readonly=True)

    _uniq_group_contact = models.Constraint(
        "UNIQUE(action_group_id, contact_id)",
        "A contact can only be excluded once per Action Group.",
    )

    @api.model
    def exclude_contacts(self, action_groups, contacts, workflow=None, reason=""):
        created = self.browse()
        for group in action_groups:
            existing_cids = set(self.search([
                ("action_group_id", "=", group.id),
                ("contact_id", "in", contacts.ids),
            ]).mapped("contact_id").ids)
            to_create = [
                {
                    "action_group_id": group.id,
                    "contact_id": c.id,
                    "workflow_id": workflow.id if workflow else False,
                    "reason": reason or "",
                }
                for c in contacts
                if c.id not in existing_cids
            ]
            if to_create:
                created |= self.create(to_create)
        return created
