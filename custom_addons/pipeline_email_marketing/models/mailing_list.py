from odoo import api, fields, models, _


class MailingList(models.Model):
    _inherit = "mailing.list"

    drip_action_group_schedule_ids = fields.One2many(
        "drip.action.group.schedule",
        "mailing_list_id",
        string="Action Group Schedules",
    )
    drip_action_group_count = fields.Integer(
        string="Action Groups",
        compute="_compute_drip_action_group_count",
    )

    @api.depends("drip_action_group_schedule_ids")
    def _compute_drip_action_group_count(self):
        for rec in self:
            rec.drip_action_group_count = len(rec.drip_action_group_schedule_ids)

    @api.model
    def get_views(self, views, options=None):
        """Auto-clean orphaned legacy views on mailing.list before parsing."""
        if "vhealth_action_group_count" not in self._fields:
            self.env["drip.setup.wizard"].sudo()._ensure_clean_legacy_views()
        return super().get_views(views, options=options)

    def action_open_schedule_action_group_wizard(self):
        self.ensure_one()
        return {
            "name": _("Schedule Action Group for List"),
            "type": "ir.actions.act_window",
            "res_model": "drip.schedule.action.group.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_mailing_list_id": self.id},
        }

    def action_view_drip_action_group_schedules(self):
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "pipeline_email_marketing.action_drip_action_group_schedule"
        )
        action["domain"] = [("mailing_list_id", "=", self.id)]
        action["context"] = {"default_mailing_list_id": self.id}
        return action
