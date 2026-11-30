import logging
import re
from markupsafe import escape
from odoo import api, fields, models, _
from odoo.exceptions import UserError
from ..models.imports import _get_or_create_list

_logger = logging.getLogger(__name__)

DEFAULT_PRODUCT_LINES = "\n".join([
    "001|prod-001|TH + MH|All Contacts - TH + MH",
    "002|prod-002|TH|All Contacts - TH",
    "004|prod-004|MH|All Contacts - MH",
    "007|prod-007|PC|All Contacts - PC",
])


class DripSetupWizard(models.TransientModel):
    _name = "drip.setup.wizard"
    _description = "Pipeline Email Marketing Setup & Migration Wizard"

    state = fields.Selection([("draft", "Configure"), ("done", "Completed")], default="draft", required=True)
    live_list_name = fields.Char(string="Live Contacts List Name", default="All Live Contacts [SEND TO ALL]", required=True)
    registered_list_name = fields.Char(string="Registered Members List Name", default="All REGISTERED members", required=True)
    non_registered_list_name = fields.Char(string="Unregistered Follow-up List", default="All non registered members", required=True)

    action_group_name = fields.Char(string="Action Group Name", default="NEW GROUP LAUNCH EMAILS", required=True)
    email_1_subject = fields.Char(string="Step 1 Template Subject", default="Launch #1")
    email_2_subject = fields.Char(string="Step 2 Template Subject", default="Launch #2")
    email_3_subject = fields.Char(string="Step 3 Template Subject", default="Launch #3")
    email_4_subject = fields.Char(string="Step 4 Template Subject", default="Launch #4")
    step_delay_days = fields.Integer(string="Days Between Drip Emails", default=7, required=True)

    product_mappings_text = fields.Text(
        string="Product & Cohort Rules (code|external_value|cohort|list_name)",
        default=DEFAULT_PRODUCT_LINES,
        help="One mapping per line: short_code|external_code|cohort_name|mailing_list_name",
    )

    gsheet_connection_name = fields.Char(string="Google Sheet Connection Name", default="Registrations Sync")
    gsheet_auth_type = fields.Selection(
        [("service_account", "Google Service Account"), ("webhook", "Apps Script Webhook")],
        string="Google Sheet Mode",
        default="service_account",
    )
    gsheet_spreadsheet_url = fields.Char(string="Spreadsheet URL or ID")
    gsheet_webhook_url = fields.Char(string="Webhook URL")
    gsheet_worksheet_name = fields.Char(string="Worksheet Name", default="Sheet1")

    legacy_status_html = fields.Html(string="Database Detection", compute="_compute_legacy_status_html")
    result_html = fields.Html(string="Summary", readonly=True)

    def _table_exists(self, table_name):
        self.env.cr.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = %s",
            (table_name,),
        )
        return bool(self.env.cr.fetchone())

    def _existing_columns(self, table_name):
        self.env.cr.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s",
            (table_name,),
        )
        return {r[0] for r in self.env.cr.fetchall()}

    @api.depends("live_list_name")
    def _compute_legacy_status_html(self):
        legacy_tables = (
            ("x_product_number", "Legacy Product Mapping"),
            ("vhealth_action_group", "Legacy Action Groups"),
            ("vhealth_action_group_schedule", "Legacy Scheduled Campaigns"),
            ("x_google_sheet_registr", "Legacy Google Sheet Queue"),
        )
        for rec in self:
            cols = rec._existing_columns("mailing_contact")
            studio_cols = sorted(c for c in cols if c.startswith("x_studio_"))
            found = []
            if studio_cols:
                found.append(f"<li><b>mailing.contact</b>: {len(studio_cols)} legacy Studio columns detected</li>")
            for tbl, label in legacy_tables:
                if rec._table_exists(tbl):
                    rec.env.cr.execute(f'SELECT COUNT(*) FROM "{tbl}"')
                    cnt = rec.env.cr.fetchone()[0]
                    found.append(f"<li><b>{escape(label)}</b> ({escape(tbl)}): {cnt} row(s)</li>")
            if found:
                rec.legacy_status_html = (
                    "<div class='alert alert-warning py-2 px-3 mb-2'>"
                    "<b>Legacy database records detected:</b><ul class='mb-0'>"
                    + "".join(found)
                    + "</ul></div>"
                )
            else:
                rec.legacy_status_html = (
                    "<div class='alert alert-info py-2 px-3 mb-0'>"
                    "No legacy Studio/module tables detected on this database (clean installation)."
                    "</div>"
                )

    def _ensure_list_rule(self, name, list_name, domain_str, seq=10, require_active=True, auto_import=True, sync_removals=False):
        Rule = self.env["drip.mailing.list.rule"].sudo()
        rule = Rule.search([("name", "=", name)], limit=1)
        target_list = _get_or_create_list(self.env, list_name)
        vals = {
            "name": name,
            "sequence": seq,
            "mailing_list_id": target_list.id,
            "default_list_name": list_name,
            "require_active_member": require_active,
            "filter_domain": domain_str,
            "auto_assign_on_import": auto_import,
            "sync_removals_on_import": sync_removals,
            "remove_non_matching_on_rebuild": True,
        }
        if rule:
            rule.write(vals)
            return rule, False
        return Rule.create(vals), True

    def action_apply_standard_config(self):
        self.ensure_one()
        if self.step_delay_days < 0:
            raise UserError(_("Days Between Drip Emails cannot be negative."))

        Product = self.env["drip.product.mapping"].sudo()
        ActionGroup = self.env["drip.action.group"].sudo()
        Step = self.env["drip.action.group.step"].sudo()
        Mailing = self.env["mailing.mailing"].sudo()
        EngField = self.env["ir.model.fields"].sudo().search([
            ("model", "=", "mailing.contact"),
            ("name", "=", "x_drip_check_for_engagement"),
        ], limit=1)

        notes = []

        # 1. Core Live & Registered List Rules
        _live_rule, created = self._ensure_list_rule(
            "All Live Contacts", self.live_list_name, "[]", seq=10, require_active=True, auto_import=True, sync_removals=False
        )
        notes.append(f"Live List Rule '{self.live_list_name}': {'created' if created else 'updated'}")

        reg_domain = "[('x_drip_location_qualified', '=', True), '|', ('x_drip_unique_registered', '=', 'Yes'), ('x_drip_app_registered', '=', 'Yes')]"
        _reg_rule, created = self._ensure_list_rule(
            "All Registered Members", self.registered_list_name, reg_domain, seq=20, require_active=True, auto_import=True, sync_removals=True
        )
        notes.append(f"Registered List Rule '{self.registered_list_name}': {'created' if created else 'updated'}")

        # 2. Product & Cohort Mappings + per-cohort List Rules
        seq = 10
        cohort_seen = {}
        for raw_line in (self.product_mappings_text or "").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.split("|")]
            code = parts[0] if len(parts) > 0 else ""
            ext_val = parts[1] if len(parts) > 1 else ""
            cohort = parts[2] if len(parts) > 2 else ""
            list_name = parts[3] if len(parts) > 3 else ""
            if not code:
                continue
            target_list = _get_or_create_list(self.env, list_name) if list_name else False
            prod = Product.search([("name", "=", code)], limit=1)
            p_vals = {
                "name": code,
                "sequence": seq,
                "product_value": ext_val or code,
                "cohort_name": cohort,
                "target_mailing_list_id": target_list.id if target_list else False,
            }
            if prod:
                prod.write(p_vals)
            else:
                Product.create(p_vals)
            seq += 10
            if cohort and list_name and cohort not in cohort_seen:
                cohort_seen[cohort] = list_name
                self._ensure_list_rule(
                    f"Cohort - {cohort}",
                    list_name,
                    repr([("x_drip_cohort_group", "=", cohort)]),
                    seq=20 + seq,
                    require_active=True,
                    auto_import=True,
                    sync_removals=True,
                )
        notes.append(f"Configured {len(cohort_seen)} cohort rule(s) & product mappings")

        # 3. Starter Action Group (6 steps)
        non_reg_list = _get_or_create_list(self.env, self.non_registered_list_name)
        ag = ActionGroup.search([("name", "=", self.action_group_name)], limit=1)
        if not ag:
            ag = ActionGroup.create({
                "name": self.action_group_name,
                "code": "onboarding_launch",
                "exclude_registered": True,
                "exclusion_domain": "[('x_drip_app_registered', '!=', 'Yes')]",
                "description": _("Multi-step launch drip sequence excluding registered contacts."),
            })

            def _match_tmpl(subj):
                if not subj:
                    return False
                return (
                    Mailing.search([("is_template", "=", True), ("subject", "=ilike", subj)], limit=1)
                    or Mailing.search([("is_template", "=", True), ("subject", "ilike", subj)], limit=1)
                )

            step_specs = [
                (10, "send_email", self.email_1_subject, self.step_delay_days, False, False, False),
                (20, "send_email", self.email_2_subject, self.step_delay_days, False, False, False),
                (30, "send_email", self.email_3_subject, self.step_delay_days, False, False, False),
                (40, "update_contact", False, 0, EngField.id if EngField else False, "x_drip_check_for_engagement", "True"),
                (50, "send_email", self.email_4_subject, self.step_delay_days, False, False, False),
                (60, "add_to_list", False, 0, False, False, False),
            ]
            for s_seq, atype, subj, ddays, fid, fname, fval in step_specs:
                svals = {"action_group_id": ag.id, "sequence": s_seq, "action_type": atype, "delay_days": ddays}
                if atype == "send_email":
                    tmpl = _match_tmpl(subj)
                    if tmpl:
                        svals["mailing_template_id"] = tmpl.id
                    svals["template_subject_pattern"] = subj or f"Step {s_seq}"
                elif atype == "update_contact":
                    svals["field_id"] = fid
                    svals["field_name"] = fname
                    svals["field_value"] = fval
                elif atype == "add_to_list":
                    svals["target_mailing_list_id"] = non_reg_list.id
                    svals["target_list_name"] = non_reg_list.name
                Step.create(svals)
            notes.append(f"Created Action Group '{ag.name}' with 6 steps")
        else:
            notes.append(f"Action Group '{ag.name}' already exists (kept unchanged)")

        # 4. Optional Google Sheet Connection
        if self.gsheet_spreadsheet_url or self.gsheet_webhook_url:
            Conn = self.env["drip.gsheet.connection"].sudo()
            Rule = self.env["drip.gsheet.sync.rule"].sudo()
            conn = Conn.search([("name", "=", self.gsheet_connection_name)], limit=1)
            cvals = {
                "name": self.gsheet_connection_name,
                "auth_type": self.gsheet_auth_type,
                "spreadsheet_url": self.gsheet_spreadsheet_url or "",
                "webhook_url": self.gsheet_webhook_url or "",
            }
            if conn:
                conn.write(cvals)
            else:
                conn = Conn.create(cvals)
            if not conn.sync_rule_ids:
                Rule.create({
                    "name": f"{self.gsheet_connection_name} - Push Queue",
                    "connection_id": conn.id,
                    "worksheet_name": self.gsheet_worksheet_name or "Sheet1",
                    "direction": "push",
                    "push_source_mode": "queue",
                })
            notes.append(f"Google Sheet connection '{conn.name}' configured")

        self.write({
            "state": "done",
            "result_html": "<div class='alert alert-success'><ul>" + "".join(f"<li>{escape(n)}</li>" for n in notes) + "</ul></div>",
        })
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_migrate_legacy_db(self):
        """Migrate any legacy Studio/previous-module tables & fields on this DB into Pipeline Email marketing."""
        self.ensure_one()
        Contact = self.env["mailing.contact"].sudo()
        Product = self.env["drip.product.mapping"].sudo()
        Queue = self.env["drip.gsheet.queue"].sudo()
        notes = []

        # 1. Migrate mailing_contact x_studio_* -> x_drip_* when columns exist in SQL
        mc_cols = self._existing_columns("mailing_contact")
        field_map = {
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
        present_src = [src for src in field_map if src in mc_cols]
        if present_src:
            select_sql = ", ".join(f'"{c}"' for c in present_src)
            self.env.cr.execute(f'SELECT id, {select_sql} FROM mailing_contact')
            migrated_contacts = 0
            for row in self.env.cr.fetchall():
                cid = row[0]
                vals = {}
                for idx, src in enumerate(present_src, start=1):
                    val = row[idx]
                    if val is not None and val is not False and val != "":
                        vals[field_map[src]] = val
                if vals:
                    Contact.browse(cid).write(vals)
                    migrated_contacts += 1
            notes.append(f"Migrated fields on {migrated_contacts} contact(s)")

        # 2. Migrate legacy x_product_number table
        if self._table_exists("x_product_number"):
            p_cols = self._existing_columns("x_product_number")
            val_col = "x_studio_product_value" if "x_studio_product_value" in p_cols else "x_name"
            seq_col = "x_studio_sequence" if "x_studio_sequence" in p_cols else "10"
            self.env.cr.execute(f'SELECT x_name, "{val_col}", {seq_col} FROM x_product_number')
            cnt = 0
            for name, pval, seq in self.env.cr.fetchall():
                if name and not Product.search([("name", "=", name)], limit=1):
                    Product.create({"name": name, "product_value": pval or name, "sequence": seq or 10})
                    cnt += 1
            notes.append(f"Migrated {cnt} product mapping(s)")

        # 3. Migrate legacy Google Sheet Queue & webhook URL
        if self._table_exists("x_google_sheet_registr"):
            q_cols = self._existing_columns("x_google_sheet_registr")
            needed = [c for c in ("x_studio_email", "x_studio_registration_date", "x_studio_prefix_phone", "x_studio_access_code", "x_studio_sent", "retry_count", "last_error") if c in q_cols]
            if "x_studio_email" in needed:
                self.env.cr.execute(
                    'SELECT x_studio_email, x_studio_registration_date, x_studio_prefix_phone, x_studio_access_code, x_studio_sent, retry_count, last_error FROM x_google_sheet_registr'
                )
                q_cnt = 0
                for em, rdate, ph, ac, sent, rc, err in self.env.cr.fetchall():
                    if em and not Queue.search([("email", "=", em), ("registration_date", "=", rdate or "")], limit=1):
                        Queue.create({
                            "email": em,
                            "registration_date": rdate or "",
                            "phone": ph or "",
                            "access_code": ac or "",
                            "sent": bool(sent),
                            "retry_count": rc or 0,
                            "last_error": err or False,
                        })
                        q_cnt += 1
                notes.append(f"Migrated {q_cnt} Google Sheet queue row(s)")

        # 4. Also apply standard rules/config if none exist yet
        if not self.env["drip.mailing.list.rule"].sudo().search([], limit=1):
            self.action_apply_standard_config()
            notes.append("Applied starter Mailing List Rules and Action Group")

        disabled_views = self._cleanup_orphaned_legacy_views()
        if disabled_views:
            notes.append(f"Deactivated {disabled_views} orphaned legacy view(s)")

        if not notes:
            notes.append("No legacy tables/records required migration.")

        self.write({
            "state": "done",
            "result_html": "<div class='alert alert-success'><ul>" + "".join(f"<li>{escape(n)}</li>" for n in notes) + "</ul></div>",
        })
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    @api.model
    def _cleanup_orphaned_legacy_views(self):
        """Deactivate inherited views referencing undefined legacy fields (e.g. after switching apps)."""
        if "mailing.contact" not in self.env or "x_studio_vhealth_contact" in self.env["mailing.contact"]._fields:
            return 0

        View = self.env["ir.ui.view"].sudo()
        IMD = self.env["ir.model.data"].sudo()
        Cron = self.env["ir.cron"].sudo()

        safe_view_ids = set(
            IMD.search([
                ("model", "=", "ir.ui.view"),
                ("module", "in", ("pipeline_email_marketing", "mass_mailing", "base", "mail", "web")),
            ]).mapped("res_id")
        )
        legacy_view_ids = set(
            IMD.search([
                ("model", "=", "ir.ui.view"),
                ("module", "=", "vhealth_email_marketing"),
            ]).mapped("res_id")
        )

        disabled = 0
        target_models = ("mailing.contact", "mailing.list", "mailing.mailing")
        for model_name in target_models:
            if model_name not in self.env:
                continue
            valid_fields = set(self.env[model_name]._fields.keys())
            views = View.search([
                ("model", "=", model_name),
                ("active", "=", True),
                ("id", "not in", list(safe_view_ids)),
            ])
            for view in views:
                if view.id in legacy_view_ids:
                    view.write({"active": False})
                    disabled += 1
                    continue
                arch = view.with_context(lang=None).arch_db or view.arch_db or ""
                if isinstance(arch, dict):
                    arch = " ".join(str(v) for v in arch.values())
                referenced = set(re.findall(r'<field\b[^>]*\bname=["\']([a-zA-Z0-9_]+)["\']', str(arch)))
                missing_legacy = [
                    fname for fname in referenced
                    if fname not in valid_fields and (fname.startswith("x_studio_") or "vhealth" in fname)
                ]
                if missing_legacy:
                    _logger.warning(
                        "Deactivating orphaned view '%s' (ID %s) on %s referencing undefined field(s): %s",
                        view.name, view.id, model_name, ", ".join(missing_legacy),
                    )
                    view.write({"active": False})
                    disabled += 1

        legacy_cron_ids = IMD.search([
            ("model", "=", "ir.cron"),
            ("module", "=", "vhealth_email_marketing"),
        ]).mapped("res_id")
        if legacy_cron_ids:
            Cron.browse(legacy_cron_ids).exists().write({"active": False})

        if disabled:
            if hasattr(self.env.registry, "clear_cache"):
                self.env.registry.clear_cache()
            elif hasattr(self.env.registry, "clear_all_caches"):
                self.env.registry.clear_all_caches()
            self.env.invalidate_all()

        return disabled

    @api.model
    def _ensure_clean_legacy_views(self):
        """Fast guard run before view load; cleans orphaned legacy views only when detected."""
        self.env.cr.execute(
            """
            SELECT 1
              FROM ir_ui_view v
             WHERE v.active = true
               AND v.model IN ('mailing.contact', 'mailing.list', 'mailing.mailing')
               AND (v.arch_db::text ILIKE %s OR v.arch_db::text ILIKE %s)
               AND NOT EXISTS (
                   SELECT 1 FROM ir_model_data imd
                    WHERE imd.model = 'ir.ui.view'
                      AND imd.res_id = v.id
                      AND imd.module IN ('pipeline_email_marketing', 'mass_mailing', 'base', 'mail', 'web')
               )
             LIMIT 1
            """,
            ("%x_studio_%", "%vhealth%"),
        )
        if self.env.cr.fetchone():
            return self._cleanup_orphaned_legacy_views()
        return 0
