import json
import logging
import secrets
from datetime import datetime, timedelta, timezone

import requests

from odoo import api, fields, models, tools, _
from odoo.exceptions import UserError
from .config_utils import get_config_param, set_config_param

_logger = logging.getLogger(__name__)

SES_PARAM_CONF_SET = "pipeline_email_marketing.ses_configuration_set"
SES_PARAM_TOPIC_ARN = "pipeline_email_marketing.ses_allowed_topic_arn"
SES_PARAM_TOKEN = "pipeline_email_marketing.ses_webhook_token"
SES_PARAM_VERIFY_SIG = "pipeline_email_marketing.ses_verify_signature"
SES_PARAM_AUTO_CONFIRM = "pipeline_email_marketing.ses_auto_confirm_subscription"
SES_PARAM_BLACKLIST_HARD = "pipeline_email_marketing.ses_auto_blacklist_hard_bounce"
SES_PARAM_OPTOUT_COMPLAINT = "pipeline_email_marketing.ses_auto_optout_complaint"


def _parse_iso_dt(raw_val):
    if not raw_val or not isinstance(raw_val, str):
        return False
    val = raw_val.strip()
    if val.endswith("Z"):
        val = val[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(val)
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return fields.Datetime.to_string(dt)
    except ValueError:
        return False


def _bool_param(env, key, default=True):
    raw = get_config_param(env, key, default=None)
    if raw is None or raw == "":
        return default
    return str(raw).strip().lower() not in ("0", "false", "no", "off")


class MailingTraceSES(models.Model):
    _inherit = "mailing.trace"

    ses_message_id = fields.Char(string="AWS SES Message ID", index="btree_not_null", copy=False)
    ses_delivery_status = fields.Selection(
        [
            ("accepted", "Accepted by SES"),
            ("delivered", "Delivered (SES Confirmed)"),
            ("hard_bounce", "Hard Bounce (Permanent)"),
            ("soft_bounce", "Soft Bounce (Transient)"),
            ("complaint", "Spam Complaint"),
            ("rejected", "Rejected by SES"),
            ("rendering_failure", "Rendering Failure"),
        ],
        string="SES Delivery Status",
        index="btree_not_null",
        copy=False,
    )
    ses_delivered_at = fields.Datetime(string="SES Delivered At", copy=False)
    ses_bounce_type = fields.Char(string="SES Bounce Type", copy=False)
    ses_bounce_subtype = fields.Char(string="SES Bounce Sub-Type", copy=False)
    ses_diagnostic_code = fields.Text(string="SES SMTP Diagnostic", copy=False)
    ses_complaint_at = fields.Datetime(string="SES Complaint At", copy=False)
    ses_complaint_type = fields.Char(string="SES Complaint Feedback Type", copy=False)
    ses_event_ids = fields.One2many("drip.ses.event.log", "mailing_trace_id", string="SES Webhook Events")


class MailMailSES(models.Model):
    _inherit = "mail.mail"

    def _prepare_outgoing_list(self, mail_server=False, doc_to_followers=None):
        email_list = super()._prepare_outgoing_list(mail_server=mail_server, doc_to_followers=doc_to_followers)
        if not self.mailing_id:
            return email_list
        conf_set = (get_config_param(self.env, SES_PARAM_CONF_SET) or "").strip()
        trace_id = self.mailing_trace_ids[0].id if self.mailing_trace_ids else False
        for email_values in email_list:
            headers = email_values.setdefault("headers", {})
            headers["X-Odoo-Mailing-ID"] = str(self.mailing_id.id)
            if trace_id:
                headers["X-Odoo-Trace-ID"] = str(trace_id)
            if conf_set:
                headers.setdefault("X-SES-CONFIGURATION-SET", conf_set)
        return email_list


class DripSesEventLog(models.Model):
    _name = "drip.ses.event.log"
    _description = "AWS SES SNS Event Log"
    _order = "event_timestamp desc, id desc"

    sns_message_id = fields.Char(string="SNS Message ID", required=True, index=True)
    event_type = fields.Selection(
        [
            ("Delivery", "Delivery"),
            ("Bounce", "Bounce"),
            ("Complaint", "Complaint"),
            ("Reject", "Reject"),
            ("Send", "Send"),
            ("Rendering Failure", "Rendering Failure"),
            ("Open", "SES Open"),
            ("Click", "SES Click"),
            ("SubscriptionConfirmation", "SNS Subscription Confirmation"),
            ("Other", "Other"),
        ],
        string="Event Type",
        required=True,
        index=True,
    )
    event_timestamp = fields.Datetime(string="Event Time (UTC)", default=fields.Datetime.now, index=True)
    ses_message_id = fields.Char(string="SES Message ID", index="btree_not_null")
    recipient_email = fields.Char(string="Recipient Email", index="btree_not_null")
    mailing_trace_id = fields.Many2one("mailing.trace", string="Mailing Trace", ondelete="set null", index=True)
    mailing_id = fields.Many2one("mailing.mailing", related="mailing_trace_id.mass_mailing_id", store=True, readonly=True)
    bounce_type = fields.Char(string="Bounce Type")
    bounce_subtype = fields.Char(string="Bounce Sub-Type")
    complaint_feedback_type = fields.Char(string="Complaint Type")
    smtp_response = fields.Char(string="SMTP Response")
    diagnostic_code = fields.Text(string="Diagnostic Details")
    topic_arn = fields.Char(string="SNS Topic ARN")
    processing_status = fields.Selection(
        [
            ("processed", "Processed"),
            ("unmatched", "Trace Not Found"),
            ("ignored", "Ignored"),
            ("duplicate", "Duplicate"),
        ],
        string="Status",
        default="processed",
        index=True,
    )
    raw_payload = fields.Text(string="Raw JSON Payload")

    @api.model
    def _extract_headers_map(self, mail_obj):
        out = {}
        for h in mail_obj.get("headers") or []:
            if isinstance(h, dict) and h.get("name"):
                out[str(h["name"]).strip().lower()] = str(h.get("value") or "").strip()
        common = mail_obj.get("commonHeaders") or {}
        if common.get("messageId") and "message-id" not in out:
            out["message-id"] = str(common["messageId"]).strip()
        if common.get("subject") and "subject" not in out:
            out["subject"] = str(common["subject"]).strip()
        return out

    @api.model
    def _find_matching_trace(self, mail_obj, recipient_email):
        Trace = self.env["mailing.trace"].sudo()
        headers = self._extract_headers_map(mail_obj)
        norm_email = (tools.email_normalize(recipient_email, strict=False) or recipient_email or "").strip().lower()
        ses_msg_id = (mail_obj.get("messageId") or "").strip()

        # 1. Exact header correlation injected on outgoing mass_mailing emails
        raw_trace_id = headers.get("x-odoo-trace-id", "")
        if raw_trace_id.isdigit():
            trace = Trace.browse(int(raw_trace_id)).exists()
            if trace and (not norm_email or not trace.email or trace.email.strip().lower() == norm_email):
                return trace

        # 2. Match by stored SES Message ID or RFC Message-ID
        if ses_msg_id:
            dom = [("ses_message_id", "=", ses_msg_id)]
            if norm_email:
                dom.append(("email", "=ilike", norm_email))
            trace = Trace.search(dom, order="id desc", limit=1)
            if trace:
                return trace

        rfc_msg_id = headers.get("message-id")
        if rfc_msg_id:
            dom = [("message_id", "=", rfc_msg_id)]
            if norm_email:
                dom.append(("email", "=ilike", norm_email))
            trace = Trace.search(dom, order="id desc", limit=1)
            if trace:
                return trace

        # 3. Match by X-Odoo-Mailing-ID + recipient email
        raw_mailing_id = headers.get("x-odoo-mailing-id", "")
        if raw_mailing_id.isdigit() and norm_email:
            trace = Trace.search(
                [("mass_mailing_id", "=", int(raw_mailing_id)), ("email", "=ilike", norm_email)],
                order="id desc",
                limit=1,
            )
            if trace:
                return trace

        # 4. Fallback: latest trace for recipient sent near mail.timestamp
        if norm_email:
            mail_ts = _parse_iso_dt(mail_obj.get("timestamp"))
            dom = [("email", "=ilike", norm_email), ("mass_mailing_id", "!=", False)]
            if mail_ts:
                ref_dt = fields.Datetime.from_string(mail_ts)
                dom.append(("create_date", ">=", fields.Datetime.to_string(ref_dt - timedelta(days=7))))
                dom.append(("create_date", "<=", fields.Datetime.to_string(ref_dt + timedelta(hours=2))))
            candidates = Trace.search(dom, order="sent_datetime desc, id desc", limit=10)
            if candidates:
                subj = headers.get("subject", "").strip().lower()
                if subj:
                    exact_subj = candidates.filtered(lambda t: (t.mass_mailing_id.subject or "").strip().lower() == subj)
                    if exact_subj:
                        return exact_subj[0]
                return candidates[0]

        return Trace.browse()

    @api.model
    def _ensure_blacklisted(self, email):
        norm = (tools.email_normalize(email, strict=False) or email or "").strip().lower()
        if not norm:
            return
        Blacklist = self.env["mail.blacklist"].sudo().with_context(active_test=False)
        existing = Blacklist.search([("email", "=ilike", norm)], limit=1)
        if existing:
            if not existing.active:
                existing.write({"active": True})
        else:
            Blacklist.create({"email": norm})

    @api.model
    def _opt_out_contact_email(self, email, event_dt=False):
        norm = (tools.email_normalize(email, strict=False) or email or "").strip().lower()
        if not norm:
            return
        contacts = self.env["mailing.contact"].sudo().search([("email", "=ilike", norm)])
        if contacts:
            subs = self.env["mailing.subscription"].sudo().search([
                ("contact_id", "in", contacts.ids),
                ("opt_out", "=", False),
            ])
            if subs:
                vals = {"opt_out": True}
                if event_dt:
                    vals["opt_out_datetime"] = event_dt
                subs.write(vals)

    @api.model
    def _is_topic_allowed(self, topic_arn):
        allowed_raw = (get_config_param(self.env, SES_PARAM_TOPIC_ARN) or "").strip()
        if not allowed_raw:
            return True
        allowed = {t.strip() for t in allowed_raw.split(",") if t.strip()}
        return (topic_arn or "").strip() in allowed

    @api.model
    def process_sns_envelope(self, envelope):
        """Process an SNS SubscriptionConfirmation or SES Notification JSON payload."""
        if not isinstance(envelope, dict):
            raise ValueError("SNS payload must be a JSON object.")

        sns_type = (envelope.get("Type") or "").strip()
        sns_msg_id = (envelope.get("MessageId") or "").strip() or f"manual-{fields.Datetime.now()}"
        topic_arn = (envelope.get("TopicArn") or "").strip()

        if not self._is_topic_allowed(topic_arn):
            _logger.warning("Rejected AWS SES SNS notification for disallowed TopicArn=%s", topic_arn)
            return {"status": "forbidden", "reason": "TopicArn not in allowlist"}

        if sns_type == "SubscriptionConfirmation":
            sub_url = (envelope.get("SubscribeURL") or "").strip()
            confirmed = False
            if sub_url and _bool_param(self.env, SES_PARAM_AUTO_CONFIRM, default=True):
                try:
                    resp = requests.get(sub_url, timeout=15)
                    confirmed = 200 <= resp.status_code < 300
                except Exception as exc:
                    _logger.warning("Failed to auto-confirm AWS SNS SubscriptionURL: %s", exc)
            self.sudo().create({
                "sns_message_id": sns_msg_id,
                "event_type": "SubscriptionConfirmation",
                "event_timestamp": _parse_iso_dt(envelope.get("Timestamp")) or fields.Datetime.now(),
                "topic_arn": topic_arn,
                "diagnostic_code": f"Auto-confirmed={confirmed}; SubscribeURL={sub_url}",
                "processing_status": "processed" if confirmed else "ignored",
                "raw_payload": json.dumps(envelope, indent=2)[:20000],
            })
            return {"status": "subscription_confirmed" if confirmed else "subscription_logged"}

        if sns_type == "UnsubscribeConfirmation":
            return {"status": "ignored"}

        raw_msg = envelope.get("Message")
        if isinstance(raw_msg, str):
            try:
                ses_msg = json.loads(raw_msg)
            except ValueError:
                _logger.warning("Non-JSON SNS Message received for MessageId=%s", sns_msg_id)
                return {"status": "ignored", "reason": "non-json-message"}
        elif isinstance(raw_msg, dict):
            ses_msg = raw_msg
        else:
            ses_msg = envelope

        event_type = (ses_msg.get("eventType") or ses_msg.get("notificationType") or "Other").strip()
        mail_obj = ses_msg.get("mail") or {}
        ses_msg_id = (mail_obj.get("messageId") or "").strip()
        event_dt = (
            _parse_iso_dt((ses_msg.get("delivery") or {}).get("timestamp"))
            or _parse_iso_dt((ses_msg.get("bounce") or {}).get("timestamp"))
            or _parse_iso_dt((ses_msg.get("complaint") or {}).get("timestamp"))
            or _parse_iso_dt(mail_obj.get("timestamp"))
            or _parse_iso_dt(envelope.get("Timestamp"))
            or fields.Datetime.now()
        )
        raw_text = json.dumps(ses_msg, indent=2)[:20000]

        records_to_process = []
        if event_type == "Bounce":
            bounce = ses_msg.get("bounce") or {}
            btype = (bounce.get("bounceType") or "").strip()
            bsubtype = (bounce.get("bounceSubType") or "").strip()
            for r in bounce.get("bouncedRecipients") or []:
                records_to_process.append({
                    "email": r.get("emailAddress") or "",
                    "bounce_type": btype,
                    "bounce_subtype": bsubtype,
                    "diagnostic_code": r.get("diagnosticCode") or r.get("status") or "",
                    "smtp_response": r.get("status") or "",
                })
            if not records_to_process:
                for addr in mail_obj.get("destination") or [""]:
                    records_to_process.append({
                        "email": addr, "bounce_type": btype, "bounce_subtype": bsubtype,
                        "diagnostic_code": "", "smtp_response": "",
                    })
        elif event_type == "Complaint":
            comp = ses_msg.get("complaint") or {}
            ctype = (comp.get("complaintFeedbackType") or "abuse").strip()
            for r in comp.get("complainedRecipients") or []:
                records_to_process.append({
                    "email": r.get("emailAddress") or "",
                    "complaint_feedback_type": ctype,
                    "diagnostic_code": f"Complaint ({ctype})",
                })
            if not records_to_process:
                for addr in mail_obj.get("destination") or [""]:
                    records_to_process.append({
                        "email": addr, "complaint_feedback_type": ctype,
                        "diagnostic_code": f"Complaint ({ctype})",
                    })
        elif event_type == "Delivery":
            deliv = ses_msg.get("delivery") or {}
            smtp_resp = (deliv.get("smtpResponse") or "").strip()
            for addr in (deliv.get("recipients") or mail_obj.get("destination") or [""]):
                records_to_process.append({
                    "email": addr,
                    "smtp_response": smtp_resp[:250],
                    "diagnostic_code": smtp_resp,
                })
        else:
            detail = (ses_msg.get("reject") or {}).get("reason") or (ses_msg.get("failure") or {}).get("errorMessage") or ""
            for addr in mail_obj.get("destination") or [""]:
                records_to_process.append({"email": addr, "diagnostic_code": detail})

        created_count = 0
        matched_count = 0
        for item in records_to_process:
            email = (tools.email_normalize(item.get("email"), strict=False) or item.get("email") or "").strip().lower()
            existing_log = self.sudo().search([
                ("sns_message_id", "=", sns_msg_id),
                ("event_type", "=", event_type if event_type in dict(self._fields["event_type"].selection) else "Other"),
                ("recipient_email", "=", email or False),
            ], limit=1)
            if existing_log:
                continue

            trace = self._find_matching_trace(mail_obj, email)
            if trace:
                matched_count += 1
                self._apply_event_to_trace(trace, event_type, ses_msg_id, email, event_dt, item)

            valid_type = event_type if event_type in dict(self._fields["event_type"].selection) else "Other"
            self.sudo().create({
                "sns_message_id": sns_msg_id,
                "event_type": valid_type,
                "event_timestamp": event_dt,
                "ses_message_id": ses_msg_id,
                "recipient_email": email,
                "mailing_trace_id": trace.id if trace else False,
                "bounce_type": item.get("bounce_type") or False,
                "bounce_subtype": item.get("bounce_subtype") or False,
                "complaint_feedback_type": item.get("complaint_feedback_type") or False,
                "smtp_response": (item.get("smtp_response") or "")[:250] or False,
                "diagnostic_code": item.get("diagnostic_code") or False,
                "topic_arn": topic_arn,
                "processing_status": "processed" if trace else "unmatched",
                "raw_payload": raw_text,
            })
            created_count += 1

        return {"status": "ok", "events_logged": created_count, "traces_updated": matched_count}

    @api.model
    def _apply_event_to_trace(self, trace, event_type, ses_msg_id, email, event_dt, item):
        base_vals = {}
        if ses_msg_id and not trace.ses_message_id:
            base_vals["ses_message_id"] = ses_msg_id

        if event_type == "Send":
            if not trace.ses_delivery_status:
                base_vals["ses_delivery_status"] = "accepted"
            if base_vals:
                trace.write(base_vals)
            return

        if event_type == "Delivery":
            if trace.ses_delivery_status not in ("hard_bounce", "soft_bounce", "complaint"):
                base_vals["ses_delivery_status"] = "delivered"
            base_vals["ses_delivered_at"] = event_dt
            if trace.trace_status in ("outgoing", "process", "pending"):
                base_vals["trace_status"] = "sent"
                base_vals["sent_datetime"] = event_dt
                base_vals["failure_reason"] = False
                base_vals["failure_type"] = False
            trace.write(base_vals)
            return

        if event_type == "Bounce":
            btype = (item.get("bounce_type") or "").strip()
            bsubtype = (item.get("bounce_subtype") or "").strip()
            diag = (item.get("diagnostic_code") or item.get("smtp_response") or bsubtype or btype or "AWS SES Bounce").strip()
            is_hard = btype.lower() == "permanent"
            trace.set_bounced(
                failure_reason=diag,
                failure_type="mail_bl" if is_hard else "mail_bounce",
            )
            base_vals.update({
                "ses_delivery_status": "hard_bounce" if is_hard else "soft_bounce",
                "ses_bounce_type": btype or False,
                "ses_bounce_subtype": bsubtype or False,
                "ses_diagnostic_code": diag,
            })
            trace.write(base_vals)
            if is_hard and email and _bool_param(self.env, SES_PARAM_BLACKLIST_HARD, default=True):
                self._ensure_blacklisted(email)
            return

        if event_type == "Complaint":
            ctype = (item.get("complaint_feedback_type") or "abuse").strip()
            base_vals.update({
                "ses_delivery_status": "complaint",
                "ses_complaint_at": event_dt,
                "ses_complaint_type": ctype,
                "failure_type": "mail_spam",
                "failure_reason": f"AWS SES Spam Complaint ({ctype})",
            })
            trace.write(base_vals)
            if email and _bool_param(self.env, SES_PARAM_OPTOUT_COMPLAINT, default=True):
                self._opt_out_contact_email(email, event_dt=event_dt)
                self._ensure_blacklisted(email)
            return

        if event_type == "Open":
            trace.set_opened()
            if base_vals:
                trace.write(base_vals)
            return

        if event_type == "Click":
            trace.set_clicked()
            if base_vals:
                trace.write(base_vals)
            return

        if event_type in ("Reject", "Rendering Failure"):
            reason = item.get("diagnostic_code") or f"AWS SES {event_type}"
            trace.set_failed(failure_reason=reason, failure_type="mail_smtp")
            base_vals.update({
                "ses_delivery_status": "rejected" if event_type == "Reject" else "rendering_failure",
                "ses_diagnostic_code": reason,
            })
            trace.write(base_vals)
            return

        if base_vals:
            trace.write(base_vals)


class DripSesSettingsWizard(models.TransientModel):
    _name = "drip.ses.settings.wizard"
    _description = "AWS SES SNS Webhook Settings"

    webhook_url = fields.Char(string="SNS Webhook Endpoint URL", readonly=True)
    ses_configuration_set = fields.Char(
        string="AWS SES Configuration Set Name",
        help="Optional Configuration Set attached via X-SES-CONFIGURATION-SET header on outgoing mass emails.",
    )
    ses_allowed_topic_arn = fields.Char(
        string="Allowed SNS Topic ARN(s)",
        help="Optional comma-separated AWS SNS Topic ARN allowlist for extra security.",
    )
    ses_webhook_token = fields.Char(
        string="Optional Webhook Secret Token",
        help="If set, append ?token=<value> to your SNS HTTPS endpoint URL.",
    )
    ses_verify_signature = fields.Boolean(string="Verify AWS SNS Cryptographic Signature", default=True)
    ses_auto_confirm_subscription = fields.Boolean(string="Auto-Confirm SNS Subscriptions", default=True)
    ses_auto_blacklist_hard_bounce = fields.Boolean(string="Auto-Blacklist Permanent Hard Bounces", default=True)
    ses_auto_optout_complaint = fields.Boolean(string="Auto-Opt-Out & Blacklist Spam Complaints", default=True)

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        base_url = (get_config_param(self.env, "web.base.url") or "").strip().rstrip("/")
        token = (get_config_param(self.env, SES_PARAM_TOKEN) or "").strip()
        endpoint = f"{base_url}/pipeline_email_marketing/aws_ses/sns" if base_url else "/pipeline_email_marketing/aws_ses/sns"
        if token:
            endpoint = f"{endpoint}?token={token}"
        vals.update({
            "webhook_url": endpoint,
            "ses_configuration_set": get_config_param(self.env, SES_PARAM_CONF_SET) or "",
            "ses_allowed_topic_arn": get_config_param(self.env, SES_PARAM_TOPIC_ARN) or "",
            "ses_webhook_token": token,
            "ses_verify_signature": _bool_param(self.env, SES_PARAM_VERIFY_SIG, default=True),
            "ses_auto_confirm_subscription": _bool_param(self.env, SES_PARAM_AUTO_CONFIRM, default=True),
            "ses_auto_blacklist_hard_bounce": _bool_param(self.env, SES_PARAM_BLACKLIST_HARD, default=True),
            "ses_auto_optout_complaint": _bool_param(self.env, SES_PARAM_OPTOUT_COMPLAINT, default=True),
        })
        return vals

    def action_generate_token(self):
        self.ensure_one()
        self.ses_webhook_token = secrets.token_urlsafe(24)
        base_url = (get_config_param(self.env, "web.base.url") or "").strip().rstrip("/")
        endpoint = f"{base_url}/pipeline_email_marketing/aws_ses/sns" if base_url else "/pipeline_email_marketing/aws_ses/sns"
        self.webhook_url = f"{endpoint}?token={self.ses_webhook_token}"
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_save_settings(self):
        self.ensure_one()
        set_config_param(self.env, SES_PARAM_CONF_SET, (self.ses_configuration_set or "").strip())
        set_config_param(self.env, SES_PARAM_TOPIC_ARN, (self.ses_allowed_topic_arn or "").strip())
        set_config_param(self.env, SES_PARAM_TOKEN, (self.ses_webhook_token or "").strip())
        set_config_param(self.env, SES_PARAM_VERIFY_SIG, "True" if self.ses_verify_signature else "False")
        set_config_param(self.env, SES_PARAM_AUTO_CONFIRM, "True" if self.ses_auto_confirm_subscription else "False")
        set_config_param(self.env, SES_PARAM_BLACKLIST_HARD, "True" if self.ses_auto_blacklist_hard_bounce else "False")
        set_config_param(self.env, SES_PARAM_OPTOUT_COMPLAINT, "True" if self.ses_auto_optout_complaint else "False")
        return {"type": "ir.actions.act_window_close"}
