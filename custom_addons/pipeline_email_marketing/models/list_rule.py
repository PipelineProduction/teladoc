import ast
import logging
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


def _parse_domain_safely(raw_domain, fallback=None):
    """Parse a stored Odoo domain string into a list of domain tokens."""
    if not raw_domain:
        return list(fallback or [])
    if isinstance(raw_domain, (list, tuple)):
        return list(raw_domain)
    try:
        parsed = ast.literal_eval(str(raw_domain).strip())
        if isinstance(parsed, (list, tuple)):
            return list(parsed)
    except Exception as exc:
        raise ValidationError(_("Invalid Odoo domain expression '%s': %s") % (raw_domain, exc))
    raise ValidationError(_("Domain must evaluate to a list or tuple: %s") % raw_domain)


class DripMailingListRule(models.Model):
    _name = "drip.mailing.list.rule"
    _description = "Dynamic Mailing List Rule"
    _order = "sequence asc, name asc, id asc"

    name = fields.Char(string="Rule Name", required=True)
    active = fields.Boolean(string="Active", default=True)
    sequence = fields.Integer(string="Sequence", default=10)
    mailing_list_id = fields.Many2one(
        "mailing.list",
        string="Target Mailing List",
        ondelete="set null",
        help="Existing mailing list to populate. If left empty, a list using Default List Name will be matched or created.",
    )
    default_list_name = fields.Char(
        string="Default List Name",
        help="Used to find (case-insensitively) or auto-create the Mailing List when Target Mailing List is empty.",
    )
    require_active_member = fields.Boolean(
        string="Require Program Contact",
        default=True,
        help="When enabled, prepends ('x_studio_vhealth_contact', '=', True) to this rule's contact filter.",
    )
    filter_domain = fields.Char(
        string="Contact Filter Domain",
        default="[]",
        required=True,
        help="Odoo domain evaluated against mailing.contact to determine which contacts belong in this list.",
    )
    auto_assign_on_import = fields.Boolean(
        string="Auto-Apply During Imports",
        default=True,
        help="When enabled, Eligibility and Registration imports evaluate this rule and add matching contacts automatically.",
    )
    sync_removals_on_import = fields.Boolean(
        string="Remove Non-Matching on Import",
        default=False,
        help="When enabled (e.g. for Cohort rules), importing updates removes contacts from this list if they no longer match.",
    )
    remove_non_matching_on_rebuild = fields.Boolean(
        string="Remove Non-Matching on Rebuild",
        default=True,
        help="When rebuilding lists, remove contacts from this list if they no longer match its rule.",
    )
    auto_sync_on_write = fields.Boolean(
        string="Auto-Sync on Contact Field Update",
        default=False,
        help="When enabled, updating contact fields automatically re-evaluates this Dynamic List Rule in real time.",
    )
    description = fields.Char(string="Description")

    @api.constrains("mailing_list_id", "default_list_name", "filter_domain")
    def _check_rule(self):
        for rec in self:
            if not rec.mailing_list_id and not (rec.default_list_name and rec.default_list_name.strip()):
                raise ValidationError(_("Provide either a Target Mailing List or a Default List Name."))
            _parse_domain_safely(rec.filter_domain)

    def _get_effective_domain(self, require_active_override=None):
        self.ensure_one()
        require_active = self.require_active_member if require_active_override is None else bool(require_active_override)
        domain = _parse_domain_safely(self.filter_domain)
        if require_active:
            domain = [("x_studio_vhealth_contact", "=", True)] + domain
        return domain

    def _resolve_or_create_list(self):
        self.ensure_one()
        if self.mailing_list_id:
            return self.mailing_list_id
        clean_name = (self.default_list_name or self.name or "").strip()
        List = self.env["mailing.list"].sudo()
        rec = List.search([("name", "=", clean_name)], limit=1)
        if not rec:
            rec = List.search([("name", "=ilike", clean_name)], limit=1)
        if not rec:
            rec = List.create({"name": clean_name})
        self.mailing_list_id = rec.id
        return rec

    def _sync_contact_membership(self, contact, exclude_removal_list_ids=None):
        """Evaluate all auto_assign_on_import rules for a single contact."""
        Contact = self.env["mailing.contact"].sudo()
        active_rules = self.sudo().search([("active", "=", True), ("auto_assign_on_import", "=", True)])
        excluded_removals = set(exclude_removal_list_ids or ())
        to_add = self.env["mailing.list"]
        to_remove = self.env["mailing.list"]
        for rule in active_rules:
            target_list = rule._resolve_or_create_list()
            domain = [("id", "=", contact.id)] + rule._get_effective_domain()
            if Contact.search_count(domain):
                to_add |= target_list
            elif (
                rule.sync_removals_on_import
                and target_list in contact.list_ids
                and target_list.id not in excluded_removals
            ):
                to_remove |= target_list
        to_remove -= to_add
        cmds = [(3, lst.id) for lst in to_remove] + [(4, lst.id) for lst in to_add]
        if cmds:
            contact.write({"list_ids": cmds})
        return to_add

    @api.model
    def _sync_rules_on_contact_write(self, contacts):
        """Evaluate active rules marked auto_sync_on_write for modified contacts."""
        if not contacts:
            return
        rules = self.sudo().search([("active", "=", True), ("auto_sync_on_write", "=", True)])
        if not rules:
            return
        Contact = self.env["mailing.contact"].sudo()
        for contact in contacts.exists():
            to_add = self.env["mailing.list"]
            to_remove = self.env["mailing.list"]
            for rule in rules:
                target_list = rule._resolve_or_create_list()
                domain = [("id", "=", contact.id)] + rule._get_effective_domain()
                if Contact.search_count(domain):
                    to_add |= target_list
                elif rule.remove_non_matching_on_rebuild and target_list in contact.list_ids:
                    to_remove |= target_list
            to_remove -= to_add
            cmds = [(3, lst.id) for lst in to_remove if lst in contact.list_ids] + [
                (4, lst.id) for lst in to_add if lst not in contact.list_ids
            ]
            if cmds:
                contact.with_context(skip_drip_list_rules=True).write({"list_ids": cmds})
