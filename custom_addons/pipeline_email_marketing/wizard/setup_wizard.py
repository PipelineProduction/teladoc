import logging
import re
from markupsafe import escape
from odoo import api, fields, models, _
from odoo.exceptions import UserError
from ..models.imports import _get_or_create_list
from ..models.mailing import (
    _body_html_needs_clean_rebuild,
    _contains_qweb_directives,
    _rebuild_clean_body_html_sql,
)

_logger = logging.getLogger(__name__)

DRIP_TO_STUDIO_FIELD_MAP = {
    "x_drip_is_active_member": "x_studio_vhealth_contact",
    "x_drip_member_status": "x_studio_aetna_member_status",
    "x_drip_cohort_group": "x_studio_cohort_group",
    "x_drip_first_name": "x_studio_first_name",
    "x_drip_last_name": "x_studio_last_name",
    "x_drip_language": "x_studio_aetna_language",
    "x_drip_access_code": "x_studio_aetna_access_code",
    "x_drip_member_effective_date": "x_studio_member_effective_date",
    "x_drip_product_ids": "x_studio_products_2",
    "x_drip_app_registered": "x_studio_app_registered",
    "x_drip_unique_registered": "x_studio_app_unique_registered",
    "x_drip_location_qualified": "x_studio_location_us_or_canada",
    "x_drip_check_for_engagement": "x_studio_check_for_engagement",
    "x_drip_status_live": "x_studio_aetna_status_live",
    "x_drip_registration_date": "x_studio_registration_date",
    "x_drip_launch_date": "x_studio_launch_date",
    "x_drip_member_id": "x_studio_member_id",
}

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
            ("name", "=", "x_studio_check_for_engagement"),
        ], limit=1)

        notes = []

        # 1. Core Live & Registered List Rules
        _live_rule, created = self._ensure_list_rule(
            "All Live Contacts", self.live_list_name, "[]", seq=10, require_active=True, auto_import=True, sync_removals=False
        )
        notes.append(f"Live List Rule '{self.live_list_name}': {'created' if created else 'updated'}")

        reg_domain = "[('x_studio_location_us_or_canada', '=', True), '|', ('x_studio_app_unique_registered', '=', 'Yes'), ('x_studio_app_registered', '=', 'Yes')]"
        _reg_rule, created = self._ensure_list_rule(
            "All Registered Members", self.registered_list_name, reg_domain, seq=20, require_active=True, auto_import=True, sync_removals=True
        )
        notes.append(f"Registered List Rule '{self.registered_list_name}': {'created' if created else 'updated'}")

        already_reg_domain = "[('x_studio_are_you_registered_with_vhealth_by_aetna', '=', 'Yes'), ('x_studio_client', '=', 'Aetna')]"
        _already_reg_rule, created = self._ensure_list_rule(
            "Members who are already registered (work/personal)",
            "Members who are already registered (work/personal)",
            already_reg_domain,
            seq=25,
            require_active=False,
            auto_import=True,
            sync_removals=True,
        )
        notes.append(f"Already Registered List Rule: {'created' if created else 'updated'}")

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
                    repr([("x_studio_cohort_group", "=", cohort)]),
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
                "report_category": "launch",
                "exclude_registered": True,
                "exclusion_domain": "[('x_studio_app_registered', '!=', 'Yes'), ('x_studio_not_registered_anymore', '!=', True)]",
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
                (40, "update_contact", False, 0, EngField.id if EngField else False, "x_studio_check_for_engagement", "True"),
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

        if "drip.workflow" in self.env:
            wf_cnt = self.env["drip.workflow"].sudo()._ensure_default_workflows()
            notes.append(f"Visual Workflows: {wf_cnt} preset workflow(s) created (existing workflows preserved)")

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
        """Migrate any legacy previous-module tables & records on this DB into Pipeline Email marketing."""
        self.ensure_one()
        Product = self.env["drip.product.mapping"].sudo()
        Queue = self.env["drip.gsheet.queue"].sudo()
        notes = []

        # 1. Migrate legacy x_product_number table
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

        # 2. Migrate legacy Google Sheet Queue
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

        # 3. Also apply standard rules/config if none exist yet
        if not self.env["drip.mailing.list.rule"].sudo().search([], limit=1):
            self.action_apply_standard_config()
            notes.append("Applied starter Mailing List Rules and Action Group")

        disabled_views = self._cleanup_orphaned_legacy_views()
        if disabled_views:
            notes.append(f"Cleaned {disabled_views} orphaned legacy view(s)")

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

    def _replace_drip_names(self, text):
        if not text or "x_drip_" not in text:
            return text
        out = text
        for old_name, new_name in DRIP_TO_STUDIO_FIELD_MAP.items():
            out = re.sub(rf"\b{re.escape(old_name)}\b", new_name, out)
        return out

    @api.model
    def _cleanup_orphaned_legacy_views(self):
        """Deactivate orphaned vhealth_email_marketing views/crons and align stored domains with x_studio_*."""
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

        # Align any action group / list rule / sync rule created earlier with x_drip_* names back to x_studio_*
        Field = self.env["ir.model.fields"].sudo()
        for ag in self.env["drip.action.group"].sudo().search([("exclusion_domain", "ilike", "x_drip_")]):
            ag.write({"exclusion_domain": self._replace_drip_names(ag.exclusion_domain)})
        for rule in self.env["drip.mailing.list.rule"].sudo().search([("filter_domain", "ilike", "x_drip_")]):
            rule.write({"filter_domain": self._replace_drip_names(rule.filter_domain)})
        for gs_rule in self.env["drip.gsheet.sync.rule"].sudo().search([("push_domain", "ilike", "x_drip_")]):
            gs_rule.write({"push_domain": self._replace_drip_names(gs_rule.push_domain)})
        for step in self.env["drip.action.group.step"].sudo().search([("field_name", "in", list(DRIP_TO_STUDIO_FIELD_MAP))]):
            new_fname = DRIP_TO_STUDIO_FIELD_MAP.get(step.field_name)
            fid = Field.search([("model", "=", "mailing.contact"), ("name", "=", new_fname)], limit=1)
            step.write({"field_name": new_fname, "field_id": fid.id if fid else step.field_id.id})

        # Backfill canonical 'English'/'Spanish' language on existing mailing_contact rows
        # (protects templates using strict `object.x_studio_aetna_language == 'English'` checks).
        contact_cols = self._existing_columns("mailing_contact")
        if "x_studio_aetna_language" in contact_cols:
            if "x_drip_language" in contact_cols:
                self.env.cr.execute(
                    """
                    UPDATE mailing_contact
                       SET x_studio_aetna_language = x_drip_language
                     WHERE (x_studio_aetna_language IS NULL OR x_studio_aetna_language = '')
                       AND x_drip_language IN ('English', 'Spanish')
                    """
                )
            self.env.cr.execute(
                """
                UPDATE mailing_contact
                   SET x_studio_aetna_language = CASE
                       WHEN LOWER(TRIM(COALESCE(x_studio_aetna_language, ''))) IN ('spanish', 'es', 'es_es', 'es-es', 'español', 'espanol') THEN 'Spanish'
                       ELSE 'English'
                   END
                 WHERE x_studio_aetna_language IS NULL
                    OR x_studio_aetna_language NOT IN ('English', 'Spanish')
                """
            )

        # Rebuild clean Gmail & mobile-safe QWeb body_html from body_arch via SQL (bypasses fields.Html sanitization)
        # whenever body_html contains Odoo ToInline bloat (design-element/1320px/o_stacking_wrapper), stripped <t> blocks,
        # or predates mobile layout hardening (vh-outer-td / vh-mobile-table).
        if "mailing.mailing" in self.env:
            arch_mailings = self.env["mailing.mailing"].sudo().search([
                ("body_arch", "!=", False),
                "|", "|", "|", "|",
                ("body_arch", "ilike", "t-if="),
                ("body_arch", "ilike", "o_mail_wrapper"),
                ("body_arch", "ilike", "o_layout"),
                ("body_arch", "ilike", "<section"),
                ("body_arch", "ilike", "t-out="),
            ])
            restored = 0
            for m in arch_mailings:
                if _body_html_needs_clean_rebuild(m.body_arch, m.body_html):
                    if _rebuild_clean_body_html_sql(self.env, m):
                        restored += 1
                elif _contains_qweb_directives(m.body_arch) and not _contains_qweb_directives(m.body_html):
                    self.env.cr.execute(
                        "UPDATE mailing_mailing SET body_html = %s WHERE id = %s",
                        (m.body_arch, m.id),
                    )
                    m.invalidate_recordset(["body_html"])
                    restored += 1
            raw_templates = self.env["mailing.mailing"].sudo().search([
                ("id", "not in", arch_mailings.ids),
                ("body_html", "!=", False),
                "|",
                ("is_template", "=", True),
                ("state", "in", ("draft", "in_queue")),
            ])
            for m in raw_templates:
                low_html = (m.body_html or "").lower()
                if "vh-outer-td" not in low_html and any(
                    tok in low_html for tok in ("<table", "o_layout", "<section", 'class="row', "class='row")
                ):
                    if _rebuild_clean_body_html_sql(self.env, m):
                        restored += 1
            if restored:
                _logger.info("Rebuilt clean mobile & Gmail body_html on %d mailing record(s).", restored)

        if "drip.landing.page" in self.env:
            try:
                self.env["drip.landing.page"].sudo()._ensure_default_landing_pages_and_rules()
            except Exception as exc:
                _logger.warning("Default landing page seeding skipped: %s", exc)

        if "drip.workflow" in self.env:
            try:
                self.env["drip.workflow"].sudo()._ensure_default_workflows()
            except Exception as exc:
                _logger.warning("Default visual workflow seeding skipped: %s", exc)

        if disabled:
            if hasattr(self.env.registry, "clear_cache"):
                self.env.registry.clear_cache()
            elif hasattr(self.env.registry, "clear_all_caches"):
                self.env.registry.clear_all_caches()
            self.env.invalidate_all()

        return disabled

    @api.model
    def _ensure_clean_legacy_views(self):
        """Fast guard run before view load; cleans orphaned vhealth views only when detected."""
        self.env.cr.execute(
            """
            SELECT 1
              FROM ir_ui_view v
              JOIN ir_model_data imd ON imd.model = 'ir.ui.view' AND imd.res_id = v.id
             WHERE v.active = true
               AND v.model IN ('mailing.contact', 'mailing.list', 'mailing.mailing')
               AND imd.module = 'vhealth_email_marketing'
             LIMIT 1
            """
        )
        if self.env.cr.fetchone():
            return self._cleanup_orphaned_legacy_views()
        return 0
