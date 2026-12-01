import base64
import csv
import io
from datetime import datetime, time, timedelta
from odoo import api, fields, models, _


def _pct(num, den):
    if not den:
        return 0.0
    return round((float(num) / float(den)) * 100.0, 2)


def _delta_pct(curr, prev):
    if not prev:
        return None if not curr else 100.0
    return round(((float(curr) - float(prev)) / float(prev)) * 100.0, 1)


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

    def _build_trace_where(self, filters, date_from=None, date_to=None):
        clauses = ["mt.mass_mailing_id IS NOT NULL"]
        params = []

        if date_from:
            clauses.append("COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date) >= %s")
            params.append(fields.Datetime.to_string(date_from))
        if date_to:
            clauses.append("COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date) <= %s")
            params.append(fields.Datetime.to_string(date_to))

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
            clauses.append("sched.mailing_list_id = %s")
            params.append(int(filters["mailing_list_id"]))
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
        if filters.get("trace_status"):
            clauses.append("mt.trace_status = %s")
            params.append(filters["trace_status"])

        return " AND ".join(clauses), params

    _BASE_JOIN = """
        FROM mailing_trace mt
        JOIN mailing_mailing mm ON mm.id = mt.mass_mailing_id
        LEFT JOIN drip_action_group_schedule sched ON sched.id = mm.drip_action_group_schedule_id
        LEFT JOIN mailing_contact mc ON mc.id = mt.res_id AND mt.model = 'mailing.contact'
    """

    def _query_trace_totals(self, filters, date_from, date_to):
        where_sql, params = self._build_trace_where(filters, date_from, date_to)
        sql = f"""
            SELECT
                COUNT(*)::integer AS total,
                COALESCE(SUM(CASE WHEN mt.trace_status IN ('sent', 'open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS delivered,
                COALESCE(SUM(CASE WHEN mt.open_datetime IS NOT NULL OR mt.trace_status IN ('open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS opened,
                COALESCE(SUM(CASE WHEN mt.links_click_datetime IS NOT NULL THEN 1 ELSE 0 END), 0)::integer AS clicked,
                COALESCE(SUM(CASE WHEN mt.reply_datetime IS NOT NULL OR mt.trace_status = 'reply' THEN 1 ELSE 0 END), 0)::integer AS replied,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'bounce' THEN 1 ELSE 0 END), 0)::integer AS bounced,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'cancel' THEN 1 ELSE 0 END), 0)::integer AS canceled,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'error' THEN 1 ELSE 0 END), 0)::integer AS failed,
                COALESCE(SUM(CASE WHEN mt.open_datetime IS NOT NULL OR mt.links_click_datetime IS NOT NULL OR mt.trace_status IN ('open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS engaged,
                COUNT(DISTINCT CASE WHEN mc.id IS NOT NULL THEN mc.id END)::integer AS unique_contacts,
                COUNT(DISTINCT CASE WHEN mc.x_studio_app_registered = 'Yes' THEN mc.id END)::integer AS registered_contacts
            {self._BASE_JOIN}
            WHERE {where_sql}
        """
        self.env.cr.execute(sql, params)
        row = self.env.cr.dictfetchone() or {}

        # Subscription / Opt-out stats scoped by mailing list & date window
        unsubscribed, new_subscribers = self._query_subscription_counts(filters, date_from, date_to)

        total = row.get("total", 0)
        delivered = row.get("delivered", 0)
        opened = row.get("opened", 0)
        clicked = row.get("clicked", 0)
        bounced = row.get("bounced", 0)
        engaged = row.get("engaged", 0)
        unique_contacts = row.get("unique_contacts", 0)
        registered = row.get("registered_contacts", 0)

        return {
            "total": total,
            "sent": total,
            "delivered": delivered,
            "opened": opened,
            "clicked": clicked,
            "replied": row.get("replied", 0),
            "bounced": bounced,
            "canceled": row.get("canceled", 0),
            "failed": row.get("failed", 0),
            "engaged": engaged,
            "unsubscribed": unsubscribed,
            "new_subscribers": new_subscribers,
            "unique_contacts": unique_contacts,
            "registered_contacts": registered,
            "delivery_rate": _pct(delivered, total),
            "open_rate": _pct(opened, delivered or total),
            "ctr": _pct(clicked, delivered or total),
            "ctor": _pct(clicked, opened),
            "engagement_rate": _pct(engaged, delivered or total),
            "bounce_rate": _pct(bounced, total),
            "unsubscribe_rate": _pct(unsubscribed, delivered or total),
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

        user_ids = list({
            m.user_id.id
            for m in self.env["mailing.mailing"].sudo().search([("user_id", "!=", False)], limit=100)
        })
        users = Users.browse(user_ids)

        return {
            "action_groups": [{"id": ag.id, "name": ag.name} for ag in ActionGroup.search([], order="sequence, name")],
            "schedules": [{"id": s.id, "name": s.name} for s in Schedule.search([], order="create_date desc, id desc", limit=100)],
            "mailing_lists": [{"id": ml.id, "name": ml.name} for ml in MailingList.search([], order="name")],
            "campaigns": [{"id": c.id, "name": c.name} for c in Campaign.search([], order="name")],
            "responsibles": [{"id": u.id, "name": u.name} for u in users],
            "cohorts": cohorts,
            "languages": ["English", "Spanish"],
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
                "total", "delivered", "opened", "clicked", "bounced", "unsubscribed",
                "delivery_rate", "open_rate", "ctr", "ctor", "engagement_rate", "bounce_rate", "conversion_rate",
            )
        }

        where_sql, params = self._build_trace_where(filters, date_from, date_to)

        # Monthly breakdown chart
        self.env.cr.execute(
            f"""
            SELECT
                TO_CHAR(DATE_TRUNC('month', COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date)), 'YYYY-MM') AS month_key,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'sent' AND mt.open_datetime IS NULL THEN 1 ELSE 0 END), 0)::integer AS delivered_only,
                COALESCE(SUM(CASE WHEN mt.open_datetime IS NOT NULL OR mt.trace_status IN ('open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS opened,
                COALESCE(SUM(CASE WHEN mt.links_click_datetime IS NOT NULL THEN 1 ELSE 0 END), 0)::integer AS clicked,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'bounce' THEN 1 ELSE 0 END), 0)::integer AS bounced,
                COALESCE(SUM(CASE WHEN mt.trace_status IN ('cancel', 'error') THEN 1 ELSE 0 END), 0)::integer AS canceled
            {self._BASE_JOIN}
            WHERE {where_sql}
            GROUP BY 1
            ORDER BY 1 ASC
            """,
            params,
        )
        monthly = self.env.cr.dictfetchall()

        # Cohort breakdown
        self.env.cr.execute(
            f"""
            SELECT
                COALESCE(NULLIF(TRIM(mc.x_studio_cohort_group), ''), 'Unspecified') AS cohort,
                COUNT(*)::integer AS total,
                COALESCE(SUM(CASE WHEN mt.trace_status IN ('sent', 'open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS delivered,
                COALESCE(SUM(CASE WHEN mt.open_datetime IS NOT NULL OR mt.trace_status IN ('open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS opened,
                COALESCE(SUM(CASE WHEN mt.links_click_datetime IS NOT NULL THEN 1 ELSE 0 END), 0)::integer AS clicked,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'bounce' THEN 1 ELSE 0 END), 0)::integer AS bounced,
                COUNT(DISTINCT CASE WHEN mc.x_studio_app_registered = 'Yes' THEN mc.id END)::integer AS registered
            {self._BASE_JOIN}
            WHERE {where_sql}
            GROUP BY 1
            ORDER BY total DESC
            """,
            params,
        )
        by_cohort = [
            {
                **r,
                "open_rate": _pct(r["opened"], r["delivered"] or r["total"]),
                "ctr": _pct(r["clicked"], r["delivered"] or r["total"]),
            }
            for r in self.env.cr.dictfetchall()
        ]

        # Language breakdown
        self.env.cr.execute(
            f"""
            SELECT
                COALESCE(NULLIF(TRIM(mc.x_studio_aetna_language), ''), 'English') AS language,
                COUNT(*)::integer AS total,
                COALESCE(SUM(CASE WHEN mt.trace_status IN ('sent', 'open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS delivered,
                COALESCE(SUM(CASE WHEN mt.open_datetime IS NOT NULL OR mt.trace_status IN ('open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS opened,
                COALESCE(SUM(CASE WHEN mt.links_click_datetime IS NOT NULL THEN 1 ELSE 0 END), 0)::integer AS clicked,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'bounce' THEN 1 ELSE 0 END), 0)::integer AS bounced,
                COUNT(DISTINCT CASE WHEN mc.x_studio_app_registered = 'Yes' THEN mc.id END)::integer AS registered
            {self._BASE_JOIN}
            WHERE {where_sql}
            GROUP BY 1
            ORDER BY total DESC
            """,
            params,
        )
        by_language = [
            {
                **r,
                "open_rate": _pct(r["opened"], r["delivered"] or r["total"]),
                "ctr": _pct(r["clicked"], r["delivered"] or r["total"]),
            }
            for r in self.env.cr.dictfetchall()
        ]

        # Top 10 recent mailings
        recent_campaigns = self.get_campaigns_page(filters, offset=0, limit=10)["rows"]

        # Mailings in preparation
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

        # Top 10 Link Trackers
        top_link_trackers = self._query_top_link_trackers(filters, date_from, date_to)

        # Bounce / Failure reasons breakdown
        failure_reasons = self._query_failure_reasons(filters, date_from, date_to, curr)

        # Action Group Step Funnel
        action_group_funnel = self._query_action_group_funnel(filters, date_from, date_to)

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
            "charts": {
                "monthly": monthly,
                "period_compare": {
                    "labels": ["Sent", "Delivered", "Opened", "Clicked", "Bounced", "Unsubscribed"],
                    "current": [curr["total"], curr["delivered"], curr["opened"], curr["clicked"], curr["bounced"], curr["unsubscribed"]],
                    "previous": [prev.get("total", 0), prev.get("delivered", 0), prev.get("opened", 0), prev.get("clicked", 0), prev.get("bounced", 0), prev.get("unsubscribed", 0)],
                },
                "by_cohort": by_cohort,
                "by_language": by_language,
            },
            "tables": {
                "recent_campaigns": recent_campaigns,
                "campaigns_in_preparation": campaigns_in_preparation,
                "top_link_trackers": top_link_trackers,
                "failure_reasons": failure_reasons,
                "action_group_funnel": action_group_funnel,
            },
        }

    def _query_top_link_trackers(self, filters, date_from, date_to):
        Tracker = self.env["link.tracker"].sudo()
        domain = []
        if "mass_mailing_id" in Tracker._fields:
            domain.append(("mass_mailing_id", "!=", False))
            if filters.get("action_group_id"):
                domain.append(("mass_mailing_id.drip_action_group_schedule_id.action_group_id", "=", int(filters["action_group_id"])))
            if filters.get("schedule_id"):
                domain.append(("mass_mailing_id.drip_action_group_schedule_id", "=", int(filters["schedule_id"])))
        if filters.get("campaign_id") and "campaign_id" in Tracker._fields:
            domain.append(("campaign_id", "=", int(filters["campaign_id"])))
        if date_from:
            domain.append(("create_date", ">=", date_from))
        if date_to:
            domain.append(("create_date", "<=", date_to))

        trackers = Tracker.search(domain, order="count desc, id desc", limit=10)
        return [
            {
                "id": lt.id,
                "create_date": fields.Datetime.to_string(lt.create_date) if lt.create_date else "",
                "title": lt.title or lt.url or "",
                "url": lt.url or "",
                "mailing_id": lt.mass_mailing_id.id if ("mass_mailing_id" in lt._fields and lt.mass_mailing_id) else False,
                "mailing_subject": lt.mass_mailing_id.subject if ("mass_mailing_id" in lt._fields and lt.mass_mailing_id) else "",
                "count": int(lt.count or 0),
            }
            for lt in trackers
        ]

    def _query_failure_reasons(self, filters, date_from, date_to, kpis):
        where_sql, params = self._build_trace_where(filters, date_from, date_to)
        self.env.cr.execute(
            f"""
            SELECT
                COALESCE(NULLIF(TRIM(mt.failure_type), ''), mt.trace_status) AS reason_key,
                COUNT(*)::integer AS cnt
            {self._BASE_JOIN}
            WHERE {where_sql}
              AND mt.trace_status IN ('bounce', 'error', 'cancel')
            GROUP BY 1
            ORDER BY cnt DESC
            """,
            params,
        )
        rows = [{"reason": _("Opted Out"), "count": kpis.get("unsubscribed", 0)}]
        label_map = {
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

    @api.model
    def get_campaigns_page(self, filters=None, offset=0, limit=25, search=""):
        filters = dict(filters or {})
        date_from, date_to, _, _ = self._resolve_date_windows(filters)
        where_sql, params = self._build_trace_where(filters, date_from, date_to)
        if search:
            where_sql += " AND mm.subject ILIKE %s"
            params.append(f"%{search.strip()}%")

        self.env.cr.execute(
            f"""
            SELECT COUNT(DISTINCT mm.id)::integer
            {self._BASE_JOIN}
            WHERE {where_sql}
            """,
            params,
        )
        total_count = (self.env.cr.fetchone() or [0])[0]

        self.env.cr.execute(
            f"""
            SELECT
                mm.id,
                mm.subject,
                mm.state,
                COALESCE(mm.sent_date, mm.create_date) AS sent_date,
                sched.id AS schedule_id,
                sched.name AS schedule_name,
                ag.name AS action_group_name,
                COALESCE(mm.drip_step_number, 0)::integer AS step_number,
                sched.mailing_list_id AS mailing_list_id,
                COUNT(*)::integer AS total,
                COALESCE(SUM(CASE WHEN mt.trace_status IN ('sent', 'open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS delivered,
                COALESCE(SUM(CASE WHEN mt.open_datetime IS NOT NULL OR mt.trace_status IN ('open', 'reply') THEN 1 ELSE 0 END), 0)::integer AS opened,
                COALESCE(SUM(CASE WHEN mt.links_click_datetime IS NOT NULL THEN 1 ELSE 0 END), 0)::integer AS clicked,
                COALESCE(SUM(CASE WHEN mt.reply_datetime IS NOT NULL OR mt.trace_status = 'reply' THEN 1 ELSE 0 END), 0)::integer AS replied,
                COALESCE(SUM(CASE WHEN mt.trace_status = 'bounce' THEN 1 ELSE 0 END), 0)::integer AS bounced,
                COALESCE(SUM(CASE WHEN mt.trace_status IN ('cancel', 'error') THEN 1 ELSE 0 END), 0)::integer AS failed
            FROM mailing_trace mt
            JOIN mailing_mailing mm ON mm.id = mt.mass_mailing_id
            LEFT JOIN drip_action_group_schedule sched ON sched.id = mm.drip_action_group_schedule_id
            LEFT JOIN drip_action_group ag ON ag.id = sched.action_group_id
            LEFT JOIN mailing_contact mc ON mc.id = mt.res_id AND mt.model = 'mailing.contact'
            WHERE {where_sql}
            GROUP BY mm.id, sched.id, sched.name, ag.name, sched.mailing_list_id
            ORDER BY COALESCE(mm.sent_date, mm.create_date) DESC, mm.id DESC
            LIMIT %s OFFSET %s
            """,
            params + [int(limit), int(offset)],
        )
        list_ids = []
        raw_rows = self.env.cr.dictfetchall()
        for r in raw_rows:
            if r.get("mailing_list_id"):
                list_ids.append(r["mailing_list_id"])
        list_map = {
            ml.id: ml.name
            for ml in self.env["mailing.list"].sudo().browse(list(set(list_ids)))
        }

        rows = []
        for r in raw_rows:
            tot = r["total"]
            deliv = r["delivered"]
            rows.append({
                "id": r["id"],
                "subject": r["subject"] or "",
                "state": r["state"] or "",
                "sent_date": fields.Datetime.to_string(r["sent_date"]) if r["sent_date"] else "",
                "schedule_id": r["schedule_id"] or False,
                "schedule_name": r["schedule_name"] or "",
                "action_group_name": r["action_group_name"] or "",
                "step_number": r["step_number"],
                "mailing_list_name": list_map.get(r["mailing_list_id"], ""),
                "total": tot,
                "delivered": deliv,
                "opened": r["opened"],
                "clicked": r["clicked"],
                "replied": r["replied"],
                "bounced": r["bounced"],
                "failed": r["failed"],
                "received_pct": _pct(deliv, tot),
                "opened_pct": _pct(r["opened"], deliv or tot),
                "clicks_pct": _pct(r["clicked"], deliv or tot),
                "replied_pct": _pct(r["replied"], deliv or tot),
                "bounced_pct": _pct(r["bounced"], tot),
            })
        return {"rows": rows, "total": total_count}

    @api.model
    def get_recipients_page(self, filters=None, offset=0, limit=50, search=""):
        filters = dict(filters or {})
        date_from, date_to, _, _ = self._resolve_date_windows(filters)
        where_sql, params = self._build_trace_where(filters, date_from, date_to)
        if search:
            where_sql += " AND (mt.email ILIKE %s OR mc.name ILIKE %s OR mm.subject ILIKE %s)"
            pattern = f"%{search.strip()}%"
            params.extend([pattern, pattern, pattern])

        self.env.cr.execute(
            f"""
            SELECT COUNT(*)::integer
            {self._BASE_JOIN}
            WHERE {where_sql}
            """,
            params,
        )
        total_count = (self.env.cr.fetchone() or [0])[0]

        self.env.cr.execute(
            f"""
            SELECT
                mt.id,
                mc.id AS contact_id,
                COALESCE(mc.name, mt.email) AS contact_name,
                mt.email,
                mm.id AS mailing_id,
                mm.subject AS campaign_subject,
                COALESCE(NULLIF(TRIM(mc.x_studio_cohort_group), ''), 'Unspecified') AS cohort_group,
                COALESCE(NULLIF(TRIM(mc.x_studio_aetna_language), ''), 'English') AS language,
                COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date) AS sent_datetime,
                mt.open_datetime,
                mt.links_click_datetime,
                mt.reply_datetime,
                mt.trace_status,
                mt.failure_reason,
                COALESCE(mc.x_studio_app_registered, 'Not Selected') AS app_registered
            {self._BASE_JOIN}
            WHERE {where_sql}
            ORDER BY COALESCE(mt.sent_datetime, mm.sent_date, mt.create_date) DESC, mt.id DESC
            LIMIT %s OFFSET %s
            """,
            params + [int(limit), int(offset)],
        )
        rows = []
        for r in self.env.cr.dictfetchall():
            rows.append({
                "id": r["id"],
                "contact_id": r["contact_id"] or False,
                "contact_name": r["contact_name"] or "",
                "email": r["email"] or "",
                "mailing_id": r["mailing_id"],
                "campaign_subject": r["campaign_subject"] or "",
                "cohort_group": r["cohort_group"],
                "language": r["language"],
                "sent_datetime": fields.Datetime.to_string(r["sent_datetime"]) if r["sent_datetime"] else "",
                "open_datetime": fields.Datetime.to_string(r["open_datetime"]) if r["open_datetime"] else "",
                "links_click_datetime": fields.Datetime.to_string(r["links_click_datetime"]) if r["links_click_datetime"] else "",
                "reply_datetime": fields.Datetime.to_string(r["reply_datetime"]) if r["reply_datetime"] else "",
                "trace_status": r["trace_status"] or "",
                "failure_reason": (r["failure_reason"] or "")[:120],
                "app_registered": r["app_registered"] or "Not Selected",
            })
        return {"rows": rows, "total": total_count}

    @api.model
    def export_report_csv(self, filters=None, section="campaigns", search=""):
        buf = io.StringIO()
        writer = csv.writer(buf)

        if section == "recipients":
            data = self.get_recipients_page(filters, offset=0, limit=5000, search=search)["rows"]
            writer.writerow([
                "Contact Name", "Email", "Mailing Subject", "Cohort", "Language",
                "Sent Date", "Open Date", "Click Date", "Status", "App Registered", "Failure Reason",
            ])
            for r in data:
                writer.writerow([
                    r["contact_name"], r["email"], r["campaign_subject"], r["cohort_group"], r["language"],
                    r["sent_datetime"], r["open_datetime"], r["links_click_datetime"], r["trace_status"],
                    r["app_registered"], r["failure_reason"],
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
                "Sent Date", "Subject", "Action Group", "Step #", "Mailing List", "Status",
                "Total", "Delivered", "Opened", "Clicked", "Replied", "Bounced",
                "Delivered %", "Opened %", "Click %", "Bounce %",
            ])
            for r in data:
                writer.writerow([
                    r["sent_date"], r["subject"], r["action_group_name"], r["step_number"], r["mailing_list_name"],
                    r["state"], r["total"], r["delivered"], r["opened"], r["clicked"], r["replied"], r["bounced"],
                    r["received_pct"], r["opened_pct"], r["clicks_pct"], r["bounced_pct"],
                ])
            filename = "email_marketing_campaigns_report.csv"

        payload = base64.b64encode(buf.getvalue().encode("utf-8-sig")).decode("ascii")
        return {"filename": filename, "content_b64": payload}
