import base64
import calendar
import csv
import io
from datetime import date, datetime, time, timedelta
from odoo import api, fields, models, _
from odoo.exceptions import UserError
from .reporting_trace_sql import (
    effective_audience_tag_sql,
    effective_bounce_type_sql,
    effective_reg_status_sql,
    effective_report_category_sql,
)
from .ses_webhook import SES_DELIVERY_STATUS_SELECTION


def _pct(num, den):
    if not den:
        return 0.0
    return round((float(num) / float(den)) * 100.0, 2)


def _delta_pct(curr, prev):
    if not prev:
        return None if not curr else 100.0
    return round(((float(curr) - float(prev)) / float(prev)) * 100.0, 1)


def _bool_opt(val, default=True):
    if val is None or val == "":
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    return str(val).strip().lower() not in ("0", "false", "no", "off")


def _int_opt(val, default, minimum=0):
    try:
        parsed = int(val)
        return max(minimum, parsed)
    except (TypeError, ValueError):
        return default


class DripReportingDashboard(models.AbstractModel):
    _name = "drip.reporting.dashboard"
    _description = "Pipeline Email Marketing Reporting Service"

    def _existing_columns(self, table_name):
        self.env.cr.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s",
            (table_name,),
        )
        return {row[0] for row in self.env.cr.fetchall()}

    def _resolve_date_windows(self, filters):
        preset = (filters.get("date_preset") or "last_30_days").strip()
        today = fields.Date.context_today(self)
        now = fields.Datetime.now()

        date_from = False
        date_to = False
        if preset == "month":
            raw_month = (filters.get("report_month") or "").strip()
            try:
                year_s, mon_s = raw_month.split("-")
                year_i, mon_i = int(year_s), int(mon_s)
            except (ValueError, AttributeError):
                year_i, mon_i = today.year, today.month
            last_day = calendar.monthrange(year_i, mon_i)[1]
            date_from = datetime.combine(date(year_i, mon_i, 1), time.min)
            date_to = datetime.combine(date(year_i, mon_i, last_day), time.max)
            prev_mon = 12 if mon_i == 1 else mon_i - 1
            prev_year = year_i - 1 if mon_i == 1 else year_i
            prev_last = calendar.monthrange(prev_year, prev_mon)[1]
            prev_from = datetime.combine(date(prev_year, prev_mon, 1), time.min)
            prev_to = datetime.combine(date(prev_year, prev_mon, prev_last), time.max)
            return date_from, date_to, prev_from, prev_to
        if preset == "last_7_days":
            date_from = datetime.combine(today - timedelta(days=6), time.min)
            date_to = datetime.combine(today, time.max)
        elif preset == "last_30_days":
            date_from = datetime.combine(today - timedelta(days=29), time.min)
            date_to = datetime.combine(today, time.max)
        elif preset == "last_12_months":
            date_from = datetime.combine(today - timedelta(days=364), time.min)
            date_to = datetime.combine(today, time.max)
        elif preset == "custom":
            raw_from = (filters.get("date_from") or "").strip()
            raw_to = (filters.get("date_to") or "").strip()
            if raw_from:
                date_from = datetime.combine(fields.Date.from_string(raw_from), time.min)
            if raw_to:
                date_to = datetime.combine(fields.Date.from_string(raw_to), time.max)
        elif preset == "all_time":
            return None, None, None, None

        if date_from and not date_to:
            date_to = now
        if date_to and not date_from:
            date_from = datetime.combine(date_to.date() - timedelta(days=29), time.min)

        if date_from and date_to and date_from <= date_to:
            span = (date_to - date_from) + timedelta(seconds=1)
            prev_to = date_from - timedelta(seconds=1)
            prev_from = prev_to - span + timedelta(seconds=1)
            return date_from, date_to, prev_from, prev_to
        return None, None, None, None

    def _resolve_report_month_key(self, filters):
        filters = filters or {}
        if filters.get("report_month"):
            return str(filters["report_month"]).strip()
        return None

    def _report_options_from_filters(self, filters):
        return {
            "exclude_robot_clicks": _bool_opt(filters.get("exclude_robot_clicks"), default=True),
            "exclude_non_cta": _bool_opt(filters.get("exclude_non_cta"), default=True),
            "robot_window_seconds": _int_opt(filters.get("robot_window_seconds"), default=3, minimum=1),
            "attribution_days": _int_opt(filters.get("attribution_days"), default=7, minimum=0),
        }

    def _click_ctes_sql(self, opts):
        """Return WITH-clause CTEs + params classifying raw, robot, non-CTA, and human clicks."""
        win_sec = opts["robot_window_seconds"]
        exclude_non_cta = opts["exclude_non_cta"]
        human_cond = "NOT is_robot AND NOT is_non_cta" if exclude_non_cta else "NOT is_robot"
        sql = f"""
            WITH classified_clicks AS (
                SELECT
                    ltc.id AS click_id,
                    ltc.mailing_trace_id,
                    ltc.link_id,
                    ltc.create_date AS click_date,
                    ltc.ip AS click_ip,
                    lt.url AS url_clicked,
                    lt.title AS url_title,
                    (
                        (
                            NULLIF(LOWER(TRIM(COALESCE(mt_c.email, ''))), '') IS NOT NULL
                            AND EXISTS (
                                SELECT 1
                                FROM link_tracker_click ltc2
                                JOIN mailing_trace mt_c2 ON mt_c2.id = ltc2.mailing_trace_id
                                WHERE ltc2.id != ltc.id
                                  AND LOWER(TRIM(COALESCE(mt_c2.email, ''))) = LOWER(TRIM(COALESCE(mt_c.email, '')))
                                  AND ABS(EXTRACT(EPOCH FROM (ltc.create_date - ltc2.create_date))) <= %s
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
                    SUM(CASE WHEN NOT is_robot AND is_non_cta THEN 1 ELSE 0 END)::integer AS non_cta_clicks,
                    SUM(CASE WHEN {human_cond} THEN 1 ELSE 0 END)::integer AS human_clicks,
                    MIN(CASE WHEN {human_cond} THEN click_date END) AS first_human_click_at,
                    MIN(CASE WHEN is_robot THEN click_date END) AS first_robot_click_at
                FROM classified_clicks
                GROUP BY mailing_trace_id
            )
        """
        return sql, [win_sec]

    def _effective_click_exprs(self, opts):
        """Return SQL expressions for click counts, clicker flags, and verified opens."""
        if opts["exclude_robot_clicks"]:
            clicks_expr = "CASE WHEN tc.mailing_trace_id IS NOT NULL THEN tc.human_clicks WHEN mt.links_click_datetime IS NOT NULL THEN 1 ELSE 0 END"
            clicker_expr = f"(({clicks_expr}) > 0)"
            click_dt_expr = "CASE WHEN tc.mailing_trace_id IS NOT NULL THEN tc.first_human_click_at ELSE mt.links_click_datetime END"
            bot_open_expr = (
                "(mt.open_datetime IS NOT NULL AND mt.reply_datetime IS NULL "
                "AND COALESCE(tc.robot_clicks, 0) > 0 AND COALESCE(tc.human_clicks, 0) = 0 "
                f"AND ABS(EXTRACT(EPOCH FROM (mt.open_datetime - tc.first_robot_click_at))) <= {int(opts['robot_window_seconds'])})"
            )
            opened_expr = f"((mt.open_datetime IS NOT NULL OR mt.trace_status IN ('open', 'reply')) AND NOT {bot_open_expr})"
        else:
            non_cta_guard = "NOT is_non_cta" if opts["exclude_non_cta"] else "TRUE"
            # When robot clicks are NOT excluded, include all tracked clicks (respecting non-CTA setting)
            clicks_expr = (
                "CASE WHEN tc.mailing_trace_id IS NOT NULL "
                f"THEN (tc.human_clicks + tc.robot_clicks{'' if non_cta_guard == 'TRUE' else ''}) "
                "WHEN mt.links_click_datetime IS NOT NULL THEN 1 ELSE 0 END"
            )
            if not opts["exclude_non_cta"]:
                clicks_expr = "CASE WHEN tc.mailing_trace_id IS NOT NULL THEN tc.raw_clicks WHEN mt.links_click_datetime IS NOT NULL THEN 1 ELSE 0 END"
            clicker_expr = f"(({clicks_expr}) > 0)"
            click_dt_expr = "COALESCE(tc.first_human_click_at, tc.first_robot_click_at, mt.links_click_datetime)"
            bot_open_expr = "FALSE"
            opened_expr = "(mt.open_datetime IS NOT NULL OR mt.trace_status IN ('open', 'reply'))"
        return clicks_expr, clicker_expr, click_dt_expr, opened_expr, bot_open_expr

    def _build_trace_where(self, filters, date_from=None, date_to=None):
        clauses = ["mt.mass_mailing_id IS NOT NULL"]
        params = []
        cat_sql = effective_report_category_sql("mm", "ag")
        tag_sql = effective_audience_tag_sql("mm", "ag")

        if date_from:
            clauses.append("COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date) >= %s")
            params.append(fields.Datetime.to_string(date_from))
        if date_to:
            clauses.append("COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date) <= %s")
            params.append(fields.Datetime.to_string(date_to))

        scope = (filters.get("report_scope") or "").strip()
        if scope == "launch_report":
            clauses.append(f"({cat_sql}) IN ('launch', 'family_invite')")
        elif scope == "campaigns_report":
            clauses.append(f"({cat_sql}) IN ('seasonal_registered', 'seasonal_non_registered', 'targeted', 'other')")
        elif scope and scope != "all":
            clauses.append(f"({cat_sql}) = %s")
            params.append(scope)

        if filters.get("action_group_id"):
            clauses.append("sched.action_group_id = %s")
            params.append(int(filters["action_group_id"]))
        if filters.get("schedule_id"):
            clauses.append("mm.drip_action_group_schedule_id = %s")
            params.append(int(filters["schedule_id"]))
        if filters.get("campaign_id"):
            clauses.append("mm.campaign_id = %s")
            params.append(int(filters["campaign_id"]))
        if filters.get("mailing_list_id"):
            ml_id = int(filters["mailing_list_id"])
            clauses.append(
                "(sched.mailing_list_id = %s OR EXISTS (SELECT 1 FROM mail_mass_mailing_list_rel r WHERE r.mailing_mailing_id = mm.id AND r.mailing_list_id = %s))"
            )
            params.extend([ml_id, ml_id])
        if filters.get("responsible_id"):
            clauses.append("mm.user_id = %s")
            params.append(int(filters["responsible_id"]))
        if filters.get("cohort_group"):
            if filters["cohort_group"] == "Unspecified":
                clauses.append("COALESCE(NULLIF(TRIM(mc.x_studio_cohort_group), ''), 'Unspecified') = 'Unspecified'")
            else:
                clauses.append("mc.x_studio_cohort_group = %s")
                params.append(filters["cohort_group"])
        if filters.get("language"):
            clauses.append("COALESCE(NULLIF(TRIM(mc.x_studio_aetna_language), ''), 'English') = %s")
            params.append(filters["language"])
        if filters.get("country"):
            if filters["country"] == "Unspecified":
                clauses.append("COALESCE(NULLIF(TRIM(mc.x_drip_country), ''), 'Unspecified') = 'Unspecified'")
            else:
                clauses.append("LOWER(TRIM(COALESCE(mc.x_drip_country, ''))) = LOWER(TRIM(%s))")
                params.append(filters["country"])
        if filters.get("sub_client"):
            if filters["sub_client"] == "Unclassified":
                clauses.append("COALESCE(NULLIF(TRIM(mc.x_studio_sub_client), ''), 'Unclassified') = 'Unclassified'")
            else:
                clauses.append("TRIM(COALESCE(mc.x_studio_sub_client, '')) = TRIM(%s)")
                params.append(filters["sub_client"])
        if filters.get("audience_tag"):
            clauses.append(f"LOWER({tag_sql}) = LOWER(TRIM(%s))")
            params.append(filters["audience_tag"])
        if filters.get("mailing_ids"):
            m_ids = [int(mid) for mid in filters["mailing_ids"] if mid]
            if m_ids:
                clauses.append("mm.id = ANY(%s)")
                params.append(m_ids)
        if filters.get("trace_status"):
            clauses.append("mt.trace_status = %s")
            params.append(filters["trace_status"])
        if filters.get("ses_delivery_status"):
            ses_val = str(filters["ses_delivery_status"]).strip()
            if ses_val == "none":
                clauses.append("COALESCE(mt.ses_delivery_status, '') = ''")
            else:
                clauses.append("mt.ses_delivery_status = %s")
                params.append(ses_val)

        return " AND ".join(clauses), params

    _BASE_JOIN = """
        FROM mailing_trace mt
        JOIN mailing_mailing mm ON mm.id = mt.mass_mailing_id
        LEFT JOIN drip_action_group_schedule sched ON sched.id = mm.drip_action_group_schedule_id
        LEFT JOIN drip_action_group ag ON ag.id = sched.action_group_id
        LEFT JOIN mailing_contact mc ON mc.id = mt.res_id AND mt.model = 'mailing.contact'
        LEFT JOIN trace_clicks tc ON tc.mailing_trace_id = mt.id
    """

    def _unsub_trace_cond_sql(self):
        return """(
            mt.failure_type = 'mail_optout'
            OR EXISTS (
                SELECT 1
                FROM mailing_subscription ms
                WHERE ms.contact_id = mc.id
                  AND ms.opt_out = TRUE
                  AND (
                      ms.list_id = sched.mailing_list_id
                      OR ms.list_id IN (
                          SELECT r.mailing_list_id
                          FROM mail_mass_mailing_list_rel r
                          WHERE r.mailing_mailing_id = mm.id
                      )
                  )
                  AND (
                      ms.opt_out_datetime IS NULL
                      OR ms.opt_out_datetime >= COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date) - INTERVAL '1 hour'
                  )
            )
            OR (
                sched.mailing_list_id IS NULL
                AND NOT EXISTS (SELECT 1 FROM mail_mass_mailing_list_rel r WHERE r.mailing_mailing_id = mm.id)
                AND EXISTS (
                    SELECT 1 FROM mail_blacklist mb
                    WHERE mb.active = TRUE
                      AND LOWER(mb.email) = LOWER(mt.email)
                      AND mb.create_date >= COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date) - INTERVAL '1 hour'
                )
            )
        )"""

    def _query_trace_totals(self, filters, date_from, date_to):
        opts = self._report_options_from_filters(filters)
        cte_sql, cte_params = self._click_ctes_sql(opts)
        clicks_expr, clicker_expr, click_dt_expr, opened_expr, bot_open_expr = self._effective_click_exprs(opts)
        reg_sql = effective_reg_status_sql("mc")
        bounce_sql = effective_bounce_type_sql("mt")
        unsub_sql = self._unsub_trace_cond_sql()
        where_sql, params = self._build_trace_where(filters, date_from, date_to)
        attr_days = opts["attribution_days"]
        sent_ref_sql = "COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date)"
        in_win_sql = (
            f"({clicker_expr} AND ({reg_sql} = 'registered') "
            f"AND {click_dt_expr} IS NOT NULL "
            f"AND EXTRACT(EPOCH FROM ({click_dt_expr} - {sent_ref_sql})) / 86400.0 BETWEEN 0 AND {attr_days} "
            f"AND (mc.x_studio_registration_date IS NULL OR mc.x_studio_registration_date >= DATE({sent_ref_sql})))"
        )

        sql = f"""
            {cte_sql}
            SELECT
                COUNT(*)::integer AS total,
                COALESCE(SUM(CASE WHEN mt.trace_status NOT IN ('outgoing', 'cancel') THEN 1 ELSE 0 END), 0)::integer AS sent_attempts,
                COALESCE(SUM(CASE WHEN mt.trace_status IN ('sent', 'open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS delivered,
                COALESCE(SUM(CASE WHEN {opened_expr} THEN 1 ELSE 0 END), 0)::integer AS opened,
                COALESCE(SUM(CASE WHEN mt.open_datetime IS NOT NULL OR mt.trace_status IN ('open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS raw_opened,
                COALESCE(SUM(CASE WHEN {bot_open_expr} THEN 1 ELSE 0 END), 0)::integer AS bot_only_opens,
                COALESCE(SUM({clicks_expr}), 0)::integer AS total_clicks,
                COALESCE(SUM(CASE WHEN {clicker_expr} THEN 1 ELSE 0 END), 0)::integer AS clicked,
                COUNT(DISTINCT CASE WHEN {clicker_expr} THEN COALESCE(mc.id::text, LOWER(TRIM(mt.email))) END)::integer AS unique_click_contacts,
                COALESCE(SUM(COALESCE(tc.robot_clicks, 0)), 0)::integer AS robot_clicks,
                COALESCE(SUM(COALESCE(tc.non_cta_clicks, 0)), 0)::integer AS non_cta_clicks,
                COALESCE(SUM(CASE WHEN mt.reply_datetime IS NOT NULL OR mt.trace_status = 'reply' THEN 1 ELSE 0 END), 0)::integer AS replied,
                COALESCE(SUM(CASE WHEN mt.ses_delivery_status = 'delivered' THEN 1 ELSE 0 END), 0)::integer AS ses_confirmed_delivered,
                COALESCE(SUM(CASE WHEN mt.ses_delivery_status = 'complaint' THEN 1 ELSE 0 END), 0)::integer AS ses_complaints,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'bounce' THEN 1 ELSE 0 END), 0)::integer AS bounced,
                COALESCE(SUM(CASE WHEN ({bounce_sql}) = 'hard' THEN 1 ELSE 0 END), 0)::integer AS hard_bounced,
                COALESCE(SUM(CASE WHEN ({bounce_sql}) = 'soft' THEN 1 ELSE 0 END), 0)::integer AS soft_bounced,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'cancel' THEN 1 ELSE 0 END), 0)::integer AS canceled,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'error' THEN 1 ELSE 0 END), 0)::integer AS failed,
                COALESCE(SUM(CASE WHEN {opened_expr} OR {clicker_expr} THEN 1 ELSE 0 END), 0)::integer AS engaged,
                COALESCE(SUM(CASE WHEN {unsub_sql} THEN 1 ELSE 0 END), 0)::integer AS unsubscribed,
                COUNT(DISTINCT CASE WHEN mt.trace_status NOT IN ('cancel') THEN COALESCE(mc.id::text, LOWER(TRIM(mt.email))) END)::integer AS unique_contacts,
                COUNT(DISTINCT CASE WHEN ({reg_sql} = 'registered') THEN COALESCE(mc.id::text, LOWER(TRIM(mt.email))) END)::integer AS registered_contacts,
                COALESCE(SUM(CASE WHEN {clicker_expr} AND ({reg_sql} = 'registered') THEN 1 ELSE 0 END), 0)::integer AS clicked_registered,
                COALESCE(SUM(CASE WHEN {clicker_expr} AND ({reg_sql} = 'non_registered') THEN 1 ELSE 0 END), 0)::integer AS clicked_non_registered,
                COALESCE(SUM(CASE WHEN {clicker_expr} AND ({reg_sql} = 'unclassified') THEN 1 ELSE 0 END), 0)::integer AS clicked_unclassified,
                COALESCE(SUM(CASE WHEN {in_win_sql} THEN 1 ELSE 0 END), 0)::integer AS clicked_reg_in_window,
                COALESCE(SUM(CASE WHEN {clicker_expr} AND ({reg_sql} = 'registered') AND NOT {in_win_sql} THEN 1 ELSE 0 END), 0)::integer AS clicked_reg_outside_window,
                COUNT(DISTINCT CASE WHEN {clicker_expr} AND ({reg_sql} = 'registered') THEN COALESCE(mc.id::text, LOWER(TRIM(mt.email))) END)::integer AS unique_clicked_registered,
                COUNT(DISTINCT CASE WHEN {clicker_expr} AND ({reg_sql} = 'non_registered') THEN COALESCE(mc.id::text, LOWER(TRIM(mt.email))) END)::integer AS unique_clicked_non_registered,
                COUNT(DISTINCT CASE WHEN {clicker_expr} AND ({reg_sql} = 'unclassified') THEN COALESCE(mc.id::text, LOWER(TRIM(mt.email))) END)::integer AS unique_clicked_unclassified
            {self._BASE_JOIN}
            WHERE {where_sql}
        """
        self.env.cr.execute(sql, cte_params + params)
        row = self.env.cr.dictfetchone() or {}

        _, new_subscribers = self._query_subscription_counts(filters, date_from, date_to)

        total = row.get("total", 0)
        sent_attempts = row.get("sent_attempts", 0)
        delivered = row.get("delivered", 0)
        opened = row.get("opened", 0)
        clicked = row.get("clicked", 0)
        total_clicks = row.get("total_clicks", 0)
        bounced = row.get("bounced", 0)
        unsubscribed = row.get("unsubscribed", 0)
        engaged = row.get("engaged", 0)
        unique_contacts = row.get("unique_contacts", 0)
        registered = row.get("registered_contacts", 0)
        den = delivered or sent_attempts or total

        return {
            "total": total,
            "sent": sent_attempts,
            "delivered": delivered,
            "opened": opened,
            "raw_opened": row.get("raw_opened", 0),
            "bot_only_opens": row.get("bot_only_opens", 0),
            "clicked": clicked,
            "unique_click_traces": clicked,
            "unique_click_contacts": row.get("unique_click_contacts", 0),
            "total_clicks": total_clicks,
            "robot_clicks": row.get("robot_clicks", 0),
            "non_cta_clicks": row.get("non_cta_clicks", 0),
            "replied": row.get("replied", 0),
            "ses_confirmed_delivered": row.get("ses_confirmed_delivered", 0),
            "ses_complaints": row.get("ses_complaints", 0),
            "bounced": bounced,
            "hard_bounced": row.get("hard_bounced", 0),
            "soft_bounced": row.get("soft_bounced", 0),
            "canceled": row.get("canceled", 0),
            "failed": row.get("failed", 0),
            "engaged": engaged,
            "unsubscribed": unsubscribed,
            "new_subscribers": new_subscribers,
            "unique_contacts": unique_contacts,
            "registered_contacts": registered,
            "clicked_registered": row.get("clicked_registered", 0),
            "clicked_non_registered": row.get("clicked_non_registered", 0),
            "clicked_unclassified": row.get("clicked_unclassified", 0),
            "clicked_reg_in_window": row.get("clicked_reg_in_window", 0),
            "clicked_reg_outside_window": row.get("clicked_reg_outside_window", 0),
            "unique_clicked_registered": row.get("unique_clicked_registered", 0),
            "unique_clicked_non_registered": row.get("unique_clicked_non_registered", 0),
            "unique_clicked_unclassified": row.get("unique_clicked_unclassified", 0),
            "delivery_rate": _pct(delivered, total),
            "open_rate": _pct(opened, den),
            "ctr": _pct(clicked, den),
            "total_click_rate": _pct(total_clicks, den),
            "ctor": _pct(clicked, opened),
            "total_ctor": _pct(total_clicks, opened),
            "clicked_reg_pct": _pct(row.get("clicked_registered", 0), clicked),
            "clicked_non_reg_pct": _pct(row.get("clicked_non_registered", 0), clicked),
            "clicked_unclassified_pct": _pct(row.get("clicked_unclassified", 0), clicked),
            "engagement_rate": _pct(engaged, den),
            "bounce_rate": _pct(bounced, sent_attempts or total),
            "unsubscribe_rate": _pct(unsubscribed, den),
            "conversion_rate": _pct(registered, unique_contacts),
        }

    def _query_subscription_counts(self, filters, date_from, date_to):
        sub_cols = self._existing_columns("mailing_subscription")
        if not sub_cols:
            return 0, 0

        list_id = int(filters["mailing_list_id"]) if filters.get("mailing_list_id") else None
        if not list_id and filters.get("schedule_id"):
            sched = self.env["drip.action.group.schedule"].sudo().browse(int(filters["schedule_id"])).exists()
            list_id = sched.mailing_list_id.id if sched and sched.mailing_list_id else None

        opt_date_col = "COALESCE(ms.opt_out_datetime, ms.write_date, ms.create_date)" if "opt_out_datetime" in sub_cols else "COALESCE(ms.write_date, ms.create_date)"
        opt_clauses = ["ms.opt_out = TRUE"]
        opt_params = []
        sub_clauses = ["1=1"]
        sub_params = []

        if list_id:
            opt_clauses.append("ms.list_id = %s")
            opt_params.append(list_id)
            sub_clauses.append("ms.list_id = %s")
            sub_params.append(list_id)
        if filters.get("action_group_id"):
            opt_clauses.append(
                "ms.list_id IN (SELECT DISTINCT mailing_list_id FROM drip_action_group_schedule WHERE action_group_id = %s AND mailing_list_id IS NOT NULL)"
            )
            opt_params.append(int(filters["action_group_id"]))
            sub_clauses.append(
                "ms.list_id IN (SELECT DISTINCT mailing_list_id FROM drip_action_group_schedule WHERE action_group_id = %s AND mailing_list_id IS NOT NULL)"
            )
            sub_params.append(int(filters["action_group_id"]))
        if date_from:
            opt_clauses.append(f"{opt_date_col} >= %s")
            opt_params.append(fields.Datetime.to_string(date_from))
            sub_clauses.append("ms.create_date >= %s")
            sub_params.append(fields.Datetime.to_string(date_from))
        if date_to:
            opt_clauses.append(f"{opt_date_col} <= %s")
            opt_params.append(fields.Datetime.to_string(date_to))
            sub_clauses.append("ms.create_date <= %s")
            sub_params.append(fields.Datetime.to_string(date_to))

        self.env.cr.execute(f"SELECT COUNT(*)::integer FROM mailing_subscription ms WHERE {' AND '.join(opt_clauses)}", opt_params)
        unsubscribed = (self.env.cr.fetchone() or [0])[0]
        self.env.cr.execute(f"SELECT COUNT(*)::integer FROM mailing_subscription ms WHERE {' AND '.join(sub_clauses)}", sub_params)
        new_subscribers = (self.env.cr.fetchone() or [0])[0]
        return unsubscribed, new_subscribers

    @api.model
    def get_filter_options(self):
        ActionGroup = self.env["drip.action.group"].sudo()
        Schedule = self.env["drip.action.group.schedule"].sudo()
        MailingList = self.env["mailing.list"].sudo()
        Campaign = self.env["utm.campaign"].sudo()
        Mailing = self.env["mailing.mailing"].sudo()
        Users = self.env["res.users"].sudo()

        self.env.cr.execute(
            """
            SELECT DISTINCT COALESCE(NULLIF(TRIM(x_studio_cohort_group), ''), 'Unspecified')
            FROM mailing_contact
            ORDER BY 1
            """
        )
        cohorts = [r[0] for r in self.env.cr.fetchall() if r[0]]
        for default_c in ("TH", "TH + MH", "MH", "PC"):
            if default_c not in cohorts:
                cohorts.append(default_c)

        self.env.cr.execute(
            """
            SELECT DISTINCT NULLIF(TRIM(x_drip_country), '')
            FROM mailing_contact
            WHERE NULLIF(TRIM(x_drip_country), '') IS NOT NULL
            ORDER BY 1
            """
        )
        countries = [r[0] for r in self.env.cr.fetchall() if r[0]]

        self.env.cr.execute(
            """
            SELECT DISTINCT NULLIF(TRIM(x_studio_sub_client), '')
            FROM mailing_contact
            WHERE NULLIF(TRIM(x_studio_sub_client), '') IS NOT NULL
            ORDER BY 1
            """
        )
        sub_clients = [r[0] for r in self.env.cr.fetchall() if r[0]]

        self.env.cr.execute(
            """
            SELECT DISTINCT TO_CHAR(DATE_TRUNC('month', COALESCE(sent_date, create_date)), 'YYYY-MM') AS ym
            FROM mailing_mailing
            WHERE COALESCE(is_template, FALSE) = FALSE
            ORDER BY 1 DESC
            LIMIT 24
            """
        )
        months = [r[0] for r in self.env.cr.fetchall() if r[0]]
        curr_ym = fields.Date.context_today(self).strftime("%Y-%m")
        if curr_ym not in months:
            months.insert(0, curr_ym)

        sent_mailings = Mailing.search([("is_template", "=", False)], order="sent_date desc, id desc", limit=200)
        user_ids = list({m.user_id.id for m in sent_mailings if m.user_id})
        users = Users.browse(user_ids)
        audience_tags = sorted({m.drip_audience_tag.strip() for m in sent_mailings if m.drip_audience_tag})

        return {
            "action_groups": [{"id": ag.id, "name": ag.name} for ag in ActionGroup.search([], order="sequence, name")],
            "schedules": [{"id": s.id, "name": s.name} for s in Schedule.search([], order="create_date desc, id desc", limit=100)],
            "mailing_lists": [{"id": ml.id, "name": ml.name} for ml in MailingList.search([], order="name")],
            "campaigns": [{"id": c.id, "name": c.name} for c in Campaign.search([], order="name")],
            "mailings": [{"id": m.id, "name": m.subject or f"Mailing #{m.id}"} for m in sent_mailings],
            "responsibles": [{"id": u.id, "name": u.name} for u in users],
            "cohorts": cohorts,
            "languages": ["English", "Spanish"],
            "countries": countries,
            "sub_clients": sub_clients,
            "audience_tags": audience_tags,
            "months": months,
            "ses_statuses": [{"value": k, "label": lbl} for k, lbl in SES_DELIVERY_STATUS_SELECTION] + [
                {"value": "none", "label": "No SES Event Yet"},
            ],
            "report_scopes": [
                {"value": "all", "label": "All Emails"},
                {"value": "launch_report", "label": "Report 1: Launch + Family Invite"},
                {"value": "campaigns_report", "label": "Report 2: Campaigns (Seasonal & Targeted)"},
                {"value": "launch", "label": "Launch Emails Only"},
                {"value": "family_invite", "label": "Family Invite Emails Only"},
                {"value": "seasonal_registered", "label": "Registered Seasonal"},
                {"value": "seasonal_non_registered", "label": "Non-Registered Seasonal"},
                {"value": "targeted", "label": "Targeted / Regional Campaigns"},
            ],
        }

    def _query_segment_breakdown(self, group_expr, alias, filters, date_from, date_to, limit=25):
        opts = self._report_options_from_filters(filters)
        cte_sql, cte_params = self._click_ctes_sql(opts)
        clicks_expr, clicker_expr, _dt, opened_expr, _bo = self._effective_click_exprs(opts)
        reg_sql = effective_reg_status_sql("mc")
        where_sql, params = self._build_trace_where(filters, date_from, date_to)

        sql = f"""
            {cte_sql}
            SELECT
                {group_expr} AS {alias},
                COUNT(*)::integer AS total,
                COALESCE(SUM(CASE WHEN mt.trace_status IN ('sent', 'open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS delivered,
                COALESCE(SUM(CASE WHEN {opened_expr} THEN 1 ELSE 0 END), 0)::integer AS opened,
                COALESCE(SUM({clicks_expr}), 0)::integer AS total_clicks,
                COALESCE(SUM(CASE WHEN {clicker_expr} THEN 1 ELSE 0 END), 0)::integer AS clicked,
                COUNT(DISTINCT CASE WHEN {clicker_expr} THEN COALESCE(mc.id::text, LOWER(TRIM(mt.email))) END)::integer AS unique_click_contacts,
                COALESCE(SUM(COALESCE(tc.robot_clicks, 0)), 0)::integer AS robot_clicks,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'bounce' THEN 1 ELSE 0 END), 0)::integer AS bounced,
                COUNT(DISTINCT CASE WHEN ({reg_sql} = 'registered') THEN COALESCE(mc.id::text, LOWER(TRIM(mt.email))) END)::integer AS registered,
                COALESCE(SUM(CASE WHEN {clicker_expr} AND ({reg_sql} = 'registered') THEN 1 ELSE 0 END), 0)::integer AS clicked_registered,
                COALESCE(SUM(CASE WHEN {clicker_expr} AND ({reg_sql} = 'non_registered') THEN 1 ELSE 0 END), 0)::integer AS clicked_non_registered,
                COALESCE(SUM(CASE WHEN {clicker_expr} AND ({reg_sql} = 'unclassified') THEN 1 ELSE 0 END), 0)::integer AS clicked_unclassified
            {self._BASE_JOIN}
            WHERE {where_sql}
            GROUP BY 1
            ORDER BY clicked DESC, total DESC
            LIMIT %s
        """
        self.env.cr.execute(sql, cte_params + params + [int(limit)])
        rows = []
        for r in self.env.cr.dictfetchall():
            den = r["delivered"] or r["total"]
            rows.append({
                **r,
                "open_rate": _pct(r["opened"], den),
                "ctr": _pct(r["clicked"], den),
                "ctor": _pct(r["clicked"], r["opened"]),
            })
        return rows

    def _query_eligibility_reconciliation(self, filters, date_from, date_to):
        """Summarize eligible vs marketable vs excluded/unengaged contacts and report reach."""
        contact_clauses = ["COALESCE(mc.x_studio_vhealth_contact, FALSE) = TRUE"]
        c_params = []
        if filters.get("cohort_group") and filters["cohort_group"] != "Unspecified":
            contact_clauses.append("mc.x_studio_cohort_group = %s")
            c_params.append(filters["cohort_group"])
        if filters.get("language"):
            contact_clauses.append("COALESCE(NULLIF(TRIM(mc.x_studio_aetna_language), ''), 'English') = %s")
            c_params.append(filters["language"])
        if filters.get("country") and filters["country"] != "Unspecified":
            contact_clauses.append("LOWER(TRIM(COALESCE(mc.x_drip_country, ''))) = LOWER(TRIM(%s))")
            c_params.append(filters["country"])
        if filters.get("sub_client") and filters["sub_client"] != "Unclassified":
            contact_clauses.append("TRIM(COALESCE(mc.x_studio_sub_client, '')) = TRIM(%s)")
            c_params.append(filters["sub_client"])

        c_where = " AND ".join(contact_clauses)
        self.env.cr.execute(
            f"""
            WITH scoped_contacts AS (
                SELECT
                    mc.id,
                    LOWER(TRIM(COALESCE(mc.email, ''))) AS norm_email,
                    COALESCE(mc.x_studio_aetna_member_status, 'Eligible') AS member_status,
                    (
                        EXISTS (
                            SELECT 1 FROM mail_blacklist mb
                            WHERE mb.active = TRUE AND LOWER(mb.email) = LOWER(TRIM(COALESCE(mc.email, '')))
                        )
                    ) AS is_blacklisted,
                    (
                        EXISTS (
                            SELECT 1 FROM mailing_subscription ms
                            WHERE ms.contact_id = mc.id AND ms.opt_out = TRUE
                        )
                        AND NOT EXISTS (
                            SELECT 1 FROM mailing_subscription ms2
                            WHERE ms2.contact_id = mc.id AND ms2.opt_out = FALSE
                        )
                    ) AS all_opted_out
                FROM mailing_contact mc
                WHERE {c_where}
            )
            SELECT
                COUNT(*)::integer AS total_program_contacts,
                COALESCE(SUM(CASE WHEN member_status = 'Eligible' THEN 1 ELSE 0 END), 0)::integer AS eligible_contacts,
                COALESCE(SUM(CASE WHEN member_status = 'Removed' THEN 1 ELSE 0 END), 0)::integer AS removed_contacts,
                COALESCE(SUM(CASE WHEN member_status = 'Eligible' AND norm_email = '' THEN 1 ELSE 0 END), 0)::integer AS missing_email_contacts,
                COALESCE(SUM(CASE WHEN member_status = 'Eligible' AND norm_email != '' AND (is_blacklisted OR all_opted_out) THEN 1 ELSE 0 END), 0)::integer AS excluded_optout_blacklist,
                COUNT(DISTINCT CASE WHEN member_status = 'Eligible' AND norm_email != '' AND NOT is_blacklisted AND NOT all_opted_out THEN norm_email END)::integer AS marketable_members
            FROM scoped_contacts
            """,
            c_params,
        )
        rec = self.env.cr.dictfetchone() or {}
        eligible = rec.get("eligible_contacts", 0)
        marketable = rec.get("marketable_members", 0)
        non_marketable = max(eligible - marketable, 0)

        # Contacts reached in current report filter vs never traced in window
        opts = self._report_options_from_filters(filters)
        cte_sql, cte_params = self._click_ctes_sql(opts)
        where_sql, params = self._build_trace_where(filters, date_from, date_to)
        self.env.cr.execute(
            f"""
            {cte_sql}
            SELECT
                COUNT(DISTINCT LOWER(TRIM(COALESCE(mt.email, ''))))::integer AS unique_traced_emails,
                COUNT(DISTINCT CASE WHEN mt.trace_status IN ('sent', 'open', 'reply') THEN LOWER(TRIM(COALESCE(mt.email, ''))) END)::integer AS unique_delivered_emails,
                COUNT(DISTINCT CASE WHEN mt.trace_status IN ('cancel', 'error') THEN LOWER(TRIM(COALESCE(mt.email, ''))) END)::integer AS unique_excluded_emails,
                COUNT(DISTINCT CASE WHEN COALESCE(mc.x_studio_vhealth_contact, FALSE) = FALSE AND (mc.x_studio_app_registered = 'Yes' OR mc.x_studio_app_unique_registered = 'Yes') THEN LOWER(TRIM(COALESCE(mt.email, ''))) END)::integer AS registered_outside_eligibility_base
            {self._BASE_JOIN}
            WHERE {where_sql}
            """,
            cte_params + params,
        )
        rep = self.env.cr.dictfetchone() or {}
        traced_emails = rep.get("unique_traced_emails", 0)

        Baseline = self.env["drip.reporting.group.baseline"].sudo()
        month_key = self._resolve_report_month_key(filters)
        static_baseline = Baseline.get_active_baseline(month_key)
        override_te = filters.get("static_total_eligible")
        override_mm = filters.get("static_marketable_members")
        if override_te not in (None, "", 0, "0"):
            te_val = max(int(override_te), 0)
            mm_val = min(max(int(override_mm or 0), 0), te_val)
            no_email_val = max(te_val - mm_val, 0)
            static_baseline = {
                **static_baseline,
                "has_data": True,
                "report_month": month_key or static_baseline.get("report_month") or "",
                "total_eligible": te_val,
                "marketable_members": mm_val,
                "no_email_or_duplicate": no_email_val,
                "no_email_or_duplicate_pct": _pct(no_email_val, te_val),
                "marketable_pct": _pct(mm_val, te_val),
                "note": filters.get("static_note") or static_baseline.get("note") or "",
            }
        baseline_history = Baseline.get_history_rows(limit=50)

        return {
            "total_program_contacts": rec.get("total_program_contacts", 0),
            "eligible_contacts": eligible,
            "removed_contacts": rec.get("removed_contacts", 0),
            "missing_email_contacts": rec.get("missing_email_contacts", 0),
            "excluded_optout_blacklist": rec.get("excluded_optout_blacklist", 0),
            "non_marketable_or_duplicate": non_marketable,
            "non_marketable_pct": _pct(non_marketable, eligible),
            "marketable_members": marketable,
            "marketable_pct": _pct(marketable, eligible),
            "unique_traced_emails": traced_emails,
            "unique_delivered_emails": rep.get("unique_delivered_emails", 0),
            "unique_excluded_in_mailings": rep.get("unique_excluded_emails", 0),
            "unengaged_or_not_targeted": max(marketable - traced_emails, 0),
            "registered_outside_eligibility_base": rep.get("registered_outside_eligibility_base", 0),
            "static_baseline": static_baseline,
            "baseline_history": baseline_history,
        }

    @api.model
    def save_static_group_baseline(self, total_eligible, marketable_members, report_month="", note=""):
        """Insert a new static group eligibility snapshot and preserve prior history."""
        try:
            te = int(total_eligible or 0)
            mm = int(marketable_members or 0)
        except (TypeError, ValueError) as exc:
            raise UserError(_("Total Eligible and Marketable Members must be valid whole numbers.")) from exc
        if te < 0 or mm < 0:
            raise UserError(_("Counts cannot be negative."))
        if mm > te:
            raise UserError(_("Marketable Members (%s) cannot exceed Total Eligible Members (%s).", mm, te))

        Baseline = self.env["drip.reporting.group.baseline"].sudo()
        rec = Baseline.create({
            "report_month": (report_month or "").strip() or False,
            "total_eligible": te,
            "marketable_members": mm,
            "note": (note or "").strip() or False,
        })
        month_key = rec.report_month or None
        return {
            "created_id": rec.id,
            "active": Baseline.get_active_baseline(month_key),
            "history": Baseline.get_history_rows(limit=50),
        }

    @api.model
    def restore_static_group_baseline(self, baseline_id, target_month=""):
        """Append a new active snapshot copied from an existing historical entry."""
        Baseline = self.env["drip.reporting.group.baseline"].sudo()
        src = Baseline.browse(int(baseline_id))
        if not src.exists():
            raise UserError(_("The selected history entry was not found."))
        month_val = (target_month or "").strip() or src.report_month or False
        rec = Baseline.create({
            "report_month": month_val,
            "total_eligible": src.total_eligible,
            "marketable_members": src.marketable_members,
            "note": _("Restored from snapshot #%s (%s)", src.id, src.note or "no note"),
        })
        return {
            "created_id": rec.id,
            "active": Baseline.get_active_baseline(rec.report_month or None),
            "history": Baseline.get_history_rows(limit=50),
        }

    @api.model
    def get_dashboard_data(self, filters=None):
        filters = dict(filters or {})
        date_from, date_to, prev_from, prev_to = self._resolve_date_windows(filters)

        curr = self._query_trace_totals(filters, date_from, date_to)
        if prev_from and prev_to:
            prev = self._query_trace_totals(filters, prev_from, prev_to)
        else:
            prev = {k: 0 for k in curr}

        deltas = {
            k: _delta_pct(curr[k], prev.get(k, 0))
            for k in (
                "total", "delivered", "opened", "clicked", "total_clicks", "robot_clicks",
                "bounced", "unsubscribed", "delivery_rate", "open_rate", "ctr", "ctor",
                "engagement_rate", "bounce_rate", "conversion_rate",
            )
        }

        opts = self._report_options_from_filters(filters)
        cte_sql, cte_params = self._click_ctes_sql(opts)
        _clicks_expr, clicker_expr, _dt, opened_expr, _bo = self._effective_click_exprs(opts)
        where_sql, params = self._build_trace_where(filters, date_from, date_to)

        # Monthly breakdown chart
        self.env.cr.execute(
            f"""
            {cte_sql}
            SELECT
                TO_CHAR(DATE_TRUNC('month', COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date)), 'YYYY-MM') AS month_key,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'sent' AND NOT {opened_expr} THEN 1 ELSE 0 END), 0)::integer AS delivered_only,
                COALESCE(SUM(CASE WHEN {opened_expr} THEN 1 ELSE 0 END), 0)::integer AS opened,
                COALESCE(SUM(CASE WHEN {clicker_expr} THEN 1 ELSE 0 END), 0)::integer AS clicked,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'bounce' THEN 1 ELSE 0 END), 0)::integer AS bounced,
                COALESCE(SUM(CASE WHEN mt.trace_status IN ('cancel', 'error') THEN 1 ELSE 0 END), 0)::integer AS canceled
            {self._BASE_JOIN}
            WHERE {where_sql}
            GROUP BY 1
            ORDER BY 1 ASC
            """,
            cte_params + params,
        )
        monthly = self.env.cr.dictfetchall()

        by_cohort = self._query_segment_breakdown(
            "COALESCE(NULLIF(TRIM(mc.x_studio_cohort_group), ''), 'Unspecified')",
            "cohort", filters, date_from, date_to, limit=30,
        )
        by_language = self._query_segment_breakdown(
            "COALESCE(NULLIF(TRIM(mc.x_studio_aetna_language), ''), 'English')",
            "language", filters, date_from, date_to, limit=10,
        )
        by_sub_client = self._query_segment_breakdown(
            "COALESCE(NULLIF(TRIM(mc.x_studio_sub_client), ''), 'Unclassified / Blank')",
            "sub_client", filters, date_from, date_to, limit=50,
        )
        by_country = self._query_segment_breakdown(
            "COALESCE(NULLIF(TRIM(mc.x_drip_country), ''), 'Unspecified')",
            "country", filters, date_from, date_to, limit=30,
        )

        recent_campaigns = self.get_campaigns_page(filters, offset=0, limit=10)["rows"]

        prep_mailings = self.env["mailing.mailing"].sudo().search(
            [("is_template", "=", False), ("state", "in", ("draft", "in_queue", "sending"))],
            order="schedule_date asc, id desc",
            limit=10,
        )
        campaigns_in_preparation = [
            {
                "id": m.id,
                "subject": m.subject or "",
                "schedule_date": fields.Datetime.to_string(m.schedule_date) if m.schedule_date else "",
                "responsible": m.user_id.name if m.user_id else "",
                "state": m.state,
                "recipients_model": m.mailing_model_id.name if m.mailing_model_id else "Mailing List",
            }
            for m in prep_mailings
        ]

        top_link_trackers = self._query_top_link_trackers(filters, date_from, date_to)
        failure_reasons = self._query_failure_reasons(filters, date_from, date_to, curr)
        action_group_funnel = self._query_action_group_funnel(filters, date_from, date_to)
        eligibility_reconciliation = self._query_eligibility_reconciliation(filters, date_from, date_to)

        return {
            "window": {
                "date_from": fields.Datetime.to_string(date_from) if date_from else "",
                "date_to": fields.Datetime.to_string(date_to) if date_to else "",
                "prev_from": fields.Datetime.to_string(prev_from) if prev_from else "",
                "prev_to": fields.Datetime.to_string(prev_to) if prev_to else "",
            },
            "kpis": curr,
            "previous": prev,
            "deltas": deltas,
            "eligibility_reconciliation": eligibility_reconciliation,
            "charts": {
                "monthly": monthly,
                "period_compare": {
                    "labels": ["Sent", "Delivered", "Opened", "Unique Clicks", "Bounced", "Unsubscribed"],
                    "current": [curr["sent"], curr["delivered"], curr["opened"], curr["clicked"], curr["bounced"], curr["unsubscribed"]],
                    "previous": [prev.get("sent", 0), prev.get("delivered", 0), prev.get("opened", 0), prev.get("clicked", 0), prev.get("bounced", 0), prev.get("unsubscribed", 0)],
                },
                "by_cohort": by_cohort,
                "by_language": by_language,
                "by_sub_client": by_sub_client,
                "by_country": by_country,
            },
            "tables": {
                "recent_campaigns": recent_campaigns,
                "campaigns_in_preparation": campaigns_in_preparation,
                "top_link_trackers": top_link_trackers,
                "failure_reasons": failure_reasons,
                "action_group_funnel": action_group_funnel,
                "by_sub_client": by_sub_client,
                "by_country": by_country,
            },
        }

    def _get_subject_resolver(self):
        return self.env["drip.reporting.subject.mapping"].build_resolver()

    def _query_top_link_trackers(self, filters, date_from, date_to):
        opts = self._report_options_from_filters(filters)
        cte_sql, cte_params = self._click_ctes_sql(opts)
        where_sql, params = self._build_trace_where(filters, date_from, date_to)
        self.env.cr.execute(
            f"""
            {cte_sql}
            SELECT
                cc.link_id AS id,
                MAX(cc.click_date) AS create_date,
                COALESCE(NULLIF(TRIM(cc.url_title), ''), cc.url_clicked, '') AS title,
                COALESCE(cc.url_clicked, '') AS url,
                mm.id AS mailing_id,
                COALESCE(mm.subject, '') AS mailing_subject,
                SUM(CASE WHEN NOT cc.is_robot AND NOT cc.is_non_cta THEN 1 ELSE 0 END)::integer AS count,
                SUM(CASE WHEN cc.is_robot THEN 1 ELSE 0 END)::integer AS robot_count,
                COUNT(*)::integer AS raw_count
            FROM classified_clicks cc
            JOIN mailing_trace mt ON mt.id = cc.mailing_trace_id
            JOIN mailing_mailing mm ON mm.id = mt.mass_mailing_id
            LEFT JOIN drip_action_group_schedule sched ON sched.id = mm.drip_action_group_schedule_id
            LEFT JOIN drip_action_group ag ON ag.id = sched.action_group_id
            LEFT JOIN mailing_contact mc ON mc.id = mt.res_id AND mt.model = 'mailing.contact'
            WHERE {where_sql}
              AND cc.link_id IS NOT NULL
            GROUP BY cc.link_id, cc.url_title, cc.url_clicked, mm.id, mm.subject
            ORDER BY count DESC, raw_count DESC
            LIMIT 15
            """,
            cte_params + params,
        )
        rows = self.env.cr.dictfetchall()
        if rows:
            for r in rows:
                r["create_date"] = fields.Datetime.to_string(r["create_date"]) if r["create_date"] else ""
            return rows

        # Fallback to link.tracker when no trace-linked click rows exist yet
        Tracker = self.env["link.tracker"].sudo()
        domain = [("mass_mailing_id", "!=", False)] if "mass_mailing_id" in Tracker._fields else []
        if date_from:
            domain.append(("create_date", ">=", date_from))
        if date_to:
            domain.append(("create_date", "<=", date_to))
        resolve_subject = self._get_subject_resolver()
        rows = []
        for lt in Tracker.search(domain, order="count desc, id desc", limit=10):
            mm = lt.mass_mailing_id if ("mass_mailing_id" in lt._fields and lt.mass_mailing_id) else False
            if mm:
                _, resolved_subj = resolve_subject(
                    raw_subject=mm.subject,
                    schedule_name=mm.drip_action_group_schedule_id.name if mm.drip_action_group_schedule_id else "",
                    mailing_internal_name=mm.drip_internal_name,
                    mailing_display_subject=mm.drip_display_subject,
                )
            else:
                resolved_subj = ""
            rows.append({
                "id": lt.id,
                "create_date": fields.Datetime.to_string(lt.create_date) if lt.create_date else "",
                "title": lt.title or lt.url or "",
                "url": lt.url or "",
                "mailing_id": mm.id if mm else False,
                "mailing_subject": resolved_subj,
                "count": int(lt.count or 0),
                "robot_count": 0,
                "raw_count": int(lt.count or 0),
            })
        return rows

    def _query_failure_reasons(self, filters, date_from, date_to, kpis):
        opts = self._report_options_from_filters(filters)
        cte_sql, cte_params = self._click_ctes_sql(opts)
        where_sql, params = self._build_trace_where(filters, date_from, date_to)
        bounce_sql = effective_bounce_type_sql("mt")
        self.env.cr.execute(
            f"""
            {cte_sql}
            SELECT
                CASE
                    WHEN mt.ses_delivery_status = 'complaint' THEN 'ses_complaint'
                    WHEN mt.ses_delivery_status = 'rejected' THEN 'ses_rejected'
                    WHEN mt.ses_delivery_status = 'rendering_failure' THEN 'ses_rendering_failure'
                    WHEN mt.trace_status = 'bounce' AND ({bounce_sql}) = 'hard' THEN 'hard_bounce'
                    WHEN mt.trace_status = 'bounce' THEN 'soft_bounce'
                    ELSE COALESCE(NULLIF(TRIM(mt.failure_type), ''), mt.trace_status)
                END AS reason_key,
                COUNT(*)::integer AS cnt
            {self._BASE_JOIN}
            WHERE {where_sql}
              AND (
                  mt.trace_status IN ('bounce', 'error', 'cancel')
                  OR mt.ses_delivery_status IN ('complaint', 'rejected', 'rendering_failure')
              )
            GROUP BY 1
            ORDER BY cnt DESC
            """,
            cte_params + params,
        )
        rows = [{"reason": _("Opted Out / Unsubscribed"), "count": kpis.get("unsubscribed", 0)}]
        label_map = {
            "hard_bounce": _("Hard Bounce"),
            "soft_bounce": _("Soft Bounce"),
            "ses_complaint": _("SES Spam Complaint"),
            "ses_rejected": _("Rejected by SES"),
            "ses_rendering_failure": _("SES Rendering Failure"),
            "bounce": _("Bounced"),
            "error": _("SMTP / Send Error"),
            "cancel": _("Cancelled / Excluded"),
            "mail_email_invalid": _("Invalid Email Address"),
            "mail_email_missing": _("Missing Email Address"),
            "mail_dup": _("Duplicated Email"),
            "mail_bl": _("Blacklisted"),
            "mail_optout": _("Opted Out"),
            "mail_bounce": _("Bounce"),
        }
        for r in self.env.cr.dictfetchall():
            key = r["reason_key"] or "error"
            rows.append({"reason": label_map.get(key, key.replace("_", " ").title()), "count": r["cnt"]})
        return rows

    def _query_action_group_funnel(self, filters, date_from, date_to):
        clauses = ["1=1"]
        params = []
        if date_from:
            clauses.append("sl.executed_at >= %s")
            params.append(fields.Datetime.to_string(date_from))
        if date_to:
            clauses.append("sl.executed_at <= %s")
            params.append(fields.Datetime.to_string(date_to))
        if filters.get("action_group_id"):
            clauses.append("sched.action_group_id = %s")
            params.append(int(filters["action_group_id"]))
        if filters.get("schedule_id"):
            clauses.append("sl.schedule_id = %s")
            params.append(int(filters["schedule_id"]))
        if filters.get("mailing_list_id"):
            clauses.append("sched.mailing_list_id = %s")
            params.append(int(filters["mailing_list_id"]))

        self.env.cr.execute(
            f"""
            SELECT
                sl.id,
                sl.schedule_id,
                sched.name AS schedule_name,
                ag.name AS action_group_name,
                sl.cycle_number,
                sl.step_name,
                sl.action_type,
                sl.executed_at,
                sl.mailing_id,
                COALESCE(sl.affected_count, 0)::integer AS targeted,
                COALESCE(SUM(CASE WHEN mt.trace_status IN ('sent', 'open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS delivered,
                COALESCE(SUM(CASE WHEN mt.open_datetime IS NOT NULL OR mt.trace_status IN ('open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS opened,
                COALESCE(SUM(CASE WHEN mt.links_click_datetime IS NOT NULL THEN 1 ELSE 0 END), 0)::integer AS clicked,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'bounce' THEN 1 ELSE 0 END), 0)::integer AS bounced
            FROM drip_action_group_schedule_line sl
            JOIN drip_action_group_schedule sched ON sched.id = sl.schedule_id
            JOIN drip_action_group ag ON ag.id = sched.action_group_id
            LEFT JOIN mailing_trace mt ON mt.mass_mailing_id = sl.mailing_id
            WHERE {' AND '.join(clauses)}
            GROUP BY sl.id, sched.name, ag.name
            ORDER BY sl.executed_at DESC NULLS LAST, sl.id DESC
            LIMIT 100
            """,
            params,
        )
        rows = []
        for r in self.env.cr.dictfetchall():
            rows.append({
                **r,
                "executed_at": fields.Datetime.to_string(r["executed_at"]) if r["executed_at"] else "",
                "open_rate": _pct(r["opened"], r["delivered"] or r["targeted"]),
                "ctr": _pct(r["clicked"], r["delivered"] or r["targeted"]),
            })
        return rows

    def _query_campaign_rows(self, filters, date_from, date_to, offset=0, limit=25, search="", order_asc=False):
        opts = self._report_options_from_filters(filters)
        cte_sql, cte_params = self._click_ctes_sql(opts)
        clicks_expr, clicker_expr, click_dt_expr, opened_expr, bot_open_expr = self._effective_click_exprs(opts)
        cat_sql = effective_report_category_sql("mm", "ag")
        tag_sql = effective_audience_tag_sql("mm", "ag")
        reg_sql = effective_reg_status_sql("mc")
        bounce_sql = effective_bounce_type_sql("mt")
        unsub_sql = self._unsub_trace_cond_sql()
        where_sql, params = self._build_trace_where(filters, date_from, date_to)
        if search:
            where_sql += " AND (mm.subject ILIKE %s OR COALESCE(mm.drip_internal_name, '') ILIKE %s OR COALESCE(mm.drip_display_subject, '') ILIKE %s)"
            sp = f"%{search.strip()}%"
            params.extend([sp, sp, sp])

        attr_days = opts["attribution_days"]
        sent_ref_sql = "COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date)"
        in_win_sql = (
            f"({clicker_expr} AND ({reg_sql} = 'registered') "
            f"AND {click_dt_expr} IS NOT NULL "
            f"AND EXTRACT(EPOCH FROM ({click_dt_expr} - {sent_ref_sql})) / 86400.0 BETWEEN 0 AND {attr_days} "
            f"AND (mc.x_studio_registration_date IS NULL OR mc.x_studio_registration_date >= DATE({sent_ref_sql})))"
        )

        self.env.cr.execute(
            f"""
            {cte_sql}
            SELECT COUNT(DISTINCT mm.id)::integer
            {self._BASE_JOIN}
            WHERE {where_sql}
            """,
            cte_params + params,
        )
        total_count = (self.env.cr.fetchone() or [0])[0]

        order_dir = "ASC" if order_asc else "DESC"
        self.env.cr.execute(
            f"""
            {cte_sql}
            SELECT
                mm.id,
                mm.subject,
                mm.drip_internal_name,
                mm.drip_display_subject,
                mm.state,
                ({cat_sql}) AS report_category,
                ({tag_sql}) AS audience_tag,
                COALESCE(mm.sent_date, mm.create_date) AS sent_date,
                sched.id AS schedule_id,
                sched.name AS schedule_name,
                ag.name AS action_group_name,
                COALESCE(mm.drip_step_number, 0)::integer AS step_number,
                COALESCE(
                    sched.mailing_list_id,
                    (SELECT r.mailing_list_id FROM mail_mass_mailing_list_rel r WHERE r.mailing_mailing_id = mm.id ORDER BY r.mailing_list_id LIMIT 1)
                ) AS mailing_list_id,
                COUNT(*)::integer AS total,
                COALESCE(SUM(CASE WHEN mt.trace_status NOT IN ('outgoing', 'cancel') THEN 1 ELSE 0 END), 0)::integer AS sent_attempts,
                COALESCE(SUM(CASE WHEN mt.trace_status IN ('sent', 'open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS delivered,
                COALESCE(SUM(CASE WHEN {opened_expr} THEN 1 ELSE 0 END), 0)::integer AS opened,
                COALESCE(SUM(CASE WHEN {bot_open_expr} THEN 1 ELSE 0 END), 0)::integer AS bot_only_opens,
                COALESCE(SUM({clicks_expr}), 0)::integer AS total_clicks,
                COALESCE(SUM(CASE WHEN {clicker_expr} THEN 1 ELSE 0 END), 0)::integer AS clicked,
                COUNT(DISTINCT CASE WHEN {clicker_expr} THEN COALESCE(mc.id::text, LOWER(TRIM(mt.email))) END)::integer AS unique_click_contacts,
                COALESCE(SUM(COALESCE(tc.robot_clicks, 0)), 0)::integer AS robot_clicks,
                COALESCE(SUM(COALESCE(tc.non_cta_clicks, 0)), 0)::integer AS non_cta_clicks,
                COALESCE(SUM(CASE WHEN {clicker_expr} AND ({reg_sql} = 'registered') THEN 1 ELSE 0 END), 0)::integer AS clicked_registered,
                COALESCE(SUM(CASE WHEN {clicker_expr} AND ({reg_sql} = 'non_registered') THEN 1 ELSE 0 END), 0)::integer AS clicked_non_registered,
                COALESCE(SUM(CASE WHEN {clicker_expr} AND ({reg_sql} = 'unclassified') THEN 1 ELSE 0 END), 0)::integer AS clicked_unclassified,
                COALESCE(SUM(CASE WHEN {in_win_sql} THEN 1 ELSE 0 END), 0)::integer AS clicked_reg_in_window,
                COALESCE(SUM(CASE WHEN {clicker_expr} AND ({reg_sql} = 'registered') AND NOT {in_win_sql} THEN 1 ELSE 0 END), 0)::integer AS clicked_reg_outside_window,
                COALESCE(SUM(CASE WHEN mt.reply_datetime IS NOT NULL OR mt.trace_status = 'reply' THEN 1 ELSE 0 END), 0)::integer AS replied,
                COALESCE(SUM(CASE WHEN mt.ses_delivery_status = 'delivered' THEN 1 ELSE 0 END), 0)::integer AS ses_confirmed_delivered,
                COALESCE(SUM(CASE WHEN mt.ses_delivery_status = 'complaint' THEN 1 ELSE 0 END), 0)::integer AS ses_complaints,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'bounce' THEN 1 ELSE 0 END), 0)::integer AS bounced,
                COALESCE(SUM(CASE WHEN ({bounce_sql}) = 'hard' THEN 1 ELSE 0 END), 0)::integer AS hard_bounced,
                COALESCE(SUM(CASE WHEN ({bounce_sql}) = 'soft' THEN 1 ELSE 0 END), 0)::integer AS soft_bounced,
                COALESCE(SUM(CASE WHEN {unsub_sql} THEN 1 ELSE 0 END), 0)::integer AS unsubscribed,
                COALESCE(SUM(CASE WHEN mt.trace_status IN ('cancel', 'error') THEN 1 ELSE 0 END), 0)::integer AS failed
            {self._BASE_JOIN}
            WHERE {where_sql}
            GROUP BY mm.id, sched.id, sched.name, ag.name, ag.report_category, ag.code, ag.audience_tag, sched.mailing_list_id
            ORDER BY COALESCE(mm.sent_date, mm.create_date) {order_dir}, mm.id {order_dir}
            LIMIT %s OFFSET %s
            """,
            cte_params + params + [int(limit), int(offset)],
        )
        raw_rows = self.env.cr.dictfetchall()
        list_ids = [r["mailing_list_id"] for r in raw_rows if r.get("mailing_list_id")]
        list_map = {
            ml.id: ml.name
            for ml in self.env["mailing.list"].sudo().browse(list(set(list_ids)))
        }

        resolve_subject = self._get_subject_resolver()
        rows = []
        for r in raw_rows:
            tot = r["total"]
            deliv = r["delivered"]
            den = deliv or r["sent_attempts"] or tot
            opened = r["opened"]
            clicked = r["clicked"]
            t_clicks = r["total_clicks"]
            internal_name, resolved_subject = resolve_subject(
                raw_subject=r["subject"],
                schedule_name=r["schedule_name"],
                mailing_internal_name=r.get("drip_internal_name"),
                mailing_display_subject=r.get("drip_display_subject"),
            )
            rows.append({
                "id": r["id"],
                "subject": resolved_subject,
                "raw_subject": r["subject"] or "",
                "internal_name": internal_name,
                "report_category": r["report_category"] or "other",
                "audience_tag": r["audience_tag"] or "",
                "state": r["state"] or "",
                "sent_date": fields.Datetime.to_string(r["sent_date"]) if r["sent_date"] else "",
                "schedule_id": r["schedule_id"] or False,
                "schedule_name": r["schedule_name"] or "",
                "action_group_name": r["action_group_name"] or "",
                "step_number": r["step_number"],
                "mailing_list_name": list_map.get(r["mailing_list_id"], ""),
                "total": tot,
                "sent": r["sent_attempts"],
                "delivered": deliv,
                "opened": opened,
                "bot_only_opens": r["bot_only_opens"],
                "clicked": clicked,
                "unique_clicks": clicked,
                "unique_click_contacts": r["unique_click_contacts"],
                "total_clicks": t_clicks,
                "robot_clicks": r["robot_clicks"],
                "non_cta_clicks": r["non_cta_clicks"],
                "clicked_registered": r["clicked_registered"],
                "clicked_non_registered": r["clicked_non_registered"],
                "clicked_unclassified": r["clicked_unclassified"],
                "clicked_reg_in_window": r["clicked_reg_in_window"],
                "clicked_reg_outside_window": r["clicked_reg_outside_window"],
                "replied": r["replied"],
                "ses_confirmed_delivered": r["ses_confirmed_delivered"],
                "ses_complaints": r["ses_complaints"],
                "bounced": r["bounced"],
                "hard_bounced": r["hard_bounced"],
                "soft_bounced": r["soft_bounced"],
                "unsubscribed": r["unsubscribed"],
                "failed": r["failed"],
                "received_pct": _pct(deliv, tot),
                "opened_pct": _pct(opened, den),
                "clicks_pct": _pct(clicked, den),
                "total_clicks_pct": _pct(t_clicks, den),
                "ctor": _pct(clicked, opened),
                "total_ctor": _pct(t_clicks, opened),
                "clicked_reg_pct": _pct(r["clicked_registered"], clicked),
                "clicked_non_reg_pct": _pct(r["clicked_non_registered"], clicked),
                "clicked_unclassified_pct": _pct(r["clicked_unclassified"], clicked),
                "replied_pct": _pct(r["replied"], den),
                "bounced_pct": _pct(r["bounced"], r["sent_attempts"] or tot),
                "unsubscribe_pct": _pct(r["unsubscribed"], den),
            })
        return rows, total_count

    @api.model
    def get_campaigns_page(self, filters=None, offset=0, limit=25, search=""):
        filters = dict(filters or {})
        date_from, date_to, _, _ = self._resolve_date_windows(filters)
        rows, total_count = self._query_campaign_rows(filters, date_from, date_to, offset=offset, limit=limit, search=search)
        return {"rows": rows, "total": total_count}

    @api.model
    def get_recipients_page(self, filters=None, offset=0, limit=50, search=""):
        filters = dict(filters or {})
        date_from, date_to, _, _ = self._resolve_date_windows(filters)
        opts = self._report_options_from_filters(filters)
        cte_sql, cte_params = self._click_ctes_sql(opts)
        clicks_expr, _clicker_expr, click_dt_expr, _opened_expr, _bo = self._effective_click_exprs(opts)
        reg_sql = effective_reg_status_sql("mc")
        bounce_sql = effective_bounce_type_sql("mt")
        where_sql, params = self._build_trace_where(filters, date_from, date_to)
        if search:
            where_sql += " AND (mt.email ILIKE %s OR mc.name ILIKE %s OR mm.subject ILIKE %s OR COALESCE(mm.drip_internal_name, '') ILIKE %s OR COALESCE(mm.drip_display_subject, '') ILIKE %s OR mc.x_studio_sub_client ILIKE %s)"
            pattern = f"%{search.strip()}%"
            params.extend([pattern, pattern, pattern, pattern, pattern, pattern])

        self.env.cr.execute(
            f"""
            {cte_sql}
            SELECT COUNT(*)::integer
            {self._BASE_JOIN}
            WHERE {where_sql}
            """,
            cte_params + params,
        )
        total_count = (self.env.cr.fetchone() or [0])[0]

        self.env.cr.execute(
            f"""
            {cte_sql}
            SELECT
                mt.id,
                mc.id AS contact_id,
                COALESCE(mc.name, mt.email) AS contact_name,
                mt.email,
                mm.id AS mailing_id,
                mm.subject AS campaign_subject,
                mm.drip_internal_name,
                mm.drip_display_subject,
                sched.name AS schedule_name,
                COALESCE(NULLIF(TRIM(mc.x_studio_cohort_group), ''), 'Unspecified') AS cohort_group,
                COALESCE(NULLIF(TRIM(mc.x_studio_aetna_language), ''), 'English') AS language,
                COALESCE(NULLIF(TRIM(mc.x_studio_sub_client), ''), 'Unclassified') AS sub_client,
                COALESCE(NULLIF(TRIM(mc.x_drip_country), ''), 'Unspecified') AS country,
                COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date) AS sent_datetime,
                mt.open_datetime,
                ({click_dt_expr}) AS links_click_datetime,
                ({clicks_expr})::integer AS human_clicks,
                COALESCE(tc.robot_clicks, 0)::integer AS robot_clicks,
                mt.reply_datetime,
                mt.trace_status,
                mt.ses_delivery_status,
                mt.ses_bounce_type,
                ({bounce_sql}) AS bounce_type,
                mt.failure_reason,
                ({reg_sql}) AS registration_status,
                COALESCE(mc.x_studio_app_registered, 'Not Selected') AS app_registered,
                COALESCE(mc.x_studio_app_unique_registered, 'Not selected') AS app_unique_registered,
                mc.x_studio_registration_date AS registration_date
            {self._BASE_JOIN}
            WHERE {where_sql}
            ORDER BY COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date) DESC, mt.id DESC
            LIMIT %s OFFSET %s
            """,
            cte_params + params + [int(limit), int(offset)],
        )
        resolve_subject = self._get_subject_resolver()
        rows = []
        for r in self.env.cr.dictfetchall():
            internal_name, resolved_subject = resolve_subject(
                raw_subject=r["campaign_subject"],
                schedule_name=r.get("schedule_name"),
                mailing_internal_name=r.get("drip_internal_name"),
                mailing_display_subject=r.get("drip_display_subject"),
            )
            rows.append({
                "id": r["id"],
                "contact_id": r["contact_id"] or False,
                "contact_name": r["contact_name"] or "",
                "email": r["email"] or "",
                "mailing_id": r["mailing_id"],
                "campaign_subject": resolved_subject,
                "campaign_internal_name": internal_name,
                "cohort_group": r["cohort_group"],
                "language": r["language"],
                "sub_client": r["sub_client"],
                "country": r["country"],
                "sent_datetime": fields.Datetime.to_string(r["sent_datetime"]) if r["sent_datetime"] else "",
                "open_datetime": fields.Datetime.to_string(r["open_datetime"]) if r["open_datetime"] else "",
                "links_click_datetime": fields.Datetime.to_string(r["links_click_datetime"]) if r["links_click_datetime"] else "",
                "human_clicks": r["human_clicks"],
                "robot_clicks": r["robot_clicks"],
                "reply_datetime": fields.Datetime.to_string(r["reply_datetime"]) if r["reply_datetime"] else "",
                "trace_status": r["trace_status"] or "",
                "ses_delivery_status": r["ses_delivery_status"] or "",
                "ses_bounce_type": r["ses_bounce_type"] or "",
                "bounce_type": r["bounce_type"] or "",
                "failure_reason": (r["failure_reason"] or "")[:120],
                "registration_status": r["registration_status"],
                "app_registered": r["app_registered"] or "Not Selected",
                "app_unique_registered": r["app_unique_registered"] or "Not selected",
                "registration_date": str(r["registration_date"]) if r["registration_date"] else "",
            })
        return {"rows": rows, "total": total_count}

    def _query_click_audit_rows(self, filters, date_from, date_to, robot_only=False, limit=5000):
        opts = self._report_options_from_filters(filters)
        cte_sql, cte_params = self._click_ctes_sql(opts)
        reg_sql = effective_reg_status_sql("mc")
        cat_sql = effective_report_category_sql("mm", "ag")
        where_sql, params = self._build_trace_where(filters, date_from, date_to)
        attr_days = opts["attribution_days"]
        sent_ref_sql = "COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date)"
        if robot_only:
            filter_click = "cc.is_robot"
        elif opts["exclude_robot_clicks"] and opts["exclude_non_cta"]:
            filter_click = "NOT cc.is_robot AND NOT cc.is_non_cta"
        elif opts["exclude_robot_clicks"]:
            filter_click = "NOT cc.is_robot"
        elif opts["exclude_non_cta"]:
            filter_click = "NOT cc.is_non_cta"
        else:
            filter_click = "TRUE"

        self.env.cr.execute(
            f"""
            {cte_sql}
            SELECT
                cc.click_id,
                {sent_ref_sql} AS sent_timestamp,
                mm.subject AS email_subject,
                mm.drip_internal_name,
                mm.drip_display_subject,
                sched.name AS schedule_name,
                ({cat_sql}) AS report_category,
                cc.click_date,
                ROUND((EXTRACT(EPOCH FROM (cc.click_date - {sent_ref_sql})) / 86400.0)::numeric, 2) AS days_between,
                cc.url_clicked,
                mt.email,
                COALESCE(mc.name, mt.email) AS contact_name,
                COALESCE(NULLIF(TRIM(mc.x_studio_sub_client), ''), 'Unclassified') AS sub_client,
                COALESCE(NULLIF(TRIM(mc.x_drip_country), ''), 'Unspecified') AS country,
                COALESCE(NULLIF(TRIM(mc.x_studio_cohort_group), ''), 'Unspecified') AS cohort_group,
                COALESCE(NULLIF(TRIM(mc.x_studio_aetna_language), ''), 'English') AS language,
                ({reg_sql}) AS registration_status,
                COALESCE(mc.x_studio_app_registered, 'Not Selected') AS app_registered,
                COALESCE(mc.x_studio_app_unique_registered, 'Not selected') AS app_unique_registered,
                mc.x_studio_registration_date AS registration_date,
                cc.is_robot,
                cc.is_non_cta,
                cc.click_ip,
                (
                    ({reg_sql} = 'registered')
                    AND EXTRACT(EPOCH FROM (cc.click_date - {sent_ref_sql})) / 86400.0 BETWEEN 0 AND {attr_days}
                    AND (mc.x_studio_registration_date IS NULL OR mc.x_studio_registration_date >= DATE({sent_ref_sql}))
                ) AS in_attribution_window
            FROM classified_clicks cc
            JOIN mailing_trace mt ON mt.id = cc.mailing_trace_id
            JOIN mailing_mailing mm ON mm.id = mt.mass_mailing_id
            LEFT JOIN drip_action_group_schedule sched ON sched.id = mm.drip_action_group_schedule_id
            LEFT JOIN drip_action_group ag ON ag.id = sched.action_group_id
            LEFT JOIN mailing_contact mc ON mc.id = mt.res_id AND mt.model = 'mailing.contact'
            WHERE {where_sql}
              AND {filter_click}
            ORDER BY cc.click_date DESC, cc.click_id DESC
            LIMIT %s
            """,
            cte_params + params + [int(limit)],
        )
        resolve_subject = self._get_subject_resolver()
        rows = []
        for r in self.env.cr.dictfetchall():
            internal_name, resolved_subject = resolve_subject(
                raw_subject=r["email_subject"],
                schedule_name=r.get("schedule_name"),
                mailing_internal_name=r.get("drip_internal_name"),
                mailing_display_subject=r.get("drip_display_subject"),
            )
            rows.append({
                **r,
                "email_subject": resolved_subject,
                "internal_name": internal_name,
                "sent_timestamp": fields.Datetime.to_string(r["sent_timestamp"]) if r["sent_timestamp"] else "",
                "click_date": fields.Datetime.to_string(r["click_date"]) if r["click_date"] else "",
                "days_between": float(r["days_between"] or 0.0),
                "registration_date": str(r["registration_date"]) if r["registration_date"] else "",
            })
        return rows

    @api.model
    def get_monthly_report_data(self, report_type="launch_emails", filters=None):
        """Build complete reconciled dataset for Report 1 (Launch Emails) or Report 2 (Campaigns)."""
        filters = dict(filters or {})
        if "report_scope" not in filters or not filters.get("report_scope"):
            filters["report_scope"] = "launch_report" if report_type == "launch_emails" else "campaigns_report"

        date_from, date_to, _, _ = self._resolve_date_windows(filters)
        kpis = self._query_trace_totals(filters, date_from, date_to)
        mailing_rows, _cnt = self._query_campaign_rows(filters, date_from, date_to, offset=0, limit=500, order_asc=True)
        sub_client_rows = self._query_segment_breakdown(
            "COALESCE(NULLIF(TRIM(mc.x_studio_sub_client), ''), 'Unclassified / Blank')",
            "sub_client", filters, date_from, date_to, limit=200,
        )
        country_rows = self._query_segment_breakdown(
            "COALESCE(NULLIF(TRIM(mc.x_drip_country), ''), 'Unspecified')",
            "country", filters, date_from, date_to, limit=100,
        )
        cohort_rows = self._query_segment_breakdown(
            "COALESCE(NULLIF(TRIM(mc.x_studio_cohort_group), ''), 'Unspecified')",
            "cohort", filters, date_from, date_to, limit=50,
        )
        language_rows = self._query_segment_breakdown(
            "COALESCE(NULLIF(TRIM(mc.x_studio_aetna_language), ''), 'English')",
            "language", filters, date_from, date_to, limit=10,
        )
        eligibility = self._query_eligibility_reconciliation(filters, date_from, date_to)
        human_clicks = self._query_click_audit_rows(filters, date_from, date_to, robot_only=False, limit=5000)
        robot_clicks = self._query_click_audit_rows(filters, date_from, date_to, robot_only=True, limit=5000)

        return {
            "report_type": report_type,
            "filters": filters,
            "window": {
                "date_from": fields.Datetime.to_string(date_from) if date_from else "",
                "date_to": fields.Datetime.to_string(date_to) if date_to else "",
            },
            "kpis": kpis,
            "mailing_rows": mailing_rows,
            "sub_client_rows": sub_client_rows,
            "country_rows": country_rows,
            "cohort_rows": cohort_rows,
            "language_rows": language_rows,
            "eligibility": eligibility,
            "human_clicks": human_clicks,
            "robot_clicks": robot_clicks,
        }

    @api.model
    def export_report_csv(self, filters=None, section="campaigns", search=""):
        buf = io.StringIO()
        writer = csv.writer(buf)

        if section == "recipients":
            data = self.get_recipients_page(filters, offset=0, limit=5000, search=search)["rows"]
            writer.writerow([
                "Contact Name", "Email", "Mailing Subject", "Sub-Client", "Country", "Cohort", "Language",
                "Sent Date", "Open Date", "Human Click Date", "Human Clicks", "Robot Clicks",
                "Status", "SES Delivery Status", "SES Bounce Type", "Bounce Type",
                "Reg Status", "App Registered", "Registration Date", "Failure Reason",
            ])
            for r in data:
                writer.writerow([
                    r["contact_name"], r["email"], r["campaign_subject"], r["sub_client"], r["country"],
                    r["cohort_group"], r["language"], r["sent_datetime"], r["open_datetime"],
                    r["links_click_datetime"], r["human_clicks"], r["robot_clicks"], r["trace_status"],
                    r["ses_delivery_status"], r["ses_bounce_type"], r["bounce_type"],
                    r["registration_status"], r["app_registered"], r["registration_date"], r["failure_reason"],
                ])
            filename = "email_marketing_recipients_report.csv"
        elif section == "funnel":
            date_from, date_to, _, _ = self._resolve_date_windows(filters or {})
            data = self._query_action_group_funnel(filters or {}, date_from, date_to)
            writer.writerow([
                "Action Group", "Scheduled Campaign", "Cycle #", "Step", "Action Type",
                "Executed At", "Targeted", "Delivered", "Opened", "Clicked", "Bounced", "Open %", "Click %",
            ])
            for r in data:
                writer.writerow([
                    r["action_group_name"], r["schedule_name"], r["cycle_number"], r["step_name"], r["action_type"],
                    r["executed_at"], r["targeted"], r["delivered"], r["opened"], r["clicked"],
                    r["bounced"], r["open_rate"], r["ctr"],
                ])
            filename = "email_marketing_step_funnel_report.csv"
        else:
            data = self.get_campaigns_page(filters, offset=0, limit=1000, search=search)["rows"]
            writer.writerow([
                "Sent Date", "Category", "Audience Tag", "Subject", "Action Group", "Step #", "Mailing List", "Status",
                "Targeted", "Delivered", "SES Confirmed", "Unique Opened", "Unique Clickers", "Total Human Clicks", "Robot Clicks",
                "Clicked & Reg", "Clicked & Non-Reg", "Clicked & Unclassified",
                "Unsubscribed", "SES Complaints", "Hard Bounce", "Soft Bounce",
                "Delivered %", "Opened %", "Click %", "CTOR %", "Bounce %",
            ])
            for r in data:
                writer.writerow([
                    r["sent_date"], r["report_category"], r["audience_tag"], r["subject"],
                    r["action_group_name"], r["step_number"], r["mailing_list_name"], r["state"],
                    r["total"], r["delivered"], r["ses_confirmed_delivered"], r["opened"], r["unique_clicks"], r["total_clicks"], r["robot_clicks"],
                    r["clicked_registered"], r["clicked_non_registered"], r["clicked_unclassified"],
                    r["unsubscribed"], r["ses_complaints"], r["hard_bounced"], r["soft_bounced"],
                    r["received_pct"], r["opened_pct"], r["clicks_pct"], r["ctor"], r["bounced_pct"],
                ])
            filename = "email_marketing_campaigns_report.csv"

        payload = base64.b64encode(buf.getvalue().encode("utf-8-sig")).decode("ascii")
        return {"filename": filename, "content_b64": payload}

    @api.model
    def export_monthly_xlsx(self, report_type="launch_emails", filters=None):
        """Generate a client-ready multi-tab .xlsx workbook for Report 1 (Launch Emails) or Report 2 (Campaigns)."""
        return self.env["drip.reporting.excel"].generate_monthly_xlsx(report_type=report_type, filters=filters)
