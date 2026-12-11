import logging
from markupsafe import Markup

from odoo import http, _
from odoo.exceptions import ValidationError
from odoo.http import request

_logger = logging.getLogger(__name__)


class DripLandingPageController(http.Controller):
    """Public landing pages, 1-click Stop Register workflow, and Family Invite form."""

    def _resolve_contact_from_request(self, kwargs):
        cid_raw = kwargs.get("cid")
        tok = kwargs.get("tok")
        if not cid_raw or not tok:
            return request.env["mailing.contact"]
        try:
            cid = int(cid_raw)
        except (TypeError, ValueError):
            return request.env["mailing.contact"]
        contact = request.env["mailing.contact"].sudo().browse(cid).exists()
        if contact and contact._verify_landing_token(tok):
            return contact
        return request.env["mailing.contact"]

    def _render_landing_page(self, page, contact=None, client_param="", extra_ctx=None):
        lang_param = (request.params.get("lang") or "").strip().lower()
        is_spanish = lang_param.startswith("es") or (
            not lang_param and contact and contact.x_studio_aetna_language == "Spanish"
        )
        body_raw = (page.body_html_es if is_spanish and page.body_html_es else page.body_html) or ""
        values = {
            "doctype_html": Markup("<!DOCTYPE html>"),
            "page": page,
            "body_markup": Markup(body_raw),
            "contact": contact,
            "client_param": client_param or "",
            "privacy_policy_url": page.privacy_policy_url or "https://vhealth-teladochealth.com/en/disclaimer",
            "form_values": {
                "primary_first_name": (contact.first_name or contact.x_studio_first_name or contact.name or "") if contact else "",
                "primary_email": (contact.email or "") if contact else "",
                "dependent_first_name": "",
                "dependent_email": "",
                "dependent_phone": "",
                "consent": False,
            },
            "cid": request.params.get("cid") or "",
            "tok": request.params.get("tok") or "",
            "source_url": request.httprequest.url,
            "submitted": False,
            "submission": False,
            "error_message": False,
            "retry_url": request.httprequest.url,
        }
        if extra_ctx:
            values.update(extra_ctx)
        return request.render("pipeline_email_marketing.landing_page_layout", values)

    def _handle_page_request(self, slug=None, page_type=None, **kwargs):
        Page = request.env["drip.landing.page"].sudo()
        client_param = (kwargs.get("client") or "").strip()
        page = Page._find_page(slug=slug, page_type=page_type, client_code=client_param)
        if not page:
            return request.not_found()

        contact = self._resolve_contact_from_request(kwargs)

        if request.httprequest.method == "GET":
            try:
                with request.env.cr.savepoint():
                    page.write({"view_count": (page.view_count or 0) + 1})
            except Exception:
                pass

            if page.page_type == "stop_register" and contact:
                source_url = (kwargs.get("source_url") or request.httprequest.url or "").strip()
                try:
                    sub = page._process_stop_register(contact, source_url=source_url, client_param=client_param)
                    return self._render_landing_page(page, contact=contact, client_param=client_param, extra_ctx={
                        "submitted": True,
                        "submission": sub,
                    })
                except Exception as exc:
                    _logger.exception("Stop register landing trigger failed for contact %s", contact.id)
                    return self._render_landing_page(page, contact=contact, client_param=client_param, extra_ctx={
                        "error_message": str(exc),
                    })

            return self._render_landing_page(page, contact=contact, client_param=client_param)

        # POST handling (Family Invite form)
        if page.page_type == "invite_family":
            source_url = (kwargs.get("source_url") or request.httprequest.referrer or request.httprequest.url or "").strip()
            form_values = {
                "primary_first_name": (kwargs.get("primary_first_name") or "").strip(),
                "primary_email": (kwargs.get("primary_email") or "").strip(),
                "dependent_first_name": (kwargs.get("dependent_first_name") or "").strip(),
                "dependent_email": (kwargs.get("dependent_email") or "").strip(),
                "dependent_phone": (kwargs.get("dependent_phone") or "").strip(),
                "consent": bool(kwargs.get("consent")),
            }
            try:
                sub = page._process_family_invite_submission(
                    form_values,
                    source_url=source_url,
                    client_param=client_param,
                    primary_contact=contact,
                )
                return self._render_landing_page(page, contact=contact, client_param=client_param, extra_ctx={
                    "submitted": True,
                    "submission": sub,
                    "retry_url": source_url or page.public_url,
                })
            except ValidationError as exc:
                return self._render_landing_page(page, contact=contact, client_param=client_param, extra_ctx={
                    "form_values": form_values,
                    "error_message": str(exc),
                })
            except Exception as exc:
                _logger.exception("Family invite submission failed")
                return self._render_landing_page(page, contact=contact, client_param=client_param, extra_ctx={
                    "form_values": form_values,
                    "error_message": _("We could not process your invitation right now. Please try again."),
                })

        return self._render_landing_page(page, contact=contact, client_param=client_param)

    @http.route(["/vhealth", "/vhealth/info"], type="http", auth="public", methods=["GET"])
    def landing_info(self, **kwargs):
        return self._handle_page_request(slug="info", page_type="info", **kwargs)

    @http.route(["/vhealth/invite-family", "/invite-family"], type="http", auth="public", methods=["GET", "POST"])
    def landing_invite_family(self, **kwargs):
        return self._handle_page_request(slug="invite-family", page_type="invite_family", **kwargs)

    @http.route(["/vhealth/stop-register", "/stop-register"], type="http", auth="public", methods=["GET"])
    def landing_stop_register(self, **kwargs):
        return self._handle_page_request(slug="stop-register", page_type="stop_register", **kwargs)

    @http.route("/vhealth/<string:slug>", type="http", auth="public", methods=["GET", "POST"])
    def landing_by_slug(self, slug, **kwargs):
        return self._handle_page_request(slug=slug, **kwargs)
