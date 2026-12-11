import base64
import hmac
import json
import logging
import re
from urllib.parse import urlparse

import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding

from odoo import http
from odoo.http import request

from ..models.config_utils import get_config_param
from ..models.ses_webhook import (
    SES_PARAM_TOKEN,
    SES_PARAM_VERIFY_SIG,
    _bool_param,
)

_logger = logging.getLogger(__name__)
_SNS_HOST_RE = re.compile(r"^sns\.[a-z0-9-]+\.amazonaws\.com(\.cn)?$")
_CERT_CACHE = {}


def _build_sns_canonical_string(payload):
    msg_type = payload.get("Type")
    if msg_type == "Notification":
        keys = ("Message", "MessageId", "Subject", "Timestamp", "TopicArn", "Type")
    elif msg_type in ("SubscriptionConfirmation", "UnsubscribeConfirmation"):
        keys = ("Message", "MessageId", "SubscribeURL", "Timestamp", "Token", "TopicArn", "Type")
    else:
        return ""
    parts = []
    for k in keys:
        if k in payload and payload[k] is not None:
            parts.append(f"{k}\n{payload[k]}\n")
    return "".join(parts)


def _fetch_sns_certificate(cert_url):
    parsed = urlparse((cert_url or "").strip())
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not _SNS_HOST_RE.match(parsed.hostname)
        or not parsed.path.endswith(".pem")
    ):
        raise ValueError(f"Untrusted AWS SNS SigningCertURL: {cert_url}")
    if cert_url in _CERT_CACHE:
        return _CERT_CACHE[cert_url]
    resp = requests.get(cert_url, timeout=10)
    resp.raise_for_status()
    cert = x509.load_pem_x509_certificate(resp.content)
    _CERT_CACHE[cert_url] = cert
    return cert


def verify_sns_signature(payload, cert_fetcher=None):
    """Verify AWS SNS X.509 RSA signature (SignatureVersion 1=SHA1, 2=SHA256)."""
    cert_url = payload.get("SigningCertURL") or ""
    sig_b64 = payload.get("Signature") or ""
    if not cert_url or not sig_b64:
        return False
    canonical = _build_sns_canonical_string(payload)
    if not canonical:
        return False
    fetcher = cert_fetcher or _fetch_sns_certificate
    cert = fetcher(cert_url)
    sig_version = str(payload.get("SignatureVersion") or "1")
    hash_alg = hashes.SHA256() if sig_version == "2" else hashes.SHA1()
    cert.public_key().verify(
        base64.b64decode(sig_b64),
        canonical.encode("utf-8"),
        padding.PKCS1v15(),
        hash_alg,
    )
    return True


class AwsSesSnsController(http.Controller):
    """Receives AWS SNS HTTPS webhooks for SES Delivery, Bounce, Complaint & Reject events."""

    @http.route(
        "/pipeline_email_marketing/aws_ses/sns",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
    )
    def receive_aws_ses_sns(self, **kwargs):
        env = request.env
        expected_token = (get_config_param(env, SES_PARAM_TOKEN) or "").strip()
        if expected_token:
            provided = (
                kwargs.get("token")
                or request.httprequest.headers.get("X-SES-Webhook-Token")
                or ""
            ).strip()
            if not provided or not hmac.compare_digest(provided, expected_token):
                return request.make_json_response({"error": "Invalid webhook token"}, status=403)

        raw_body = request.httprequest.get_data(as_text=True) or ""
        try:
            payload = json.loads(raw_body)
        except ValueError:
            return request.make_json_response({"error": "Invalid JSON body"}, status=400)

        if _bool_param(env, SES_PARAM_VERIFY_SIG, default=True):
            try:
                if not verify_sns_signature(payload):
                    return request.make_json_response({"error": "Missing or invalid SNS signature"}, status=403)
            except Exception as exc:
                _logger.warning("AWS SNS signature verification failed: %s", exc)
                return request.make_json_response({"error": "Signature verification failed"}, status=403)

        try:
            res = env["drip.ses.event.log"].sudo().process_sns_envelope(payload)
        except ValueError as exc:
            return request.make_json_response({"error": str(exc)}, status=400)

        status_code = 403 if res.get("status") == "forbidden" else 200
        return request.make_json_response(res, status=status_code)
