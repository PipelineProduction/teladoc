from odoo import fields, models, tools


class DripMailingTraceReport(models.Model):
    _name = "drip.mailing.trace.report"
    _description = "Email Marketing Trace & Segment Analysis"
    _auto = False
    _order = "event_date desc, id desc"

    mailing_id = fields.Many2one("mailing.mailing", string="Mailing", readonly=True)
    subject = fields.Char(string="Email Subject", readonly=True)
    schedule_id = fields.Many2one("drip.action.group.schedule", string="Scheduled Campaign", readonly=True)
    action_group_id = fields.Many2one("drip.action.group", string="Action Group", readonly=True)
    step_id = fields.Many2one("drip.action.group.step", string="Drip Step", readonly=True)
    step_number = fields.Integer(string="Cycle / Step #", readonly=True)
    mailing_list_id = fields.Many2one("mailing.list", string="Mailing List", readonly=True)
    campaign_id = fields.Many2one("utm.campaign", string="UTM Campaign", readonly=True)
    responsible_id = fields.Many2one("res.users", string="Responsible", readonly=True)
    contact_id = fields.Many2one("mailing.contact", string="Contact", readonly=True)
    email = fields.Char(string="Recipient Email", readonly=True)
    cohort_group = fields.Char(string="Cohort Group", readonly=True)
    language = fields.Char(string="Language", readonly=True)
    is_registered = fields.Boolean(string="App Registered", readonly=True)
    trace_status = fields.Selection(
        [
            ("outgoing", "Outgoing"),
            ("sent", "Delivered / Sent"),
            ("open", "Opened"),
            ("reply", "Replied"),
            ("bounce", "Bounced"),
            ("cancel", "Cancelled"),
            ("error", "Failed"),
        ],
        string="Email Status",
        readonly=True,
    )
    failure_type = fields.Char(string="Failure Type", readonly=True)
    event_date = fields.Datetime(string="Sent / Event Date", readonly=True)
    sent_datetime = fields.Datetime(string="Sent At", readonly=True)
    open_datetime = fields.Datetime(string="Opened At", readonly=True)
    links_click_datetime = fields.Datetime(string="Clicked At", readonly=True)
    reply_datetime = fields.Datetime(string="Replied At", readonly=True)

    # Additive count measures for Pivot & Graph views
    total_count = fields.Integer(string="Total Attempts", readonly=True)
    sent_count = fields.Integer(string="Sent / Delivered", readonly=True)
    opened_count = fields.Integer(string="Opened", readonly=True)
    clicked_count = fields.Integer(string="Clicked", readonly=True)
    replied_count = fields.Integer(string="Replied", readonly=True)
    bounced_count = fields.Integer(string="Bounced", readonly=True)
    canceled_count = fields.Integer(string="Cancelled", readonly=True)
    error_count = fields.Integer(string="Failed", readonly=True)
    engaged_count = fields.Integer(string="Engaged (Open/Click)", readonly=True)
    unsubscribed_count = fields.Integer(string="Unsubscribed", readonly=True)
    registered_count = fields.Integer(string="App Registered Contacts", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(
            f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                SELECT
                    mt.id AS id,
                    mt.mass_mailing_id AS mailing_id,
                    mm.subject AS subject,
                    mm.drip_action_group_schedule_id AS schedule_id,
                    sched.action_group_id AS action_group_id,
                    sl_match.step_id AS step_id,
                    COALESCE(mm.drip_step_number, 0) AS step_number,
                    sched.mailing_list_id AS mailing_list_id,
                    mm.campaign_id AS campaign_id,
                    mm.user_id AS responsible_id,
                    mc.id AS contact_id,
                    mt.email AS email,
                    COALESCE(NULLIF(TRIM(mc.x_studio_cohort_group), ''), 'Unspecified') AS cohort_group,
                    COALESCE(NULLIF(TRIM(mc.x_studio_aetna_language), ''), 'English') AS language,
                    COALESCE(mc.x_studio_app_registered = 'Yes', FALSE) AS is_registered,
                    mt.trace_status AS trace_status,
                    mt.failure_type AS failure_type,
                    COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date) AS event_date,
                    mt.sent_datetime AS sent_datetime,
                    mt.open_datetime AS open_datetime,
                    mt.links_click_datetime AS links_click_datetime,
                    mt.reply_datetime AS reply_datetime,
                    1 AS total_count,
                    CASE WHEN mt.trace_status IN ('sent', 'open', 'reply') THEN 1 ELSE 0 END AS sent_count,
                    CASE WHEN mt.open_datetime IS NOT NULL OR mt.trace_status IN ('open', 'reply') THEN 1 ELSE 0 END AS opened_count,
                    CASE WHEN mt.links_click_datetime IS NOT NULL THEN 1 ELSE 0 END AS clicked_count,
                    CASE WHEN mt.reply_datetime IS NOT NULL OR mt.trace_status = 'reply' THEN 1 ELSE 0 END AS replied_count,
                    CASE WHEN mt.trace_status = 'bounce' THEN 1 ELSE 0 END AS bounced_count,
                    CASE WHEN mt.trace_status = 'cancel' THEN 1 ELSE 0 END AS canceled_count,
                    CASE WHEN mt.trace_status = 'error' THEN 1 ELSE 0 END AS error_count,
                    CASE WHEN mt.open_datetime IS NOT NULL OR mt.links_click_datetime IS NOT NULL OR mt.trace_status IN ('open', 'reply') THEN 1 ELSE 0 END AS engaged_count,
                    CASE WHEN EXISTS (
                        SELECT 1 FROM mailing_subscription ms
                        WHERE ms.contact_id = mc.id
                          AND ms.opt_out = TRUE
                          AND (sched.mailing_list_id IS NULL OR ms.list_id = sched.mailing_list_id)
                    ) THEN 1 ELSE 0 END AS unsubscribed_count,
                    CASE WHEN mc.x_studio_app_registered = 'Yes' THEN 1 ELSE 0 END AS registered_count
                FROM mailing_trace mt
                JOIN mailing_mailing mm ON mm.id = mt.mass_mailing_id
                LEFT JOIN drip_action_group_schedule sched ON sched.id = mm.drip_action_group_schedule_id
                LEFT JOIN LATERAL (
                    SELECT sl.step_id
                    FROM drip_action_group_schedule_line sl
                    WHERE sl.mailing_id = mm.id
                    ORDER BY sl.id ASC
                    LIMIT 1
                ) sl_match ON TRUE
                LEFT JOIN mailing_contact mc ON mc.id = mt.res_id AND mt.model = 'mailing.contact'
                WHERE mt.mass_mailing_id IS NOT NULL
            )
            """
        )


class DripStepFunnelReport(models.Model):
    _name = "drip.step.funnel.report"
    _description = "Action Group Step Funnel Analysis"
    _auto = False
    _order = "schedule_id desc, cycle_number asc, id asc"

    schedule_id = fields.Many2one("drip.action.group.schedule", string="Scheduled Campaign", readonly=True)
    action_group_id = fields.Many2one("drip.action.group", string="Action Group", readonly=True)
    mailing_list_id = fields.Many2one("mailing.list", string="Mailing List", readonly=True)
    step_id = fields.Many2one("drip.action.group.step", string="Step", readonly=True)
    step_name = fields.Char(string="Step Description", readonly=True)
    action_type = fields.Selection(
        [
            ("send_email", "Send Email"),
            ("update_contact", "Update Contact Field"),
            ("add_to_list", "Add to Mailing List"),
            ("remove_from_list", "Remove from Mailing List"),
        ],
        string="Action Type",
        readonly=True,
    )
    cycle_number = fields.Integer(string="Cycle #", readonly=True)
    executed_at = fields.Datetime(string="Executed At", readonly=True)
    mailing_id = fields.Many2one("mailing.mailing", string="Mailing", readonly=True)
    affected_count = fields.Integer(string="Contacts Targeted", readonly=True)
    sent_count = fields.Integer(string="Sent / Delivered", readonly=True)
    opened_count = fields.Integer(string="Opened", readonly=True)
    clicked_count = fields.Integer(string="Clicked", readonly=True)
    bounced_count = fields.Integer(string="Bounced", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(
            f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                SELECT
                    sl.id AS id,
                    sl.schedule_id AS schedule_id,
                    sched.action_group_id AS action_group_id,
                    sched.mailing_list_id AS mailing_list_id,
                    sl.step_id AS step_id,
                    sl.step_name AS step_name,
                    sl.action_type AS action_type,
                    sl.cycle_number AS cycle_number,
                    sl.executed_at AS executed_at,
                    sl.mailing_id AS mailing_id,
                    COALESCE(sl.affected_count, 0) AS affected_count,
                    COALESCE(tr.sent_count, 0) AS sent_count,
                    COALESCE(tr.opened_count, 0) AS opened_count,
                    COALESCE(tr.clicked_count, 0) AS clicked_count,
                    COALESCE(tr.bounced_count, 0) AS bounced_count
                FROM drip_action_group_schedule_line sl
                JOIN drip_action_group_schedule sched ON sched.id = sl.schedule_id
                LEFT JOIN (
                    SELECT
                        mt.mass_mailing_id AS mailing_id,
                        SUM(CASE WHEN mt.trace_status IN ('sent', 'open', 'reply') THEN 1 ELSE 0 END)::integer AS sent_count,
                        SUM(CASE WHEN mt.open_datetime IS NOT NULL OR mt.trace_status IN ('open', 'reply') THEN 1 ELSE 0 END)::integer AS opened_count,
                        SUM(CASE WHEN mt.links_click_datetime IS NOT NULL THEN 1 ELSE 0 END)::integer AS clicked_count,
                        SUM(CASE WHEN mt.trace_status = 'bounce' THEN 1 ELSE 0 END)::integer AS bounced_count
                    FROM mailing_trace mt
                    WHERE mt.mass_mailing_id IS NOT NULL
                    GROUP BY mt.mass_mailing_id
                ) tr ON tr.mailing_id = sl.mailing_id
            )
            """
        )
