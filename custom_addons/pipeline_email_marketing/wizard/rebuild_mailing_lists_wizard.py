from markupsafe import escape
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class DripRebuildMailingListsWizard(models.TransientModel):
    _name = "drip.rebuild.mailing.lists.wizard"
    _description = "Rebuild Mailing Lists from Rules Wizard"

    @api.model
    def _default_rule_ids(self):
        return self.env["drip.mailing.list.rule"].sudo().search([("active", "=", True)]).ids

    state = fields.Selection([("draft", "Configure"), ("done", "Completed")], default="draft", required=True)
    rule_ids = fields.Many2many(
        "drip.mailing.list.rule",
        string="Mailing List Rules to Rebuild",
        default=_default_rule_ids,
        domain="[('active', '=', True)]",
    )
    active_member_filter_mode = fields.Selection(
        [
            ("rule_default", "Use Each Rule's Setting"),
            ("force_active", "Force Require Active Program Contact = True"),
            ("ignore_active", "Do Not Filter by Active Program Contact"),
        ],
        string="Active Contact Filter Override",
        default="rule_default",
        required=True,
    )

    preview_html = fields.Html(string="Rule Preview", compute="_compute_preview_html")
    result_html = fields.Html(string="Rebuild Summary", readonly=True)

    def _effective_require_override(self):
        if self.active_member_filter_mode == "force_active":
            return True
        if self.active_member_filter_mode == "ignore_active":
            return False
        return None

    @api.depends("rule_ids", "active_member_filter_mode")
    def _compute_preview_html(self):
        Contact = self.env["mailing.contact"].sudo()
        for rec in self:
            if not rec.rule_ids:
                rec.preview_html = _(
                    "<div class='alert alert-warning'>No Mailing List Rules selected or configured yet. "
                    "Add rules under <b>Configuration &gt; Mailing List Rules</b>.</div>"
                )
                continue
            override = rec._effective_require_override()
            rows = []
            for rule in rec.rule_ids.sorted(key=lambda r: (r.sequence, r.id)):
                target_list = rule.mailing_list_id
                list_label = escape(target_list.name) if target_list else escape(f"{rule.default_list_name or rule.name} (auto-create)")
                current_cnt = len(target_list.contact_ids) if target_list else 0
                domain = rule._get_effective_domain(require_active_override=override)
                match_cnt = Contact.search_count(domain)
                rows.append(
                    f"<tr>"
                    f"<td><b>{escape(rule.name)}</b></td>"
                    f"<td>{list_label}</td>"
                    f"<td><code>{escape(str(domain))}</code></td>"
                    f"<td class='text-end'>{current_cnt}</td>"
                    f"<td class='text-end'><b>{match_cnt}</b></td>"
                    f"</tr>"
                )
            rec.preview_html = (
                "<div class='table-responsive'>"
                "<table class='table table-sm table-bordered mb-0'>"
                "<thead><tr>"
                "<th>Rule</th><th>Target List</th><th>Domain</th><th class='text-end'>Current</th><th class='text-end'>Matching</th>"
                "</tr></thead>"
                f"<tbody>{''.join(rows)}</tbody>"
                "</table></div>"
            )

    def action_rebuild_lists(self):
        self.ensure_one()
        if not self.rule_ids:
            raise UserError(_("Please select at least one Mailing List Rule to rebuild."))
        Contact = self.env["mailing.contact"].sudo()
        Subscription = self.env["mailing.subscription"].sudo()
        override = self._effective_require_override()

        result_rows = []
        for rule in self.rule_ids.sorted(key=lambda r: (r.sequence, r.id)):
            target_list = rule._resolve_or_create_list()
            domain = rule._get_effective_domain(require_active_override=override)
            matching_contacts = Contact.search(domain)
            matching_ids = set(matching_contacts.ids)

            existing_subs = Subscription.search([("list_id", "=", target_list.id)])
            existing_contact_ids = set(existing_subs.mapped("contact_id").ids)

            to_add = sorted(matching_ids - existing_contact_ids)
            to_remove = sorted(existing_contact_ids - matching_ids) if rule.remove_non_matching_on_rebuild else []

            if to_add:
                Subscription.create([{"list_id": target_list.id, "contact_id": cid} for cid in to_add])
            if to_remove:
                Subscription.search([("list_id", "=", target_list.id), ("contact_id", "in", to_remove)]).unlink()

            result_rows.append(
                f"<tr>"
                f"<td><b>{escape(target_list.name)}</b></td>"
                f"<td class='text-end text-success'>+{len(to_add)}</td>"
                f"<td class='text-end text-danger'>-{len(to_remove)}</td>"
                f"<td class='text-end'><b>{len(matching_ids)}</b></td>"
                f"</tr>"
            )

        self.write({
            "state": "done",
            "result_html": (
                "<div class='alert alert-success py-2 px-3 mb-2'>Mailing lists rebuilt cleanly from rules.</div>"
                "<table class='table table-sm table-bordered mb-0'>"
                "<thead><tr><th>Mailing List</th><th class='text-end'>Added</th><th class='text-end'>Removed</th><th class='text-end'>Final Total</th></tr></thead>"
                f"<tbody>{''.join(result_rows)}</tbody>"
                "</table>"
            ),
        })
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }
