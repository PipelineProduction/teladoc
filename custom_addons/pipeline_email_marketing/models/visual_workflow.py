import logging
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from .action_group import REPORT_CATEGORY_SELECTION
from .list_rule import _parse_domain_safely

_logger = logging.getLogger(__name__)

TRIGGER_TYPES = [
    ("field_change", "Contact Field Changed"),
    ("email_open", "Contact Opened Email"),
    ("email_click", "Contact Clicked Email Link"),
    ("url_visit", "Contact Visited / Clicked URL"),
    ("list_add", "Added to Mailing List"),
    ("list_remove", "Removed from Mailing List"),
    ("contact_create", "Contact Created / Imported"),
]

CHANGE_OPERATORS = [
    ("changed_to", "Changes to (Exact Value)"),
    ("changed_to_except", "Changes to Anything Except"),
    ("changed", "Any Value Change"),
    ("is_set", "Becomes Non-Empty"),
    ("is_empty", "Becomes Empty"),
]

MAILING_MATCH_MODES = [
    ("any", "Any Email"),
    ("subject_contains", "Subject or Internal Name Contains"),
    ("exact_subject_or_internal", "Exact Subject or Internal Name"),
    ("template", "Specific Template / Mailing"),
    ("category", "Report Category"),
]


def _normalize_scalar(field_obj, raw_value):
    """Normalize a contact field value or trigger string for reliable comparison."""
    if field_obj and field_obj.type == "boolean":
        if isinstance(raw_value, bool):
            return raw_value
        txt = "" if raw_value is False or raw_value is None else str(raw_value).strip().lower()
        return txt in ("1", "true", "yes", "y", "on")
    if field_obj and field_obj.type in ("integer", "float", "monetary"):
        if raw_value is False or raw_value is None or raw_value == "":
            return None
        try:
            return float(raw_value)
        except (TypeError, ValueError):
            return str(raw_value).strip().lower()
    if field_obj and field_obj.type == "many2one":
        if hasattr(raw_value, "id"):
            return raw_value.id or False
        if isinstance(raw_value, int):
            return raw_value or False
        return str(raw_value or "").strip().lower()
    if raw_value is False or raw_value is None:
        return ""
    return str(raw_value).strip().lower()


def _mailing_matches_pattern(mailing, match_mode, pattern="", template=None, category=False):
    if match_mode == "any":
        return True
    if not mailing:
        return False
    if match_mode == "template":
        if not template:
            return False
        if mailing.id == template.id:
            return True
        tmpl_subj = (template.subject or "").strip().lower()
        tmpl_int = (template.drip_internal_name or "").strip().lower()
        m_subj = (mailing.subject or "").strip().lower()
        m_int = (mailing.drip_internal_name or "").strip().lower()
        return bool((tmpl_subj and m_subj == tmpl_subj) or (tmpl_int and m_int == tmpl_int))
    if match_mode == "category":
        return bool(category and mailing.drip_report_category == category)

    clean_pat = (pattern or "").strip().lower()
    if not clean_pat:
        return False
    candidates = [
        (mailing.drip_internal_name or "").strip().lower(),
        (mailing.subject or "").strip().lower(),
        (mailing.drip_display_subject or "").strip().lower(),
    ]
    if match_mode == "exact_subject_or_internal":
        return any(c == clean_pat for c in candidates if c)
    return any(clean_pat in c for c in candidates if c)


class DripVisualWorkflow(models.Model):
    _name = "drip.workflow"
    _description = "Visual Automation Workflow"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "sequence asc, name asc, id asc"

    name = fields.Char(string="Workflow Name", required=True, tracking=True)
    code = fields.Char(string="Technical Code", index=True, copy=False)
    active = fields.Boolean(string="Active", default=True, tracking=True)
    sequence = fields.Integer(string="Sequence", default=10)
    description = fields.Text(string="Description")

    trigger_ids = fields.One2many("drip.workflow.trigger", "workflow_id", string="Triggers (Any Matches)", copy=True)
    contact_domain = fields.Char(
        string="Contact Filter Domain",
        default="[]",
        help="Additional Odoo domain evaluated against mailing.contact before executing actions.",
    )
    engagement_rule_match = fields.Selection(
        [
            ("all", "ALL Email Conditions Must Match (AND)"),
            ("any", "ANY Email Condition Matches (OR)"),
        ],
        string="Email Condition Logic",
        default="all",
        required=True,
    )
    engagement_rule_ids = fields.One2many(
        "drip.workflow.engagement.rule",
        "workflow_id",
        string="Email Engagement Conditions",
        copy=True,
    )

    action_group_id = fields.Many2one(
        "drip.action.group",
        string="Reusable Action Group",
        ondelete="set null",
        help="Optional Action Group executed for every contact that passes this workflow's triggers & filters.",
    )
    action_ids = fields.One2many("drip.workflow.action", "workflow_id", string="Workflow Actions", copy=True)

    reentry_policy = fields.Selection(
        [
            ("always", "Every Time Trigger Matches"),
            ("once", "Once Per Contact"),
            ("cooldown", "Cooldown Period Between Runs"),
        ],
        string="Re-entry Policy",
        default="always",
        required=True,
    )
    cooldown_minutes = fields.Integer(string="Cooldown (Minutes)", default=60)
    sync_list_rules_after = fields.Boolean(
        string="Sync Dynamic List Rules After Actions",
        default=False,
        help="Re-evaluate Dynamic Mailing List Rules for the contact after this workflow executes.",
    )

    last_executed_at = fields.Datetime(string="Last Executed", readonly=True)
    log_ids = fields.One2many("drip.workflow.log", "workflow_id", string="Execution Logs")
    execution_count = fields.Integer(string="Executions", compute="_compute_execution_count")

    @api.constrains("contact_domain", "cooldown_minutes")
    def _check_workflow(self):
        for rec in self:
            if rec.contact_domain:
                _parse_domain_safely(rec.contact_domain)
            if rec.cooldown_minutes < 0:
                raise ValidationError(_("Cooldown (Minutes) cannot be negative."))

    @api.depends("log_ids")
    def _compute_execution_count(self):
        Log = self.env["drip.workflow.log"].sudo()
        counts = {}
        if self.ids:
            for wf, cnt in Log._read_group([("workflow_id", "in", self.ids), ("status", "=", "executed")], ["workflow_id"], ["__count"]):
                counts[wf.id] = cnt
        for rec in self:
            rec.execution_count = counts.get(rec.id, 0)

    def action_view_logs(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Execution Logs: %s") % self.name,
            "res_model": "drip.workflow.log",
            "view_mode": "list,form",
            "domain": [("workflow_id", "=", self.id)],
            "context": {"default_workflow_id": self.id},
        }

    def _matches_contact_domain(self, contact):
        self.ensure_one()
        domain = _parse_domain_safely(self.contact_domain)
        if not domain:
            return True
        return bool(self.env["mailing.contact"].sudo().search_count([("id", "=", contact.id)] + domain))

    def _matches_engagement_rules(self, contact):
        self.ensure_one()
        rules = self.engagement_rule_ids.sorted(key=lambda r: (r.sequence, r.id))
        if not rules:
            return True
        results = [rule._evaluate_for_contact(contact) for rule in rules]
        return all(results) if self.engagement_rule_match == "all" else any(results)

    def _allows_reentry(self, contact):
        self.ensure_one()
        if self.reentry_policy == "always":
            return True
        Log = self.env["drip.workflow.log"].sudo()
        if self.reentry_policy == "once":
            return not Log.search_count([
                ("workflow_id", "=", self.id),
                ("contact_id", "=", contact.id),
                ("status", "=", "executed"),
            ])
        if self.reentry_policy == "cooldown" and self.cooldown_minutes > 0:
            cutoff = fields.Datetime.now() - timedelta(minutes=self.cooldown_minutes)
            return not Log.search_count([
                ("workflow_id", "=", self.id),
                ("contact_id", "=", contact.id),
                ("status", "=", "executed"),
                ("executed_at", ">=", cutoff),
            ])
        return True

    def _run_for_contact(self, contact, trigger_type="", trigger_detail="", bypass_reentry=False):
        self.ensure_one()
        if not self.active or not contact or not contact.exists():
            return False

        stack = set(self.env.context.get("_drip_wf_stack") or ())
        if (self.id, contact.id) in stack:
            return False

        if not bypass_reentry and not self._allows_reentry(contact):
            return False
        if not self._matches_contact_domain(contact):
            return False
        if not self._matches_engagement_rules(contact):
            return False

        new_stack = tuple(stack | {(self.id, contact.id)})
        wf_self = self.sudo().with_context(_drip_wf_stack=new_stack)
        contact_ctx = contact.sudo().with_context(_drip_wf_stack=new_stack)

        summaries = []
        status = "executed"
        Pending = self.env["drip.workflow.pending.step"].sudo()
        now = fields.Datetime.now()

        try:
            with self.env.cr.savepoint():
                added_list_ids = set()
                if wf_self.action_group_id and wf_self.action_group_id.active:
                    ag_summary = wf_self.action_group_id.execute_for_contact(contact_ctx, workflow=wf_self)
                    if ag_summary:
                        summaries.append(f"[{wf_self.action_group_id.name}] {ag_summary}")
                    ag_steps = wf_self.action_group_id.step_ids.filtered(lambda s: s.active).sorted(key=lambda s: (s.sequence, s.id))
                    for ag_step in ag_steps:
                        if ag_step.action_type == "add_to_list":
                            lst = ag_step._resolve_target_mailing_list(create=False)
                            if lst:
                                added_list_ids.add(lst.id)
                        if ag_step.delay_days > 0 or ag_step.delay_minutes > 0:
                            break

                actions = wf_self.action_ids.filtered(lambda a: a.active).sorted(key=lambda a: (a.sequence, a.id))
                cumulative_delay = timedelta(0)
                for idx, act in enumerate(actions):
                    if cumulative_delay.total_seconds() > 0:
                        Pending.create({
                            "workflow_id": wf_self.id,
                            "workflow_action_id": act.id,
                            "contact_id": contact_ctx.id,
                            "scheduled_at": now + cumulative_delay,
                        })
                        summaries.append(_("Scheduled '%s' for %s") % (act.name, now + cumulative_delay))
                    else:
                        step_note = act._execute_for_contact(contact_ctx, workflow=wf_self)
                        if step_note:
                            summaries.append(step_note)
                        if act.action_type == "add_to_list":
                            lst = act._resolve_target_mailing_list(create=False)
                            if lst:
                                added_list_ids.add(lst.id)

                    if idx < len(actions) - 1 and (act.delay_days > 0 or act.delay_minutes > 0):
                        cumulative_delay += timedelta(days=act.delay_days, minutes=act.delay_minutes)

                if wf_self.sync_list_rules_after:
                    self.env["drip.mailing.list.rule"].sudo().with_context(_drip_wf_stack=new_stack)._sync_contact_membership(
                        contact_ctx,
                        exclude_removal_list_ids=added_list_ids,
                    )
                    summaries.append(_("Synced Dynamic List Rules"))
        except Exception as exc:
            status = "error"
            summaries.append(_("ERROR: %s") % exc)
            _logger.warning("Visual Workflow '%s' failed on contact %s: %s", self.name, contact.id, exc)

        self.env["drip.workflow.log"].sudo().create({
            "workflow_id": self.id,
            "contact_id": contact.id,
            "trigger_type": trigger_type or "manual",
            "trigger_detail": (trigger_detail or "")[:250],
            "status": status,
            "summary": "\n".join(summaries) or _("Executed with no changes."),
            "executed_at": now,
        })
        if status == "executed":
            self.sudo().write({"last_executed_at": now})
        return status == "executed"

    def action_run_on_matching_contacts(self):
        """Manually evaluate filters and run this workflow against all currently matching contacts."""
        self.ensure_one()
        Contact = self.env["mailing.contact"].sudo()
        domain = _parse_domain_safely(self.contact_domain)
        candidates = Contact.search(domain)
        executed = 0
        for contact in candidates:
            if self._run_for_contact(contact, trigger_type="manual", trigger_detail="Manual batch run"):
                executed += 1
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Workflow Executed"),
                "message": _("Evaluated %d candidate(s); executed workflow on %d matching contact(s).") % (len(candidates), executed),
                "type": "success",
                "sticky": False,
            },
        }

    # -------------------------------------------------------------------------
    # Real-time event dispatchers
    # -------------------------------------------------------------------------

    @api.model
    def _get_watched_field_names(self):
        triggers = self.env["drip.workflow.trigger"].sudo().search([
            ("workflow_id.active", "=", True),
            ("trigger_type", "=", "field_change"),
        ])
        names = set()
        for trig in triggers:
            fname = (trig.field_id and trig.field_id.name) or trig.field_name
            if fname:
                names.add(fname)
        return names

    @api.model
    def _has_active_triggers(self, trigger_types):
        return bool(self.env["drip.workflow.trigger"].sudo().search_count([
            ("workflow_id.active", "=", True),
            ("trigger_type", "in", list(trigger_types)),
        ]))

    @api.model
    def _handle_contact_created(self, contacts, vals_list=None):
        if not contacts:
            return
        Trigger = self.env["drip.workflow.trigger"].sudo()
        create_trigs = Trigger.search([
            ("workflow_id.active", "=", True),
            ("trigger_type", "=", "contact_create"),
        ])
        field_trigs = Trigger.search([
            ("workflow_id.active", "=", True),
            ("trigger_type", "=", "field_change"),
            ("also_on_create", "=", True),
        ])
        list_trigs = Trigger.search([
            ("workflow_id.active", "=", True),
            ("trigger_type", "=", "list_add"),
        ])
        for idx, contact in enumerate(contacts.exists()):
            vals = vals_list[idx] if (vals_list and idx < len(vals_list)) else {}
            for trig in create_trigs:
                trig.workflow_id._run_for_contact(
                    contact, trigger_type="contact_create", trigger_detail=_("Contact created")
                )
            for trig in field_trigs:
                fname = trig._effective_field_name()
                if not fname or fname not in contact._fields:
                    continue
                if vals and fname not in vals:
                    continue
                if trig._matches_field_change(contact, old_val=False, new_val=contact[fname], is_create=True):
                    trig.workflow_id._run_for_contact(
                        contact,
                        trigger_type="field_change",
                        trigger_detail=f"{fname} = {contact[fname]} (on create)",
                    )
            if list_trigs and contact.list_ids:
                for trig in list_trigs:
                    if trig._matches_list_event(contact.list_ids):
                        trig.workflow_id._run_for_contact(
                            contact,
                            trigger_type="list_add",
                            trigger_detail=", ".join(contact.list_ids.mapped("name")),
                        )

    @api.model
    def _handle_field_changes(self, before_map, written_fields):
        if not before_map or not written_fields:
            return
        Trigger = self.env["drip.workflow.trigger"].sudo()
        triggers = Trigger.search([
            ("workflow_id.active", "=", True),
            ("trigger_type", "=", "field_change"),
        ])
        if not triggers:
            return
        relevant = [t for t in triggers if t._effective_field_name() in written_fields]
        if not relevant:
            return

        Contact = self.env["mailing.contact"].sudo()
        for cid, old_vals in before_map.items():
            contact = Contact.browse(cid).exists()
            if not contact:
                continue
            for trig in relevant:
                fname = trig._effective_field_name()
                if fname not in old_vals or fname not in contact._fields:
                    continue
                old_val = old_vals[fname]
                new_val = contact[fname]
                if trig._matches_field_change(contact, old_val=old_val, new_val=new_val, is_create=False):
                    trig.workflow_id._run_for_contact(
                        contact,
                        trigger_type="field_change",
                        trigger_detail=f"{fname}: {old_val!r} -> {new_val!r}",
                    )

    @api.model
    def _handle_list_changes(self, before_list_map):
        if not before_list_map:
            return
        Trigger = self.env["drip.workflow.trigger"].sudo()
        add_trigs = Trigger.search([("workflow_id.active", "=", True), ("trigger_type", "=", "list_add")])
        rem_trigs = Trigger.search([("workflow_id.active", "=", True), ("trigger_type", "=", "list_remove")])
        if not add_trigs and not rem_trigs:
            return
        Contact = self.env["mailing.contact"].sudo()
        List = self.env["mailing.list"].sudo()
        for cid, old_list_ids in before_list_map.items():
            contact = Contact.browse(cid).exists()
            if not contact:
                continue
            new_list_ids = set(contact.list_ids.ids)
            added_ids = new_list_ids - old_list_ids
            removed_ids = old_list_ids - new_list_ids
            if added_ids and add_trigs:
                added_lists = List.browse(list(added_ids))
                for trig in add_trigs:
                    if trig._matches_list_event(added_lists):
                        trig.workflow_id._run_for_contact(
                            contact,
                            trigger_type="list_add",
                            trigger_detail=", ".join(added_lists.mapped("name")),
                        )
            if removed_ids and rem_trigs:
                removed_lists = List.browse(list(removed_ids))
                for trig in rem_trigs:
                    if trig._matches_list_event(removed_lists):
                        trig.workflow_id._run_for_contact(
                            contact,
                            trigger_type="list_remove",
                            trigger_detail=", ".join(removed_lists.mapped("name")),
                        )

    @api.model
    def _resolve_contact_from_trace(self, trace):
        Contact = self.env["mailing.contact"].sudo()
        if not trace:
            return Contact.browse()
        if trace.model == "mailing.contact" and trace.res_id:
            c = Contact.browse(trace.res_id).exists()
            if c:
                return c
        if trace.email:
            return Contact.search([("email", "=ilike", trace.email.strip())], limit=1)
        return Contact.browse()

    @api.model
    def _handle_email_event(self, event_kind, traces):
        if not traces:
            return
        Trigger = self.env["drip.workflow.trigger"].sudo()
        triggers = Trigger.search([
            ("workflow_id.active", "=", True),
            ("trigger_type", "=", event_kind),
        ])
        if not triggers:
            return
        for trace in traces:
            contact = self._resolve_contact_from_trace(trace)
            if not contact:
                continue
            mailing = trace.mass_mailing_id
            for trig in triggers:
                if trig._matches_email_event(mailing, trace=trace):
                    subj = (mailing and (mailing.drip_internal_name or mailing.subject)) or _("Email")
                    trig.workflow_id._run_for_contact(
                        contact,
                        trigger_type=event_kind,
                        trigger_detail=subj,
                    )

    @api.model
    def _handle_url_visit(self, contact, url="", mailing_trace=None):
        if not contact or not contact.exists():
            return 0
        Trigger = self.env["drip.workflow.trigger"].sudo()
        triggers = Trigger.search([
            ("workflow_id.active", "=", True),
            ("trigger_type", "=", "url_visit"),
        ])
        if not triggers:
            return 0

        # Deduplicate rapid redirect hits (tracked link click -> landing page GET within 60s)
        Log = self.env["drip.workflow.log"].sudo()
        recent_cutoff = fields.Datetime.now() - timedelta(seconds=60)
        ran = 0
        for trig in triggers:
            if not trig._matches_url_visit(url):
                continue
            recent = Log.search_count([
                ("workflow_id", "=", trig.workflow_id.id),
                ("contact_id", "=", contact.id),
                ("trigger_type", "=", "url_visit"),
                ("status", "=", "executed"),
                ("executed_at", ">=", recent_cutoff),
            ])
            if recent:
                continue
            if trig.workflow_id._run_for_contact(
                contact,
                trigger_type="url_visit",
                trigger_detail=url or "",
            ):
                ran += 1
        return ran

    @api.model
    def _ensure_default_workflows(self):
        """Idempotently seed the 7 SharpSpring-parity Visual Workflows by unique code."""
        Workflow = self.sudo()
        List = self.env["mailing.list"].sudo()
        Field = self.env["ir.model.fields"].sudo()
        AG = self.env["drip.action.group"].sudo()

        def _get_list(name):
            rec = List.search([("name", "=ilike", name)], limit=1)
            if not rec:
                rec = List.create({"name": name})
            return rec

        def _get_field(fname):
            return Field.search([("model", "=", "mailing.contact"), ("name", "=", fname)], limit=1)

        list_no_launch_open = _get_list("Has not opened any launch email")
        list_live = _get_list("All Live Contacts [SEND TO ALL]")
        list_registered = _get_list("All REGISTERED members")
        list_already_reg = _get_list("Members who are already registered (work/personal)")
        list_engaged_unreg = _get_list("ENGAGED UN-registered")
        list_unengaged_unreg = _get_list("UN-ENGAGED UN-registered")
        list_us_non_reg = _get_list("All US Non-Reg Contacts - not InterAm group")

        ag_names = [
            "NEW GROUP LAUNCH EMAILS",
            "[ENI] Aetna - Launch Emails - 3,4,5",
            "Aetna - Group Launch Emails (IDB: Spanish)",
        ]
        ag_recs = AG.browse()
        for nm in ag_names:
            found = AG.search([("name", "=ilike", nm)], limit=1)
            if found:
                ag_recs |= found

        f_check_eng = _get_field("x_studio_check_for_engagement")
        f_status_live = _get_field("x_studio_aetna_status_live")
        f_reg_manual = _get_field("x_studio_registered_manual_action")
        f_app_uniq_reg = _get_field("x_studio_app_unique_registered")
        f_app_reg = _get_field("x_studio_app_registered")
        f_are_you_reg = _get_field("x_studio_are_you_registered_with_vhealth_by_aetna")
        f_not_reg_anymore = _get_field("x_studio_not_registered_anymore")
        f_sub_client = _get_field("x_studio_sub_client")
        f_talent_trust = _get_field("x_studio_is_group_talent_trust")
        f_cohort = _get_field("x_studio_cohort_group")

        presets = [
            {
                "code": "wf_unengaged_launch_emails",
                "name": "1. Member Not Engaged with ANY vHealth Launch Email",
                "sequence": 10,
                "description": (
                    "Triggers when Check for engagement changes to True and the contact has not opened "
                    "vHealth Launch #1, #2, #3, or #4. Adds to 'Has not opened any launch email' and can push to Google Sheets / Webhook."
                ),
                "engagement_rule_match": "all",
                "triggers": [
                    {
                        "sequence": 10,
                        "trigger_type": "field_change",
                        "field_id": f_check_eng.id if f_check_eng else False,
                        "field_name": "x_studio_check_for_engagement",
                        "change_operator": "changed_to",
                        "trigger_value": "True",
                        "also_on_create": True,
                    }
                ],
                "engagement_rules": [
                    {"sequence": 10, "engagement_operator": "not_opened", "mailing_match_mode": "subject_contains", "mailing_pattern": "vHealth - Launch #1"},
                    {"sequence": 20, "engagement_operator": "not_opened", "mailing_match_mode": "subject_contains", "mailing_pattern": "vHealth - Launch #2"},
                    {"sequence": 30, "engagement_operator": "not_opened", "mailing_match_mode": "subject_contains", "mailing_pattern": "vHealth - Launch #3"},
                    {"sequence": 40, "engagement_operator": "not_opened", "mailing_match_mode": "subject_contains", "mailing_pattern": "vHealth - Launch #4"},
                ],
                "actions": [
                    {
                        "sequence": 10,
                        "action_type": "add_to_list",
                        "target_mailing_list_id": list_no_launch_open.id,
                        "target_list_name": list_no_launch_open.name,
                    },
                    {
                        "sequence": 20,
                        "active": False,
                        "action_type": "gsheet_push",
                        "gsheet_worksheet_name": "Sheet1",
                        "gsheet_field_map": "Email=email\nGroup=x_studio_sub_client",
                    },
                ],
            },
            {
                "code": "wf_aetna_status_live",
                "name": "2. Aetna Status Live Changes to True -> Add to LIVE List",
                "sequence": 20,
                "description": "Triggers when Aetna Status Live? becomes True and adds the contact to All Live Contacts [SEND TO ALL].",
                "contact_domain": "[('email', 'ilike', '@')]",
                "triggers": [
                    {
                        "sequence": 10,
                        "trigger_type": "field_change",
                        "field_id": f_status_live.id if f_status_live else False,
                        "field_name": "x_studio_aetna_status_live",
                        "change_operator": "changed_to",
                        "trigger_value": "True",
                        "also_on_create": True,
                    }
                ],
                "actions": [
                    {
                        "sequence": 10,
                        "action_type": "add_to_list",
                        "target_mailing_list_id": list_live.id,
                        "target_list_name": list_live.name,
                    }
                ],
            },
            {
                "code": "wf_unengaged_launch_opened",
                "name": "3. Unengaged Launch Member Opened Any Email",
                "sequence": 30,
                "description": "When a member in 'Has not opened any launch email' opens any email, removes them from that list (and optionally logs to Re-engaged sheet).",
                "contact_domain": repr([("list_ids", "in", [list_no_launch_open.id])]),
                "triggers": [
                    {
                        "sequence": 10,
                        "trigger_type": "email_open",
                        "mailing_match_mode": "any",
                        "ignore_robot_opens": True,
                    }
                ],
                "actions": [
                    {
                        "sequence": 10,
                        "active": False,
                        "action_type": "gsheet_push",
                        "gsheet_worksheet_name": "Re-engaged",
                        "gsheet_field_map": "Email=email\nGroup=x_studio_sub_client",
                    },
                    {
                        "sequence": 20,
                        "action_type": "remove_from_list",
                        "target_mailing_list_id": list_no_launch_open.id,
                        "target_list_name": list_no_launch_open.name,
                    },
                ],
            },
            {
                "code": "wf_register_status_yes",
                "name": "4. When Contact Register Status Changes to Yes",
                "sequence": 40,
                "description": (
                    "When Registered - Manual Action becomes True, or App - UNIQUE Registered / App - Registered becomes Yes: "
                    "adds to Registered & Live lists, removes from Unregistered lists, excludes from Launch Action Groups, and sets Cohort Group = TH if empty."
                ),
                "triggers": [
                    {
                        "sequence": 10,
                        "trigger_type": "field_change",
                        "field_id": f_reg_manual.id if f_reg_manual else False,
                        "field_name": "x_studio_registered_manual_action",
                        "change_operator": "changed_to",
                        "trigger_value": "True",
                        "also_on_create": True,
                    },
                    {
                        "sequence": 20,
                        "trigger_type": "field_change",
                        "field_id": f_app_uniq_reg.id if f_app_uniq_reg else False,
                        "field_name": "x_studio_app_unique_registered",
                        "change_operator": "changed_to",
                        "trigger_value": "Yes",
                        "also_on_create": True,
                    },
                    {
                        "sequence": 30,
                        "trigger_type": "field_change",
                        "field_id": f_app_reg.id if f_app_reg else False,
                        "field_name": "x_studio_app_registered",
                        "change_operator": "changed_to",
                        "trigger_value": "Yes",
                        "also_on_create": True,
                    },
                ],
                "actions": [
                    {"sequence": 10, "action_type": "add_to_list", "target_mailing_list_id": list_registered.id, "target_list_name": list_registered.name},
                    {"sequence": 20, "action_type": "remove_from_list", "target_mailing_list_id": list_engaged_unreg.id, "target_list_name": list_engaged_unreg.name},
                    {"sequence": 30, "action_type": "remove_from_list", "target_mailing_list_id": list_us_non_reg.id, "target_list_name": list_us_non_reg.name},
                    {"sequence": 40, "action_type": "remove_from_list", "target_mailing_list_id": list_unengaged_unreg.id, "target_list_name": list_unengaged_unreg.name},
                    {
                        "sequence": 50,
                        "action_type": "exclude_from_action_group",
                        "target_action_group_ids": [(6, 0, ag_recs.ids)] if ag_recs else False,
                        "target_action_group_names": ", ".join(ag_names),
                    },
                    {"sequence": 60, "action_type": "add_to_list", "target_mailing_list_id": list_live.id, "target_list_name": list_live.name},
                    {
                        "sequence": 70,
                        "action_type": "update_contact",
                        "field_id": f_cohort.id if f_cohort else False,
                        "field_name": "x_studio_cohort_group",
                        "field_value": "TH",
                        "update_mode": "if_empty",
                    },
                ],
            },
            {
                "code": "wf_unengaged_unregistered_opened_vhealth",
                "name": "5. Unengaged Unregistered Opened ANY vHealth Email",
                "sequence": 50,
                "description": "Moves a member in UN-ENGAGED UN-registered to ENGAGED UN-registered when they open any vHealth email.",
                "contact_domain": repr([("list_ids", "in", [list_unengaged_unreg.id])]),
                "triggers": [
                    {
                        "sequence": 10,
                        "trigger_type": "email_open",
                        "mailing_match_mode": "subject_contains",
                        "mailing_pattern": "vHealth",
                        "ignore_robot_opens": True,
                    }
                ],
                "actions": [
                    {"sequence": 10, "action_type": "remove_from_list", "target_mailing_list_id": list_unengaged_unreg.id, "target_list_name": list_unengaged_unreg.name},
                    {"sequence": 20, "action_type": "add_to_list", "target_mailing_list_id": list_engaged_unreg.id, "target_list_name": list_engaged_unreg.name},
                ],
            },
            {
                "code": "wf_not_talent_trust",
                "name": "6. Member is NOT Talent Trust",
                "sequence": 60,
                "description": "Sets 'Is group: Talent Trust?' to 'NOT TT' whenever Sub-Client changes to anything except 'Talent Trust'.",
                "triggers": [
                    {
                        "sequence": 10,
                        "trigger_type": "field_change",
                        "field_id": f_sub_client.id if f_sub_client else False,
                        "field_name": "x_studio_sub_client",
                        "change_operator": "changed_to_except",
                        "trigger_value": "Talent Trust",
                        "also_on_create": True,
                    }
                ],
                "actions": [
                    {
                        "sequence": 10,
                        "action_type": "update_contact",
                        "field_id": f_talent_trust.id if f_talent_trust else False,
                        "field_name": "x_studio_is_group_talent_trust",
                        "field_value": "NOT TT",
                        "update_mode": "overwrite",
                    }
                ],
            },
            {
                "code": "wf_aetna_stop_register",
                "name": "7. [Aetna] Stop Register - vHealth App",
                "sequence": 70,
                "description": "Triggers when a contact clicks or visits the /stop-register/ URL; marks them registered, stops reminders, and adds to registered lists.",
                "sync_list_rules_after": False,
                "triggers": [
                    {
                        "sequence": 10,
                        "trigger_type": "url_visit",
                        "url_match_mode": "contains",
                        "url_pattern": "stop-register",
                    }
                ],
                "actions": [
                    {"sequence": 10, "action_type": "update_contact", "field_id": f_app_reg.id if f_app_reg else False, "field_name": "x_studio_app_registered", "field_value": "Yes", "update_mode": "overwrite"},
                    {"sequence": 20, "action_type": "update_contact", "field_id": f_app_uniq_reg.id if f_app_uniq_reg else False, "field_name": "x_studio_app_unique_registered", "field_value": "Yes", "update_mode": "overwrite"},
                    {"sequence": 30, "action_type": "update_contact", "field_id": f_are_you_reg.id if f_are_you_reg else False, "field_name": "x_studio_are_you_registered_with_vhealth_by_aetna", "field_value": "Yes", "update_mode": "overwrite"},
                    {"sequence": 40, "action_type": "update_contact", "field_id": f_not_reg_anymore.id if f_not_reg_anymore else False, "field_name": "x_studio_not_registered_anymore", "field_value": "True", "update_mode": "overwrite"},
                    {"sequence": 50, "action_type": "add_to_list", "target_mailing_list_id": list_already_reg.id, "target_list_name": list_already_reg.name},
                    {"sequence": 60, "action_type": "add_to_list", "target_mailing_list_id": list_registered.id, "target_list_name": list_registered.name},
                ],
            },
        ]

        created_count = 0
        for spec in presets:
            if Workflow.search([("code", "=", spec["code"])], limit=1):
                continue
            vals = {
                "code": spec["code"],
                "name": spec["name"],
                "sequence": spec["sequence"],
                "description": spec.get("description", ""),
                "contact_domain": spec.get("contact_domain", "[]"),
                "engagement_rule_match": spec.get("engagement_rule_match", "all"),
                "sync_list_rules_after": spec.get("sync_list_rules_after", False),
                "trigger_ids": [(0, 0, t) for t in spec.get("triggers", [])],
                "engagement_rule_ids": [(0, 0, e) for e in spec.get("engagement_rules", [])],
                "action_ids": [(0, 0, {k: v for k, v in a.items() if v is not False or k == "active"}) for a in spec.get("actions", [])],
            }
            Workflow.create(vals)
            created_count += 1
        return created_count


class DripWorkflowTrigger(models.Model):
    _name = "drip.workflow.trigger"
    _description = "Visual Workflow Trigger"
    _order = "sequence asc, id asc"

    workflow_id = fields.Many2one("drip.workflow", string="Workflow", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(string="Sequence", default=10)
    name = fields.Char(string="Trigger Summary", compute="_compute_name", store=True)
    trigger_type = fields.Selection(TRIGGER_TYPES, string="Trigger Type", required=True, default="field_change")

    # Field change options
    field_id = fields.Many2one(
        "ir.model.fields",
        string="Contact Field",
        domain="[('model', '=', 'mailing.contact'), ('store', '=', True)]",
        ondelete="set null",
    )
    field_name = fields.Char(string="Technical Field Name")
    change_operator = fields.Selection(CHANGE_OPERATORS, string="Condition", default="changed_to")
    trigger_value = fields.Char(string="Value")
    also_on_create = fields.Boolean(string="Also Trigger on Contact Import / Create", default=True)

    # Email open / click options
    mailing_match_mode = fields.Selection(MAILING_MATCH_MODES, string="Email Match", default="any")
    mailing_pattern = fields.Char(string="Subject / Internal Name Pattern")
    mailing_template_id = fields.Many2one("mailing.mailing", string="Email Template", ondelete="set null")
    report_category = fields.Selection(REPORT_CATEGORY_SELECTION, string="Report Category")
    ignore_robot_opens = fields.Boolean(
        string="Ignore Security Scanner / Bot Opens",
        default=True,
        help="Skips opens immediately accompanied by suspected security-scanner bot clicks.",
    )

    # URL visit options
    url_match_mode = fields.Selection(
        [("contains", "URL Contains"), ("exact", "Exact URL / Path")],
        string="URL Match",
        default="contains",
    )
    url_pattern = fields.Char(string="URL Pattern", help="e.g. 'stop-register' or 'https://info.vhealth-teladochealth.com/stop-register/'")

    # Mailing list options
    mailing_list_id = fields.Many2one("mailing.list", string="Mailing List", ondelete="set null")
    list_name_pattern = fields.Char(string="List Name (Fallback)")

    def _effective_field_name(self):
        return (self.field_id and self.field_id.name) or (self.field_name or "").strip()

    @api.depends(
        "trigger_type",
        "field_id",
        "field_id.field_description",
        "field_name",
        "change_operator",
        "trigger_value",
        "mailing_match_mode",
        "mailing_pattern",
        "mailing_template_id",
        "report_category",
        "url_match_mode",
        "url_pattern",
        "mailing_list_id",
        "list_name_pattern",
    )
    def _compute_name(self):
        op_labels = dict(CHANGE_OPERATORS)
        for rec in self:
            if rec.trigger_type == "field_change":
                fname = (rec.field_id and rec.field_id.field_description) or rec.field_name or _("Field")
                op_lbl = op_labels.get(rec.change_operator, rec.change_operator or "")
                val_part = f" '{rec.trigger_value}'" if rec.change_operator in ("changed_to", "changed_to_except") else ""
                rec.name = f"{fname} {op_lbl}{val_part}"
            elif rec.trigger_type in ("email_open", "email_click"):
                verb = _("Opened") if rec.trigger_type == "email_open" else _("Clicked")
                if rec.mailing_match_mode == "any":
                    target = _("Any Email")
                elif rec.mailing_match_mode == "template" and rec.mailing_template_id:
                    target = rec.mailing_template_id.subject or rec.mailing_template_id.drip_internal_name or _("Template")
                elif rec.mailing_match_mode == "category":
                    target = rec.report_category or _("Category")
                else:
                    target = rec.mailing_pattern or _("Email")
                rec.name = f"{verb}: {target}"
            elif rec.trigger_type == "url_visit":
                rec.name = _("URL %s '%s'") % (rec.url_match_mode or "contains", rec.url_pattern or "")
            elif rec.trigger_type in ("list_add", "list_remove"):
                verb = _("Added to") if rec.trigger_type == "list_add" else _("Removed from")
                lname = (rec.mailing_list_id and rec.mailing_list_id.name) or rec.list_name_pattern or _("List")
                rec.name = f"{verb} {lname}"
            elif rec.trigger_type == "contact_create":
                rec.name = _("Contact Created / Imported")
            else:
                rec.name = rec.trigger_type or _("Trigger")

    def _matches_field_change(self, contact, old_val, new_val, is_create=False):
        self.ensure_one()
        fname = self._effective_field_name()
        if not fname or fname not in contact._fields:
            return False
        field_obj = contact._fields[fname]
        old_norm = _normalize_scalar(field_obj, old_val)
        new_norm = _normalize_scalar(field_obj, new_val)

        if not is_create and old_norm == new_norm:
            return False

        op = self.change_operator or "changed_to"
        if op == "changed":
            return True if not is_create else bool(new_norm)
        if op == "is_set":
            return bool(new_norm) and (is_create or not bool(old_norm))
        if op == "is_empty":
            return (not bool(new_norm)) and (not is_create and bool(old_norm))

        target_norm = _normalize_scalar(field_obj, self.trigger_value)
        if op == "changed_to":
            return new_norm == target_norm
        if op == "changed_to_except":
            return bool(new_norm) and new_norm != target_norm
        return False

    def _matches_email_event(self, mailing, trace=None):
        self.ensure_one()
        if self.trigger_type == "email_open" and self.ignore_robot_opens and trace:
            if self._is_suspected_robot_open(trace):
                return False
        return _mailing_matches_pattern(
            mailing,
            self.mailing_match_mode or "any",
            pattern=self.mailing_pattern,
            template=self.mailing_template_id,
            category=self.report_category,
        )

    def _is_suspected_robot_open(self, trace):
        if not trace or not trace.open_datetime or trace.reply_datetime:
            return False
        clicks = trace.links_click_ids
        if not clicks:
            return False
        if "drip.robot.click.rule" in self.env:
            rules = self.env["drip.robot.click.rule"].sudo().search([("active", "=", True)], limit=1)
            window_sec = rules.robot_window_seconds if rules and hasattr(rules, "robot_window_seconds") else 5
        else:
            window_sec = 5
        for click in clicks:
            if click.create_date and abs((trace.open_datetime - click.create_date).total_seconds()) <= window_sec:
                return True
        return False

    def _matches_url_visit(self, url):
        self.ensure_one()
        clean_url = (url or "").strip().lower()
        pat = (self.url_pattern or "").strip().lower()
        if not pat:
            return False
        if self.url_match_mode == "exact":
            return clean_url.rstrip("/") == pat.rstrip("/")
        return pat in clean_url

    def _matches_list_event(self, mailing_lists):
        self.ensure_one()
        if self.mailing_list_id:
            return self.mailing_list_id in mailing_lists
        pat = (self.list_name_pattern or "").strip().lower()
        if not pat:
            return bool(mailing_lists)
        return any(pat in (lst.name or "").strip().lower() for lst in mailing_lists)


class DripWorkflowEngagementRule(models.Model):
    _name = "drip.workflow.engagement.rule"
    _description = "Workflow Email Engagement Condition"
    _order = "sequence asc, id asc"

    workflow_id = fields.Many2one("drip.workflow", string="Workflow", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(string="Sequence", default=10)
    name = fields.Char(string="Condition", compute="_compute_name", store=True)
    engagement_operator = fields.Selection(
        [
            ("not_opened", "Has NOT Opened Email"),
            ("opened", "Has Opened Email"),
            ("not_clicked", "Has NOT Clicked Email"),
            ("clicked", "Has Clicked Email"),
        ],
        string="Condition",
        required=True,
        default="not_opened",
    )
    mailing_match_mode = fields.Selection(
        [
            ("subject_contains", "Subject or Internal Name Contains"),
            ("exact_subject_or_internal", "Exact Subject or Internal Name"),
            ("template", "Specific Template / Mailing"),
            ("category", "Report Category"),
            ("any", "Any Email"),
        ],
        string="Email Match",
        required=True,
        default="subject_contains",
    )
    mailing_pattern = fields.Char(string="Email Subject / Internal Name")
    mailing_template_id = fields.Many2one("mailing.mailing", string="Email Template", ondelete="set null")
    report_category = fields.Selection(REPORT_CATEGORY_SELECTION, string="Report Category")

    @api.depends("engagement_operator", "mailing_match_mode", "mailing_pattern", "mailing_template_id", "report_category")
    def _compute_name(self):
        op_labels = dict(self._fields["engagement_operator"].selection)
        for rec in self:
            op = op_labels.get(rec.engagement_operator, rec.engagement_operator or "")
            if rec.mailing_match_mode == "any":
                tgt = _("Any Email")
            elif rec.mailing_match_mode == "template" and rec.mailing_template_id:
                tgt = rec.mailing_template_id.subject or rec.mailing_template_id.drip_internal_name or _("Template")
            elif rec.mailing_match_mode == "category":
                tgt = rec.report_category or _("Category")
            else:
                tgt = rec.mailing_pattern or _("Email")
            rec.name = f"{op}: {tgt}"

    def _evaluate_for_contact(self, contact):
        self.ensure_one()
        Trace = self.env["mailing.trace"].sudo()
        dom = [("model", "=", "mailing.contact"), ("res_id", "=", contact.id)]
        if contact.email:
            dom = ["|", ("email", "=ilike", contact.email.strip())] + dom
        traces = Trace.search(dom)
        matching = traces.filtered(
            lambda t: _mailing_matches_pattern(
                t.mass_mailing_id,
                self.mailing_match_mode,
                pattern=self.mailing_pattern,
                template=self.mailing_template_id,
                category=self.report_category,
            )
        )
        if self.engagement_operator in ("opened", "not_opened"):
            has_event = any(bool(t.open_datetime or t.trace_status in ("open", "reply")) for t in matching)
            return has_event if self.engagement_operator == "opened" else (not has_event)
        has_click = any(bool(t.links_click_datetime or t.links_click_ids) for t in matching)
        return has_click if self.engagement_operator == "clicked" else (not has_click)


class DripWorkflowAction(models.Model):
    _name = "drip.workflow.action"
    _description = "Visual Workflow Action Step"
    _inherit = ["drip.action.step.mixin"]
    _order = "sequence asc, id asc"

    workflow_id = fields.Many2one("drip.workflow", string="Workflow", required=True, ondelete="cascade", index=True)
    target_action_group_ids = fields.Many2many(
        "drip.action.group",
        "drip_wf_action_exclude_group_rel",
        "action_id",
        "target_group_id",
        string="Target Action Groups",
    )


class DripWorkflowPendingStep(models.Model):
    _name = "drip.workflow.pending.step"
    _description = "Pending Delayed Workflow Step"
    _order = "scheduled_at asc, id asc"

    workflow_id = fields.Many2one("drip.workflow", string="Workflow", ondelete="cascade", index=True)
    workflow_action_id = fields.Many2one("drip.workflow.action", string="Workflow Action", ondelete="cascade")
    action_group_id = fields.Many2one("drip.action.group", string="Action Group", ondelete="cascade")
    action_group_step_id = fields.Many2one("drip.action.group.step", string="Action Group Step", ondelete="cascade")
    contact_id = fields.Many2one("mailing.contact", string="Contact", required=True, ondelete="cascade", index=True)
    scheduled_at = fields.Datetime(string="Scheduled At", required=True, index=True)
    state = fields.Selection([("pending", "Pending"), ("done", "Done"), ("error", "Error")], default="pending", index=True)
    note = fields.Text(string="Execution Note")

    @api.model
    def _cron_process_pending_steps(self):
        now = fields.Datetime.now()
        due = self.sudo().search([("state", "=", "pending"), ("scheduled_at", "<=", now)], limit=500)
        for item in due:
            step = item.workflow_action_id or item.action_group_step_id
            if not step or not item.contact_id.exists():
                item.write({"state": "done", "note": _("Skipped missing step or contact.")})
                continue
            try:
                note = step._execute_for_contact(
                    item.contact_id,
                    workflow=item.workflow_id,
                    action_group=item.action_group_id,
                )
                item.write({"state": "done", "note": note})
            except Exception as exc:
                item.write({"state": "error", "note": str(exc)})
                _logger.warning("Pending workflow step %s failed: %s", item.id, exc)
        return len(due)


class DripWorkflowLog(models.Model):
    _name = "drip.workflow.log"
    _description = "Visual Workflow Execution Log"
    _order = "executed_at desc, id desc"

    workflow_id = fields.Many2one("drip.workflow", string="Workflow", required=True, ondelete="cascade", index=True)
    contact_id = fields.Many2one("mailing.contact", string="Contact", required=True, ondelete="cascade", index=True)
    contact_email = fields.Char(related="contact_id.email", string="Email", store=True, readonly=True)
    trigger_type = fields.Char(string="Trigger Type", readonly=True)
    trigger_detail = fields.Char(string="Trigger Detail", readonly=True)
    status = fields.Selection(
        [("executed", "Executed"), ("skipped", "Skipped"), ("error", "Error")],
        string="Status",
        default="executed",
        required=True,
        index=True,
    )
    summary = fields.Text(string="Actions Summary", readonly=True)
    executed_at = fields.Datetime(string="Executed At", default=fields.Datetime.now, index=True, readonly=True)


class MailingTraceWorkflowHook(models.Model):
    _inherit = "mailing.trace"

    def set_opened(self, domain=None):
        candidate_traces = self + (self.search(domain) if domain else self.env["mailing.trace"])
        newly_opened = candidate_traces.filtered(lambda t: t.trace_status not in ("open", "reply"))
        res = super().set_opened(domain=domain)
        if newly_opened and not self.env.context.get("skip_drip_workflows"):
            try:
                self.env["drip.workflow"].sudo()._handle_email_event("email_open", newly_opened)
            except Exception as exc:
                _logger.warning("Workflow email_open trigger failed: %s", exc)
        return res

    def set_clicked(self, domain=None):
        candidate_traces = self + (self.search(domain) if domain else self.env["mailing.trace"])
        newly_clicked = candidate_traces.filtered(lambda t: not t.links_click_datetime)
        res = super().set_clicked(domain=domain)
        if newly_clicked and not self.env.context.get("skip_drip_workflows"):
            try:
                self.env["drip.workflow"].sudo()._handle_email_event("email_click", newly_clicked)
            except Exception as exc:
                _logger.warning("Workflow email_click trigger failed: %s", exc)
        return res
