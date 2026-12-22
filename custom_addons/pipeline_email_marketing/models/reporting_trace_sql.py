from odoo import fields, models, tools
from .action_group import REPORT_CATEGORY_SELECTION
from .ses_webhook import SES_DELIVERY_STATUS_SELECTION


def effective_report_category_sql(mm="mm", ag="ag"):
    """Return SQL expression classifying a mailing into a monthly report category."""
    return f"""
        CASE
            WHEN NULLIF(TRIM({mm}.drip_report_category), '') IS NOT NULL
                THEN {mm}.drip_report_category
            WHEN NULLIF(TRIM({ag}.report_category), '') IS NOT NULL
             AND {ag}.report_category != 'other'
                THEN {ag}.report_category
            WHEN LOWER(COALESCE({mm}.subject, '')) ~ 'family.*invit'
                THEN 'family_invite'
            WHEN LOWER(COALESCE({ag}.code, '')) = 'onboarding_launch'
              OR STRPOS(LOWER(COALESCE({mm}.subject, '')), 'launch') > 0
                THEN 'launch'
            WHEN LOWER(COALESCE({mm}.subject, '')) ~ '(non[- ]reg|unregistered)'
                THEN 'seasonal_non_registered'
            WHEN LOWER(COALESCE({mm}.subject, '')) ~ '(reg_|registered)'
                THEN 'seasonal_registered'
            WHEN NULLIF(TRIM({mm}.drip_audience_tag), '') IS NOT NULL
              OR NULLIF(TRIM({ag}.audience_tag), '') IS NOT NULL
                THEN 'targeted'
            ELSE COALESCE(NULLIF(TRIM({ag}.report_category), ''), 'other')
        END
    """


def effective_audience_tag_sql(mm="mm", ag="ag"):
    return f"COALESCE(NULLIF(TRIM({mm}.drip_audience_tag), ''), NULLIF(TRIM({ag}.audience_tag), ''), '')"


def effective_reg_status_sql(mc="mc"):
    """Classify a contact into 'registered', 'non_registered', or 'unclassified' without silent drops."""
    return f"""
        CASE
            WHEN {mc}.id IS NOT NULL
             AND (
                 {mc}.x_studio_app_registered = 'Yes'
                 OR {mc}.x_studio_app_unique_registered = 'Yes'
             )
                THEN 'registered'
            WHEN {mc}.id IS NOT NULL
             AND (
                 {mc}.x_studio_app_registered = 'No'
                 OR {mc}.x_studio_app_unique_registered = 'No'
             )
                THEN 'non_registered'
            ELSE 'unclassified'
        END
    """


def effective_bounce_type_sql(mt="mt"):
    """Split bounced traces cleanly into 'hard' and 'soft' using SES bounceType first, then SMTP/blacklist."""
    return f"""
        CASE
            WHEN {mt}.trace_status != 'bounce'
             AND COALESCE({mt}.ses_delivery_status, '') NOT IN ('hard_bounce', 'soft_bounce')
                THEN NULL
            WHEN {mt}.ses_delivery_status = 'hard_bounce'
              OR LOWER(COALESCE({mt}.ses_bounce_type, '')) = 'permanent'
                THEN 'hard'
            WHEN {mt}.ses_delivery_status = 'soft_bounce'
              OR LOWER(COALESCE({mt}.ses_bounce_type, '')) IN ('transient', 'undetermined')
                THEN 'soft'
            WHEN LOWER(COALESCE({mt}.failure_reason, '')) ~ '(550|551|552|553|554|5\\.1\\.1|5\\.1\\.2|5\\.0\\.0|user unknown|no such user|unknown user|does not exist|mailbox unavailable|invalid address|recipient rejected|permanent|hard bounce)'
              OR EXISTS (
                  SELECT 1 FROM mail_blacklist mb
                  WHERE mb.active = TRUE
                    AND LOWER(mb.email) = LOWER({mt}.email)
              )
                THEN 'hard'
            ELSE 'soft'
        END
    """


class DripMailingTraceReport(models.Model):
    _name = "drip.mailing.trace.report"
    _description = "Email Marketing Trace & Segment Analysis"
    _auto = False
    _order = "event_date desc, id desc"

    mailing_id = fields.Many2one("mailing.mailing", string="Mailing", readonly=True)
    subject = fields.Char(string="Email Subject", readonly=True)
    report_category = fields.Selection(REPORT_CATEGORY_SELECTION, string="Report Category", readonly=True)
    audience_tag = fields.Char(string="Audience / Region Tag", readonly=True)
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
    sub_client = fields.Char(string="Sub-Client", readonly=True)
    country = fields.Char(string="Country", readonly=True)
    is_registered = fields.Boolean(string="App Registered", readonly=True)
    registration_status = fields.Selection(
        [
            ("registered", "Registered"),
            ("non_registered", "Non-Registered"),
            ("unclassified", "Unclassified"),
        ],
        string="Registration Status",
        readonly=True,
    )
    registration_date = fields.Date(string="Registration Date", readonly=True)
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
    ses_delivery_status = fields.Selection(SES_DELIVERY_STATUS_SELECTION, string="SES Delivery Status", readonly=True)
    ses_bounce_type = fields.Char(string="SES Bounce Type", readonly=True)
    bounce_type = fields.Selection(
        [("hard", "Hard Bounce"), ("soft", "Soft Bounce")],
        string="Bounce Type",
        readonly=True,
    )
    event_date = fields.Datetime(string="Sent / Event Date", readonly=True)
    sent_datetime = fields.Datetime(string="Sent At", readonly=True)
    open_datetime = fields.Datetime(string="Opened At", readonly=True)
    links_click_datetime = fields.Datetime(string="Clicked At", readonly=True)
    reply_datetime = fields.Datetime(string="Replied At", readonly=True)

    # Additive count measures for Pivot & Graph views
    total_count = fields.Integer(string="Total Attempts", readonly=True)
    sent_count = fields.Integer(string="Sent / Delivered", readonly=True)
    opened_count = fields.Integer(string="Unique Opened", readonly=True)
    clicked_count = fields.Integer(string="Unique Click Traces (Human)", readonly=True)
    raw_click_count = fields.Integer(string="Raw Click Events", readonly=True)
    robot_click_count = fields.Integer(string="Robot Click Events", readonly=True)
    human_click_count = fields.Integer(string="Human Click Events", readonly=True)
    replied_count = fields.Integer(string="Replied", readonly=True)
    ses_confirmed_count = fields.Integer(string="SES Confirmed Delivered", readonly=True)
    ses_complaint_count = fields.Integer(string="SES Spam Complaints", readonly=True)
    bounced_count = fields.Integer(string="Bounced", readonly=True)
    hard_bounced_count = fields.Integer(string="Hard Bounced", readonly=True)
    soft_bounced_count = fields.Integer(string="Soft Bounced", readonly=True)
    canceled_count = fields.Integer(string="Cancelled", readonly=True)
    error_count = fields.Integer(string="Failed", readonly=True)
    engaged_count = fields.Integer(string="Engaged (Open/Click)", readonly=True)
    unsubscribed_count = fields.Integer(string="Unsubscribed", readonly=True)
    registered_count = fields.Integer(string="App Registered Contacts", readonly=True)
    clicked_registered_count = fields.Integer(string="Clicked & Registered", readonly=True)
    clicked_non_registered_count = fields.Integer(string="Clicked & Non-Registered", readonly=True)
    clicked_unclassified_count = fields.Integer(string="Clicked & Unclassified", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        cat_sql = effective_report_category_sql("mm", "ag")
        tag_sql = effective_audience_tag_sql("mm", "ag")
        reg_sql = effective_reg_status_sql("mc")
        bounce_sql = effective_bounce_type_sql("mt")
        self.env.cr.execute(
            f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                WITH classified_clicks AS (
                    SELECT
                        ltc.id,
                        ltc.mailing_trace_id,
                        ltc.create_date,
                        (
                            (
                                NULLIF(LOWER(TRIM(COALESCE(mt_c.email, ''))), '') IS NOT NULL
                                AND EXISTS (
                                    SELECT 1
                                    FROM link_tracker_click ltc2
                                    JOIN mailing_trace mt_c2 ON mt_c2.id = ltc2.mailing_trace_id
                                    WHERE ltc2.id != ltc.id
                                      AND LOWER(TRIM(COALESCE(mt_c2.email, ''))) = LOWER(TRIM(COALESCE(mt_c.email, '')))
                                      AND ABS(EXTRACT(EPOCH FROM (ltc.create_date - ltc2.create_date))) <= 3
                                )
                            )
                            OR EXISTS (
                                SELECT 1
                                FROM drip_robot_click_rule rcr
                                WHERE rcr.active = TRUE
                                  AND rcr.rule_purpose = 'robot_contact'
                                  AND (
                                      (rcr.match_type = 'email' AND LOWER(TRIM(COALESCE(mt_c.email, ''))) = rcr.pattern)
                                      OR (rcr.match_type = 'domain' AND SPLIT_PART(LOWER(TRIM(COALESCE(mt_c.email, ''))), '@', 2) = rcr.pattern)
                                  )
                            )
                        ) AS is_robot,
                        (
                            STRPOS(LOWER(COALESCE(lt.url, '')), '/unsubscribe') > 0
                            OR EXISTS (
                                SELECT 1
                                FROM drip_robot_click_rule rcr_u
                                WHERE rcr_u.active = TRUE
                                  AND rcr_u.rule_purpose = 'non_cta_url'
                                  AND rcr_u.match_type = 'url_contains'
                                  AND STRPOS(LOWER(COALESCE(lt.url, '')), rcr_u.pattern) > 0
                            )
                        ) AS is_non_cta
                    FROM link_tracker_click ltc
                    JOIN mailing_trace mt_c ON mt_c.id = ltc.mailing_trace_id
                    LEFT JOIN link_tracker lt ON lt.id = ltc.link_id
                    WHERE ltc.mailing_trace_id IS NOT NULL
                ),
                trace_clicks AS (
                    SELECT
                        mailing_trace_id,
                        COUNT(*)::integer AS raw_clicks,
                        SUM(CASE WHEN is_robot THEN 1 ELSE 0 END)::integer AS robot_clicks,
                        SUM(CASE WHEN NOT is_robot AND NOT is_non_cta THEN 1 ELSE 0 END)::integer AS human_clicks
                    FROM classified_clicks
                    GROUP BY mailing_trace_id
                )
                SELECT
                    mt.id AS id,
                    mt.mass_mailing_id AS mailing_id,
                    mm.subject AS subject,
                    ({cat_sql}) AS report_category,
                    ({tag_sql}) AS audience_tag,
                    mm.drip_action_group_schedule_id AS schedule_id,
                    sched.action_group_id AS action_group_id,
                    sl_match.step_id AS step_id,
                    COALESCE(mm.drip_step_number, 0) AS step_number,
                    COALESCE(sched.mailing_list_id, ml_rel.mailing_list_id) AS mailing_list_id,
                    mm.campaign_id AS campaign_id,
                    mm.user_id AS responsible_id,
                    mc.id AS contact_id,
                    mt.email AS email,
                    COALESCE(NULLIF(TRIM(mc.x_studio_cohort_group), ''), 'Unspecified') AS cohort_group,
                    COALESCE(NULLIF(TRIM(mc.x_studio_aetna_language), ''), 'English') AS language,
                    COALESCE(NULLIF(TRIM(mc.x_studio_sub_client), ''), 'Unclassified') AS sub_client,
                    COALESCE(NULLIF(TRIM(mc.x_drip_country), ''), 'Unspecified') AS country,
                    ({reg_sql} = 'registered') AS is_registered,
                    ({reg_sql}) AS registration_status,
                    mc.x_studio_registration_date AS registration_date,
                    mt.trace_status AS trace_status,
                    mt.failure_type AS failure_type,
                    mt.ses_delivery_status AS ses_delivery_status,
                    mt.ses_bounce_type AS ses_bounce_type,
                    ({bounce_sql}) AS bounce_type,
                    COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date) AS event_date,
                    mt.sent_datetime AS sent_datetime,
                    mt.open_datetime AS open_datetime,
                    mt.links_click_datetime AS links_click_datetime,
                    mt.reply_datetime AS reply_datetime,
                    1 AS total_count,
                    CASE WHEN mt.trace_status IN ('sent', 'open', 'reply') THEN 1 ELSE 0 END AS sent_count,
                    CASE WHEN mt.open_datetime IS NOT NULL OR mt.trace_status IN ('open', 'reply') THEN 1 ELSE 0 END AS opened_count,
                    CASE
                        WHEN tc.mailing_trace_id IS NOT NULL THEN CASE WHEN tc.human_clicks > 0 THEN 1 ELSE 0 END
                        WHEN mt.links_click_datetime IS NOT NULL THEN 1
                        ELSE 0
                    END AS clicked_count,
                    CASE
                        WHEN tc.mailing_trace_id IS NOT NULL THEN tc.raw_clicks
                        WHEN mt.links_click_datetime IS NOT NULL THEN 1
                        ELSE 0
                    END AS raw_click_count,
                    COALESCE(tc.robot_clicks, 0)::integer AS robot_click_count,
                    CASE
                        WHEN tc.mailing_trace_id IS NOT NULL THEN tc.human_clicks
                        WHEN mt.links_click_datetime IS NOT NULL THEN 1
                        ELSE 0
                    END AS human_click_count,
                    CASE WHEN mt.reply_datetime IS NOT NULL OR mt.trace_status = 'reply' THEN 1 ELSE 0 END AS replied_count,
                    CASE WHEN mt.ses_delivery_status = 'delivered' THEN 1 ELSE 0 END AS ses_confirmed_count,
                    CASE WHEN mt.ses_delivery_status = 'complaint' THEN 1 ELSE 0 END AS ses_complaint_count,
                    CASE WHEN mt.trace_status = 'bounce' THEN 1 ELSE 0 END AS bounced_count,
                    CASE WHEN ({bounce_sql}) = 'hard' THEN 1 ELSE 0 END AS hard_bounced_count,
                    CASE WHEN ({bounce_sql}) = 'soft' THEN 1 ELSE 0 END AS soft_bounced_count,
                    CASE WHEN mt.trace_status = 'cancel' THEN 1 ELSE 0 END AS canceled_count,
                    CASE WHEN mt.trace_status = 'error' THEN 1 ELSE 0 END AS error_count,
                    CASE WHEN mt.open_datetime IS NOT NULL OR (CASE WHEN tc.mailing_trace_id IS NOT NULL THEN tc.human_clicks > 0 ELSE mt.links_click_datetime IS NOT NULL END) OR mt.trace_status IN ('open', 'reply') THEN 1 ELSE 0 END AS engaged_count,
                    CASE WHEN mt.failure_type = 'mail_optout' OR EXISTS (
                        SELECT 1 FROM mailing_subscription ms
                        WHERE ms.contact_id = mc.id
                          AND ms.opt_out = TRUE
                          AND (
                              ms.list_id = sched.mailing_list_id
                              OR ms.list_id IN (SELECT r.mailing_list_id FROM mail_mass_mailing_list_rel r WHERE r.mailing_mailing_id = mm.id)
                          )
                    ) THEN 1 ELSE 0 END AS unsubscribed_count,
                    CASE WHEN ({reg_sql} = 'registered') THEN 1 ELSE 0 END AS registered_count,
                    CASE
                        WHEN (CASE WHEN tc.mailing_trace_id IS NOT NULL THEN tc.human_clicks > 0 ELSE mt.links_click_datetime IS NOT NULL END)
                         AND ({reg_sql} = 'registered') THEN 1 ELSE 0
                    END AS clicked_registered_count,
                    CASE
                        WHEN (CASE WHEN tc.mailing_trace_id IS NOT NULL THEN tc.human_clicks > 0 ELSE mt.links_click_datetime IS NOT NULL END)
                         AND ({reg_sql} = 'non_registered') THEN 1 ELSE 0
                    END AS clicked_non_registered_count,
                    CASE
                        WHEN (CASE WHEN tc.mailing_trace_id IS NOT NULL THEN tc.human_clicks > 0 ELSE mt.links_click_datetime IS NOT NULL END)
                         AND ({reg_sql} = 'unclassified') THEN 1 ELSE 0
                    END AS clicked_unclassified_count
                FROM mailing_trace mt
                JOIN mailing_mailing mm ON mm.id = mt.mass_mailing_id
                LEFT JOIN drip_action_group_schedule sched ON sched.id = mm.drip_action_group_schedule_id
                LEFT JOIN drip_action_group ag ON ag.id = sched.action_group_id
                LEFT JOIN LATERAL (
                    SELECT r.mailing_list_id
                    FROM mail_mass_mailing_list_rel r
                    WHERE r.mailing_mailing_id = mm.id
                    ORDER BY r.mailing_list_id ASC
                    LIMIT 1
                ) ml_rel ON TRUE
                LEFT JOIN LATERAL (
                    SELECT sl.step_id
                    FROM drip_action_group_schedule_line sl
                    WHERE sl.mailing_id = mm.id
                    ORDER BY sl.id ASC
                    LIMIT 1
                ) sl_match ON TRUE
                LEFT JOIN mailing_contact mc ON mc.id = mt.res_id AND mt.model = 'mailing.contact'
                LEFT JOIN trace_clicks tc ON tc.mailing_trace_id = mt.id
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
                    COALESCE(sl.affected_count, 0)::integer AS affected_count,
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
