import os
import re
import urllib.parse
from odoo import fields, models, _
from .mailing_contact import normalize_aetna_language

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


def _harden_gmail_inline_styles(html):
    if not html:
        return html

    def _process_tag(match):
        tag = match.group(0)
        tag_m = re.match(r"<\s*([a-zA-Z0-9:-]+)", tag)
        if not tag_m:
            return tag
        tag_name = tag_m.group(1).lower()
        style = _get_attr(tag, "style") or ""
        cls = (_get_attr(tag, "class") or "").lower()
        additions = []

        if "o_mail_col_container" in cls or "col-lg-" in cls or "col-md-" in cls:
            if "vh-stack-col" not in cls:
                tag = _set_attr(tag, "class", f"{_get_attr(tag, 'class') or ''} vh-stack-col".strip())
        if tag_name == "a" and ("btn-primary" in cls or "btn-fill-primary" in cls):
            additions.append("color: #FFFFFF;")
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
    close_wrapper_re = re.compile(r"""</div>\s*</div>\s*</div>\s*</div>\s*$""", re.IGNORECASE | re.DOTALL)
    if not open_wrapper_re.search(html) or not close_wrapper_re.search(html):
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
    html = open_wrapper_re.sub(table_open, html, count=1)
    html = close_wrapper_re.sub('</tbody></table></td></tr></tbody></table></div>', html, count=1)

    section_re = re.compile(r"<section\b([^>]*)>(.*?)</section>", re.IGNORECASE | re.DOTALL)

    def _section_to_row(m):
        attrs, inner = m.group(1), m.group(2)
        style = _get_attr(f"<section{attrs}>", "style") or ""
        if "padding-left" not in style.lower() and "padding:" not in style.lower():
            style = _merge_inline_style(style, "padding-left: 20px; padding-right: 20px;")
        style = _merge_inline_style(style, "font-family: Arial, Helvetica, sans-serif; vertical-align: top;")
        return f'<tr><td style="{style.replace(chr(34), "&quot;")}">{inner}</td></tr>'

    return section_re.sub(_section_to_row, html)


_QWEB_DIRECTIVE_RE = re.compile(r"<t\b|\bt-(?:if|elif|else|out|esc|foreach|set|call)\s*=", re.IGNORECASE)


def _contains_qweb_directives(html):
    return bool(isinstance(html, str) and _QWEB_DIRECTIVE_RE.search(html))


def fix_odoo_email_html_for_gmail(html):
    if not html:
        return html
    html = rewrite_email_image_urls(html)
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
                contacts = self.env["mailing.contact"].sudo().browse(list(res_ids)).exists()
                for c in contacts:
                    if c.x_studio_aetna_language not in ("English", "Spanish"):
                        c.write({"x_studio_aetna_language": normalize_aetna_language(c.x_studio_aetna_language)})
            except Exception:
                pass
        # Never write body_arch/body_html before QWeb evaluation: writing body_html via ORM
        # invokes Odoo HTML sanitization and strips <t t-if>/<t t-else> blocks.
        res = super()._render_field(field, res_ids, *args, **kwargs)
        if field == "body_html" and isinstance(res, dict):
            for rec_id, val in list(res.items()):
                if isinstance(val, str):
                    res[rec_id] = fix_odoo_email_html_for_gmail(val)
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
