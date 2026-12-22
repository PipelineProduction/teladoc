import logging
import os
import re
import urllib.parse
from odoo import fields, models, _
from .action_group import REPORT_CATEGORY_SELECTION
from .config_utils import get_config_param
from .mailing_contact import normalize_aetna_language

_logger = logging.getLogger(__name__)

STATIC_EMAIL_IMG_BASE = "/pipeline_email_marketing/static/src/img/email"
LEGACY_STATIC_IMG_BASE = "/vhealth_email_marketing/static/src/img/email"

BUNDLED_IMAGE_FILENAME_MAP = {
    "aetna_logo_24 (2).png": "Aetna_logo_24.png",
    "aetna_logo_24 (1).png": "Aetna_logo_24.png",
    "aetna_logo_24.png": "Aetna_logo_24.png",
    "vhealth-email-head_launch-01_es-v3.jpg": "vhealth-email-head_launch-01_es-v3.jpg",
    "vhealth-email-head_launch-01_en-v3.jpg": "vhealth-email-head_launch-01_en-v3.jpg",
    "vhealth-email-head_launch-02_en-v3.jpg": "vhealth-email-head_launch-02_en-v3.jpg",
    "vhealth-email-head_launch-02_es-v3.jpg": "vhealth-email-head_launch-02_es-v3.jpg",
    "vhealth-email-head_launch-03_en-v3.jpg": "vhealth-email-head_launch-03_en-v3.jpg",
    "vhealth-email-head_launch-04_en-v3.jpg": "vhealth-email-head_launch-04_en-v3.jpg",
    "vhealth-email-head_launch-04_es-v3.jpg": "vhealth-email-head_launch-04_es-v3.jpg",
    "instructions-1_es-v3.png": "instructions-1_es-v3.png",
    "instructions-2_es (1).png": "instructions-2_es.png",
    "instructions-2_es.png": "instructions-2_es.png",
    "instructions-1_en.png": "instructions-1_en.png",
    "instructions-2_en (1).png": "instructions-2_en.png",
    "instructions-2_en.png": "instructions-2_en.png",
    "vhealth-video_email_v2 (1).gif": "vhealth-video_email_v2.gif",
    "vhealth-video_email_v2.gif": "vhealth-video_email_v2.gif",
    "vhealth_register-book-now_es.png": "vhealth_register-book-now_es.png",
    "vhealth_watch-video_es.png": "vhealth_watch-video_es.png",
    "vhealth_register-book-now_en.png": "vhealth_register-book-now_en.png",
    "vhealth_watch-video_en.png": "vhealth_watch-video_en.png",
    "download-app-store-badge-es-2.png": "download-app-store-badge-es-2.png",
    "google-play-badge-es.png": "google-play-badge-es.png",
    "vhealth-access-via-website-es.png": "vhealth-access-via-website-es.png",
    "download-app-store-badge-en-2.png": "download-app-store-badge-en-2.png",
    "google-play-badge-en.png": "google-play-badge-en.png",
    "vhealth-access-via-website-v2.png": "vhealth-access-via-website-v2.png",
    "20-vh_0395-new-app-tile-1024x1024.png": "20-vH_0395-New-App-Tile-1024x1024.png",
    "20-vh_0395-new-app-tile-1024x1024 (1).png": "20-vH_0395-New-App-Tile-1024x1024.png",
    "teladochealth_logo_plum_aqua_rgb (1).png": "teladochealth_logo_plum_aqua_rgb.png",
    "teladochealth_logo_plum_aqua_rgb (2).png": "teladochealth_logo_plum_aqua_rgb.png",
    "teladochealth_logo_plum_aqua_rgb.png": "teladochealth_logo_plum_aqua_rgb.png",
    "vhealth-worldwide_2026-09_reg_es.jpg": "vHealth-worldwide_2026-09_Reg_es.jpg",
    "vhealth-worldwide_2026-09_reg_en.jpg": "vHealth-worldwide_2026-09_reg_en.jpg",
    "vhealth-worldwide_family-invite-2025-es.jpg": "vhealth-worldwide_family-invite-2025-es.jpg",
    "vhealth-worldwide_family-invite-2025-en.jpg": "vhealth-worldwide_family-invite-2025-en.jpg",
    "vhealth-worldwide_2026-09_nonreg_es (1).jpg": "vHealth-worldwide_2026-09_nonreg_es.jpg",
    "vhealth-worldwide_2026-09_nonreg_es.jpg": "vHealth-worldwide_2026-09_nonreg_es.jpg",
    "vhealth-worldwide_2026-09_nonreg_en (1).jpg": "vHealth-worldwide_2026-09_nonreg_en.jpg",
    "vhealth-worldwide_2026-09_nonreg_en.jpg": "vHealth-worldwide_2026-09_nonreg_en.jpg",
}

_IMAGE_WIDTH_RULES = [
    ("20-vh_0395-new-app-tile", ("120", "width: 120px; max-width: 120px; height: auto; display: block; margin: 0 auto; border: 0;")),
    ("aetna_logo_24", ("200", "width: 200px; max-width: 100%; height: auto; display: block; border: 0;")),
    ("teladochealth_logo_plum_aqua_rgb", ("200", "width: 200px; max-width: 100%; height: auto; display: block; margin: 0 auto; border: 0;")),
    ("vhealth-email-head_", ("600", "width: 100%; max-width: 600px; height: auto; display: block; margin: 0 auto; border: 0;")),
    ("vhealth-worldwide_", ("600", "width: 100%; max-width: 600px; height: auto; display: block; margin: 0 auto; border: 0;")),
    ("instructions-", ("274", "width: 100%; max-width: 274px; height: auto; display: block; border: 0;")),
    ("vhealth-video_email", ("260", "width: 100%; max-width: 260px; height: auto; display: block; border: 0;")),
    ("vhealth_register-book-now", ("250", "width: 100%; max-width: 250px; height: auto; display: block; border: 0;")),
    ("vhealth_watch-video", ("220", "width: 88%; max-width: 220px; height: auto; display: block; border: 0;")),
    ("download-app-store-badge", ("165", "width: 100%; max-width: 165px; height: auto; display: inline-block; border: 0;")),
    ("google-play-badge", ("165", "width: 100%; max-width: 165px; height: auto; display: inline-block; border: 0;")),
    ("vhealth-access-via-website", ("165", "width: 100%; max-width: 165px; height: auto; display: inline-block; border: 0;")),
]

_WEB_IMAGE_URL_RE = re.compile(
    r"""(?P<attr>\b(?:src|data-original-src)\s*=\s*)(?P<quote>["'])(?P<origin>https?://[^"'/]+)?(?P<path>/web/image/[^"']+)(?P=quote)""",
    re.IGNORECASE,
)


def rewrite_email_image_urls(html):
    """Rewrite legacy module asset URLs and matching /web/image/ filenames to pipeline_email_marketing static assets."""
    if not html:
        return html
    if LEGACY_STATIC_IMG_BASE in html:
        html = html.replace(LEGACY_STATIC_IMG_BASE, STATIC_EMAIL_IMG_BASE)
    if "/web/image/" in html:
        def _replace(match):
            origin = match.group("origin") or ""
            raw_path = match.group("path").split("?", 1)[0].split("#", 1)[0]
            filename = urllib.parse.unquote(os.path.basename(raw_path)).strip().lower()
            clean_name = BUNDLED_IMAGE_FILENAME_MAP.get(filename)
            if not clean_name:
                return match.group(0)
            return f"{match.group('attr')}{match.group('quote')}{origin}{STATIC_EMAIL_IMG_BASE}/{clean_name}{match.group('quote')}"
        html = _WEB_IMAGE_URL_RE.sub(_replace, html)
    return html


def _get_attr(tag, attr_name):
    m = re.search(rf"""\b{attr_name}\s*=\s*(?:"([^"]*)"|'([^']*)')""", tag, flags=re.IGNORECASE)
    if not m:
        return None
    return m.group(1) if m.group(1) is not None else m.group(2)


def _set_attr(tag, attr_name, value):
    escaped = str(value).replace('"', "&quot;")
    pattern = re.compile(rf"""\b{attr_name}\s*=\s*(?:"[^"]*"|'[^']*')""", flags=re.IGNORECASE)
    if pattern.search(tag):
        return pattern.sub(f'{attr_name}="{escaped}"', tag, count=1)
    if tag.endswith("/>"):
        return f'{tag[:-2]} {attr_name}="{escaped}"/>'
    return f'{tag[:-1]} {attr_name}="{escaped}">'


def _merge_inline_style(existing, additions):
    base = (existing or "").strip()
    if base and not base.endswith(";"):
        base += ";"
    existing_keys = {part.split(":", 1)[0].strip().lower() for part in base.split(";") if ":" in part}
    extra_parts = []
    for prop in additions.split(";"):
        if ":" not in prop:
            continue
        k = prop.split(":", 1)[0].strip().lower()
        if k not in existing_keys:
            extra_parts.append(prop.strip() + ";")
    return (base + " " + " ".join(extra_parts)).strip()


_DESIGN_ELEMENT_STYLE_RE = re.compile(
    r"""<style\b[^>]*\bid\s*=\s*["']design-element["'][^>]*>.*?</style>""",
    re.IGNORECASE | re.DOTALL,
)

_RELATIVE_STATIC_SRC_RE = re.compile(
    r"""(\bsrc\s*=\s*)(["'])(/pipeline_email_marketing/static/[^"']+)(\2)""",
    re.IGNORECASE,
)


def _harden_gmail_inline_styles(html):
    if not html:
        return html

    class_style_rules = {
        "bg-o-color-5": "background-color: #363C44; color: #FFFFFF;",
        "text-o-color-3": "color: #FFFFFF;",
        "text-o-color-4": "color: #FFFFFF;",
        "border": "border: 1px solid #DEE2E6; box-sizing: border-box;",
        "row": "margin-left: 0; margin-right: 0;",
        "pt40": "padding-top: 40px;",
        "pb40": "padding-bottom: 40px;",
        "pt32": "padding-top: 32px;",
        "pb32": "padding-bottom: 32px;",
        "pt16": "padding-top: 16px;",
        "pb16": "padding-bottom: 16px;",
        "pb24": "padding-bottom: 24px;",
        "pb4": "padding-bottom: 4px;",
        "py-4": "padding-top: 16px; padding-bottom: 16px;",
        "pt0": "padding-top: 0;",
        "pb0": "padding-bottom: 0;",
    }

    def _process_tag(match):
        tag = match.group(0)
        tag_m = re.match(r"<\s*([a-zA-Z0-9:-]+)", tag)
        if not tag_m:
            return tag
        tag_name = tag_m.group(1).lower()
        if tag_name in ("t", "style", "script"):
            return tag
        raw_style = _get_attr(tag, "style") or ""
        style = re.sub(r"\bbackground(?:-color)?\s*:\s*red\s*;?", "", raw_style, flags=re.IGNORECASE).strip()
        cls_raw = _get_attr(tag, "class") or ""
        classes = cls_raw.split()
        cls_lower = cls_raw.lower()
        additions = []

        for c in classes:
            if c in class_style_rules:
                additions.append(class_style_rules[c])

        if "o_mail_col_container" in cls_lower or "col-lg-" in cls_lower or "col-md-" in cls_lower:
            if "vh-stack-col" not in cls_lower:
                tag = _set_attr(tag, "class", f"{cls_raw} vh-stack-col".strip())
        if tag_name == "a" and ("btn-primary" in cls_lower or "btn-fill-primary" in cls_lower):
            additions.append(
                "display: inline-block; background-color: #7C3F96; color: #FFFFFF; "
                "border: 1px solid #7C3F96; border-radius: 50px; padding: 12px 28px; "
                "font-family: Arial, Helvetica, sans-serif; font-size: 18px; font-weight: bold; "
                "text-decoration: none; line-height: 1.4;"
            )
        if tag_name == "hr":
            additions.append("border: 0; border-top: 1px solid #212529; width: 100%; margin: 16px 0;")
        if tag_name == "img":
            src = (_get_attr(tag, "src") or "").lower()
            matched_width = None
            for prefix, (w_attr, w_style) in _IMAGE_WIDTH_RULES:
                if prefix in src:
                    matched_width = (w_attr, w_style)
                    break
            if matched_width:
                w_attr, w_style = matched_width
                if not _get_attr(tag, "width"):
                    tag = _set_attr(tag, "width", w_attr)
                additions.append(w_style)
            else:
                additions.append("max-width: 100%; height: auto; border: 0;")
        if additions:
            merged = _merge_inline_style(style, " ".join(additions))
            tag = _set_attr(tag, "style", merged)
        elif style != raw_style:
            tag = _set_attr(tag, "style", style)
        return tag

    return re.sub(r"<(?!/|!)[a-zA-Z][^>]*>", _process_tag, html)


def _propagate_colgroup_widths(html):
    """Apply <colgroup> column widths only to direct <td> cells of each owning <table>, never across nested tables."""
    if not html or "<colgroup" not in html.lower():
        return html

    token_re = re.compile(
        r"<table\b[^>]*>|</table>|<colgroup\b[^>]*>.*?</colgroup>|<tr\b[^>]*>|<td\b[^>]*>",
        re.IGNORECASE | re.DOTALL,
    )
    stack = []

    def _on_token(match):
        tok = match.group(0)
        low = tok.lstrip("<").lower()
        if low.startswith("table"):
            stack.append({"col_widths": None, "col_idx": 0})
            return tok
        if low.startswith("/table"):
            if stack:
                stack.pop()
            return tok
        if low.startswith("colgroup"):
            if stack:
                widths = re.findall(r"""width\s*:\s*([0-9.]+%)""", tok, re.IGNORECASE)
                stack[-1]["col_widths"] = widths or None
            return tok
        if low.startswith("tr"):
            if stack:
                stack[-1]["col_idx"] = 0
            return tok
        if low.startswith("td"):
            if stack and stack[-1]["col_widths"]:
                widths = stack[-1]["col_widths"]
                idx = stack[-1]["col_idx"]
                stack[-1]["col_idx"] += 1
                if idx < len(widths):
                    w = widths[idx]
                    if not _get_attr(tok, "width"):
                        tok = _set_attr(tok, "width", w)
                    style = _get_attr(tok, "style") or ""
                    tok = _set_attr(tok, "style", _merge_inline_style(style, f"width: {w};"))
            return tok
        return tok

    return token_re.sub(_on_token, html)


def _find_matching_layout_close_span(html, start_pos):
    """Find the span of the 4 closing </div> tags ending o_mail_wrapper_td/row/o_mail_wrapper/o_layout."""
    div_re = re.compile(r"<div\b[^>]*>|</div>", re.IGNORECASE)
    depth = 4  # o_layout, o_mail_wrapper, row, o_mail_wrapper_td already opened before start_pos
    close_positions = []
    for m in div_re.finditer(html, start_pos):
        if m.group(0).lower().startswith("</div"):
            depth -= 1
            if depth >= 0:
                close_positions.append((depth, m.start(), m.end()))
            if depth == 0:
                break
        else:
            depth += 1
    if depth != 0 or len(close_positions) < 4:
        return None
    tail_four = close_positions[-4:]
    # Confirm last 4 closes bring depth sequentially 3 -> 2 -> 1 -> 0 with only whitespace between them
    for idx in range(3):
        between = html[tail_four[idx][2]:tail_four[idx + 1][1]]
        if between.strip():
            return None
    return tail_four[0][1], tail_four[3][2]


def _convert_o_layout_sections_to_gmail_table(html):
    """Wrap Odoo o_layout / o_mail_wrapper sections inside a centered 600px Gmail-safe table."""
    if not html or ("o_mail_wrapper" not in html and "<section" not in html.lower()):
        return html

    open_wrapper_re = re.compile(
        r"""<div\b[^>]*class\s*=\s*["'][^"']*\bo_layout\b[^"']*["'][^>]*>\s*"""
        r"""(?:<style\b[^>]*>.*?</style>\s*)*"""
        r"""<div\b[^>]*class\s*=\s*["'][^"']*\bo_mail_wrapper\b[^"']*["'][^>]*>\s*"""
        r"""<div\b[^>]*class\s*=\s*["'][^"']*\brow\b[^"']*["'][^>]*>\s*"""
        r"""<div\b[^>]*class\s*=\s*["'][^"']*\bo_mail_wrapper_td\b[^"']*["'][^>]*>""",
        re.IGNORECASE | re.DOTALL,
    )
    open_m = open_wrapper_re.search(html)
    if not open_m:
        return html
    close_span = _find_matching_layout_close_span(html, open_m.end())
    if not close_span:
        return html

    table_open = (
        '<div style="background-color: #F7F7F7; margin: 0; padding: 0;">'
        '<style type="text/css">'
        '@media only screen and (max-width: 620px) {'
        ' .vh-container { width: 100% !important; max-width: 100% !important; }'
        ' .vh-stack-col { display: block !important; width: 100% !important; max-width: 100% !important; box-sizing: border-box !important; }'
        ' }'
        '</style>'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="background-color: #F7F7F7; border-collapse: collapse; width: 100%; margin: 0; padding: 0;">'
        '<tbody><tr><td align="center" style="padding: 16px 8px; vertical-align: top;">'
        '<table role="presentation" class="vh-container" align="center" width="600" cellpadding="0" cellspacing="0" border="0" '
        'style="width: 100%; max-width: 600px; margin: 0 auto; background-color: #FFFFFF; border-collapse: collapse; font-family: Arial, Helvetica, sans-serif;">'
        '<tbody>'
    )
    table_close = '</tbody></table></td></tr></tbody></table></div>'
    inner_body = html[open_m.end():close_span[0]]
    html = html[:open_m.start()] + table_open + inner_body + table_close + html[close_span[1]:]

    section_re = re.compile(r"<section\b([^>]*)>(.*?)</section>", re.IGNORECASE | re.DOTALL)

    def _section_to_row(m):
        attrs, inner = m.group(1), m.group(2)
        tag = f"<section{attrs}>"
        style = _get_attr(tag, "style") or ""
        snippet = (_get_attr(tag, "data-snippet") or "").lower()
        default_pad = "padding: 10px 0 16px 0;" if snippet == "s_image_card" else "padding-left: 20px; padding-right: 20px;"
        if "padding-left" not in style.lower() and "padding:" not in style.lower():
            style = _merge_inline_style(style, default_pad)
        style = _merge_inline_style(style, "font-family: Arial, Helvetica, sans-serif; vertical-align: top;")
        return f'<tr><td style="{style.replace(chr(34), "&quot;")}">{inner}</td></tr>'

    return section_re.sub(_section_to_row, html)


_QWEB_DIRECTIVE_RE = re.compile(r"<t\b|\bt-(?:if|elif|else|out|esc|foreach|set|call)\s*=", re.IGNORECASE)


def _contains_qweb_directives(html):
    return bool(isinstance(html, str) and _QWEB_DIRECTIVE_RE.search(html))


def _body_html_needs_clean_rebuild(body_arch, body_html):
    """Return True when body_arch has editable o_layout/<section> markup and body_html has Odoo ToInline bloat or stripped QWeb."""
    if not body_arch or not ("o_mail_wrapper" in body_arch or "<section" in body_arch.lower()):
        return False
    if not body_html:
        return True
    lower_html = body_html.lower()
    if any(
        marker in lower_html
        for marker in ("design-element", "o_stacking_wrapper", "1320px", "o_converted_col", "<section")
    ):
        return True
    if "t-if=" in body_arch.lower() and "t-if=" not in lower_html:
        return True
    return False


def _rebuild_clean_body_html_sql(env, rec):
    """Rebuild Gmail-safe QWeb body_html from body_arch via SQL so fields.Html sanitization cannot strip <t> tags."""
    if not isinstance(rec.id, int):
        return False
    rebuilt = fix_odoo_email_html_for_gmail(rec.body_arch)
    if rebuilt and rebuilt != rec.body_html:
        env.cr.execute(
            "UPDATE mailing_mailing SET body_html = %s WHERE id = %s",
            (rebuilt, rec.id),
        )
        rec.invalidate_recordset(["body_html"])
        return True
    return False


_SHARPSPRING_LP_LINK_RE = re.compile(
    r"""(?P<prefix>\bhref\s*=\s*)(?P<quote>["'])https?://info\.vhealth-teladochealth\.com(?P<path>/[^"'?#]*)?(?P<query>\?[^"'#]*)?(?P<frag>#[^"']*)?(?P=quote)""",
    re.IGNORECASE,
)

_ODOO_LP_LINK_RE = re.compile(
    r"""(?P<prefix>\bhref\s*=\s*)(?P<quote>["'])(?P<origin>https?://[^"'/]+)?(?P<path>/(?:vhealth/)?(?:stop-register|invite-family|info))/?(?P<query>\?[^"'#]*)?(?P<frag>#[^"']*)?(?P=quote)""",
    re.IGNORECASE,
)


def _rewrite_sharpspring_landing_links(html, contact):
    """Rewrite SharpSpring or unsigned Odoo landing URLs into per-contact signed Odoo landing URLs."""
    if not html or not contact:
        return html

    def _target_for_path(path, query_str):
        params = urllib.parse.parse_qs((query_str or "").lstrip("?"), keep_blank_values=False)
        client_val = (params.get("client") or [None])[0]
        low_path = (path or "/").strip().lower().rstrip("/")
        if "stop-register" in low_path:
            return contact.get_stop_register_url()
        if "invite" in low_path:
            return contact.get_family_invite_url(client=client_val)
        return contact.get_info_landing_url(client=client_val)

    if "info.vhealth-teladochealth.com" in html.lower():
        html = _SHARPSPRING_LP_LINK_RE.sub(
            lambda m: f"{m.group('prefix')}{m.group('quote')}{_target_for_path(m.group('path'), m.group('query'))}{m.group('quote')}",
            html,
        )

    def _sign_odoo_lp(match):
        query_str = match.group("query") or ""
        if "cid=" in query_str and "tok=" in query_str:
            return match.group(0)
        target = _target_for_path(match.group("path"), query_str)
        return f"{match.group('prefix')}{match.group('quote')}{target}{match.group('quote')}"

    if "/stop-register" in html.lower() or "/invite-family" in html.lower() or "/vhealth/info" in html.lower():
        html = _ODOO_LP_LINK_RE.sub(_sign_odoo_lp, html)

    return html


def fix_odoo_email_html_for_gmail(html):
    if not html:
        return html
    html = rewrite_email_image_urls(html)
    html = _DESIGN_ELEMENT_STYLE_RE.sub("", html)
    html = _convert_o_layout_sections_to_gmail_table(html)
    html = _propagate_colgroup_widths(html)
    html = _harden_gmail_inline_styles(html)
    return html


class MailingMailing(models.Model):
    _inherit = "mailing.mailing"

    drip_action_group_schedule_id = fields.Many2one(
        "drip.action.group.schedule",
        string="Action Group Schedule",
        index=True,
        ondelete="set null",
    )
    drip_step_number = fields.Integer(string="Drip Step #", default=0)
    drip_report_category = fields.Selection(
        REPORT_CATEGORY_SELECTION,
        string="Report Category",
        index=True,
        help="Determines which monthly vHealth report and section includes this mailing (Launch, Family Invite, Registered Seasonal, Non-Registered Seasonal, or Targeted Campaign).",
    )
    drip_audience_tag = fields.Char(
        string="Audience / Region Tag",
        index=True,
        help="Optional audience or geographic tag (e.g. 'Hong Kong') for targeted campaign reporting.",
    )
    drip_internal_name = fields.Char(
        string="Internal Email Name",
        index=True,
        help="Internal campaign identifier displayed in reports (e.g. 'vHealth - Launch #2 (2025)').",
    )
    drip_display_subject = fields.Char(
        string="Report Email Subject Override",
        help="Optional subject override applied to outgoing emails and reporting & Excel exports. Leave blank to use Email Subject Mapping rules or mailing subject.",
    )

    def _resolve_mapped_subject_and_internal(self, step=None, schedule_name=""):
        """Resolve (internal_email_name, outgoing_email_subject) using step, mailing, and mapping rules."""
        self.ensure_one()
        resolve_subject = self.env["drip.reporting.subject.mapping"].build_resolver()
        sched_name = schedule_name or (self.drip_action_group_schedule_id.name if self.drip_action_group_schedule_id else "")
        step_subject = (step.email_subject_override or "").strip() if step else ""
        step_internal = (step.internal_email_name or "").strip() if step else ""
        mapped_internal, mapped_subject = resolve_subject(
            raw_subject=self.subject,
            schedule_name=sched_name,
            mailing_internal_name=step_internal or self.drip_internal_name,
            mailing_display_subject=step_subject or self.drip_display_subject,
        )
        final_subject = step_subject or (self.drip_display_subject or "").strip() or mapped_subject or self.subject
        final_internal = (
            step_internal
            or (self.drip_internal_name or "").strip()
            or mapped_internal
            or (self.subject if final_subject and final_subject != self.subject else "")
        )
        return final_internal, final_subject

    def _action_send_mail(self, res_ids=None):
        if not getattr(self.env.cr, "readonly", False):
            for mailing in self:
                if mailing.is_template:
                    continue
                resolved_internal, resolved_subject = mailing._resolve_mapped_subject_and_internal()
                updates = {}
                if resolved_subject and resolved_subject != (mailing.subject or ""):
                    updates["subject"] = resolved_subject
                if resolved_internal and resolved_internal != (mailing.drip_internal_name or ""):
                    updates["drip_internal_name"] = resolved_internal
                if updates:
                    mailing.write(updates)
        return super()._action_send_mail(res_ids=res_ids)

    def _get_recipients_domain(self):
        domain = super()._get_recipients_domain()
        sched = self.drip_action_group_schedule_id
        if sched and sched.action_group_id and sched.action_group_id.exclude_registered:
            extra = sched.action_group_id._get_exclusion_domain()
            if extra:
                try:
                    from odoo.fields import Domain
                    domain = domain & Domain(extra)
                except ImportError:
                    from odoo.osv import expression
                    domain = expression.AND([domain, extra])
        return domain

    def _render_field(self, field, res_ids, *args, **kwargs):
        # Ensure target contacts have canonical 'English'/'Spanish' language before QWeb evaluates
        # strict equality templates (e.g. object.x_studio_aetna_language == 'English').
        if res_ids and any(m.mailing_model_real == "mailing.contact" for m in self):
            try:
                with self.env.cr.savepoint():
                    contacts = self.env["mailing.contact"].sudo().browse(list(res_ids)).exists()
                    for c in contacts:
                        if c.x_studio_aetna_language not in ("English", "Spanish"):
                            c.write({"x_studio_aetna_language": normalize_aetna_language(c.x_studio_aetna_language)})
            except Exception as exc:
                _logger.warning("Contact language normalization skipped before render: %s", exc)
        # Replace Odoo WYSIWYG ToInline bloat (design-element in body, max-width:1320px, o_stacking_wrapper)
        # or stripped QWeb in body_html using clean Gmail-table conversion of body_arch via SQL before rendering.
        if field == "body_html" and not getattr(self.env.cr, "readonly", False):
            for rec in self:
                try:
                    if isinstance(rec.id, int) and _body_html_needs_clean_rebuild(rec.body_arch, rec.body_html):
                        with self.env.cr.savepoint():
                            _rebuild_clean_body_html_sql(self.env, rec)
                except Exception as exc:
                    _logger.warning("Clean body_html rebuild skipped for mailing %s: %s", rec.id, exc)
        # Never write body_arch/body_html via ORM before QWeb evaluation: writing body_html via ORM
        # invokes Odoo HTML sanitization and strips <t t-if>/<t t-else> blocks.
        res = super()._render_field(field, res_ids, *args, **kwargs)
        if field == "body_html" and isinstance(res, dict):
            base_url = ""
            try:
                raw_base = (get_config_param(self.env, "web.base.url") or "").strip().rstrip("/")
                if raw_base.startswith(("http://", "https://")) and "localhost" not in raw_base and "127.0.0.1" not in raw_base:
                    base_url = raw_base
            except Exception:
                base_url = ""
            contacts_by_id = {}
            if res_ids and any(m.mailing_model_real == "mailing.contact" for m in self):
                try:
                    contacts_by_id = {
                        c.id: c
                        for c in self.env["mailing.contact"].sudo().browse(list(res_ids)).exists()
                    }
                except Exception:
                    contacts_by_id = {}
            for rec_id, val in list(res.items()):
                if isinstance(val, str):
                    hardened = fix_odoo_email_html_for_gmail(val)
                    contact_rec = contacts_by_id.get(rec_id)
                    if contact_rec:
                        hardened = _rewrite_sharpspring_landing_links(hardened, contact_rec)
                    if base_url and ('"/pipeline_email_marketing/static/' in hardened or "'/pipeline_email_marketing/static/" in hardened):
                        hardened = _RELATIVE_STATIC_SRC_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{base_url}{m.group(3)}{m.group(4)}", hardened)
                    res[rec_id] = hardened
        return res

    def action_fix_gmail_layout(self):
        updated = 0
        for rec in self:
            source = rec.body_html or rec.body_arch or ""
            if not source or _contains_qweb_directives(source):
                # Dynamic QWeb templates are hardened per-recipient in _render_field after QWeb renders.
                continue
            fixed = fix_odoo_email_html_for_gmail(source)
            if fixed != rec.body_html:
                rec.write({"body_html": fixed})
                updated += 1
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Gmail Layout Updated"),
                "message": _("%d mailing(s) hardened for Gmail.") % updated,
                "type": "success",
                "sticky": False,
            },
        }


class MailingMailingTestSubjectMixin(models.TransientModel):
    _inherit = "mailing.mailing.test"

    def _compute_mailing_preview(self):
        super()._compute_mailing_preview()
        for record in self:
            mailing = record.mass_mailing_id
            if not mailing:
                continue
            _, resolved_subject = mailing._resolve_mapped_subject_and_internal()
            if resolved_subject and resolved_subject != (mailing.subject or "") and "{{" not in resolved_subject and "<t" not in resolved_subject:
                record.subject = resolved_subject
