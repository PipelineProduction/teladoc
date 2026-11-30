from odoo import fields, models


class MailingContactCustomClient(models.Model):
    _inherit = "mailing.contact"

    x_client_tier = fields.Selection(
        [("standard", "Standard"), ("vip", "VIP")],
        string="Client Membership Tier",
        default="standard",
    )


class DripActionGroupScheduleCustomClient(models.Model):
    _inherit = "drip.action.group.schedule"

    def _get_recipient_domain(self):
        """Example hook: apply client-specific filtering cleanly without modifying core."""
        domain = super()._get_recipient_domain()
        if self.env.context.get("vip_only"):
            domain.append(("x_client_tier", "=", "vip"))
        return domain
