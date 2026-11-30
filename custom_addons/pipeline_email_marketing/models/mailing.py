import re
from odoo import fields, models, _
from .mailing_contact import LEGACY_CONTACT_FIELD_MAP

_LEGACY_FIELD_RE = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in sorted(LEGACY_CONTACT_FIELD_MAP, key=len, reverse=True)) + r")\b"
)


def rewrite_legacy_qweb_fields(text):
    """Map legacy Studio QWeb expressions (object.x_studio_*) to clean x_drip_* fields."""
    if not text or "x_studio_" not in text:
        return text
    return _LEGACY_FIELD_RE.sub(lambda m: LEGACY_CONTACT_FIELD_MAP[m.group(1)], text)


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
        if tag_name == "img":
            additions.append("max-width: 100%; height: auto; border: 0;")
        if additions:
            merged = _merge_inline_style(style, " ".join(additions))
            tag = _set_attr(tag, "style", merged)
        return tag

    return re.sub(r"<(?!/|!)[a-zA-Z][^>]*>", _process_tag, html)


def _propagate_colgroup_widths(html):
    table_re = re.compile(r"(<table\b[^>]*>.*?</table>)", re.IGNORECASE | re.DOTALL)

    def _fix_table(match):
        tbl = match.group(1)
        cg_m = re.search(r"<colgroup\b[^>]*>(.*?)</colgroup>", tbl, re.IGNORECASE | re.DOTALL)
        if not cg_m:
            return tbl
        col_widths = re.findall(r"""width\s*:\s*([0-9.]+%)""", cg_m.group(1), re.IGNORECASE)
        if not col_widths:
            return tbl
        tr_re = re.compile(r"(<tr\b[^>]*>)(.*?)(</tr>)", re.IGNORECASE | re.DOTALL)

        def _fix_tr(tr_m):
            tr_open, tr_body, tr_close = tr_m.group(1), tr_m.group(2), tr_m.group(3)
            idx = 0

            def _fix_td(td_m):
                nonlocal idx
                td_tag = td_m.group(0)
                if idx < len(col_widths):
                    w = col_widths[idx]
                    if not _get_attr(td_tag, "width"):
                        td_tag = _set_attr(td_tag, "width", w)
                    style = _get_attr(td_tag, "style") or ""
                    td_tag = _set_attr(td_tag, "style", _merge_inline_style(style, f"width: {w};"))
                idx += 1
                return td_tag

            return tr_open + re.sub(r"<td\b[^>]*>", _fix_td, tr_body, flags=re.IGNORECASE) + tr_close

        return tr_re.sub(_fix_tr, tbl)

    return table_re.sub(_fix_table, html)


def _convert_o_layout_sections_to_gmail_table(html):
    """Wrap Odoo o_layout / o_mail_wrapper sections inside a centered 600px Gmail-safe table."""
    if not html or ("o_mail_wrapper" not in html and "<section" not in html.lower()):
        return html

    open_wrapper_re = re.compile(
        r"""<div\b[^>]*class\s*=\s*["'][^"']*\bo_layout\b[^"']*["'][^>]*>\s*"""
        r"""<div\b[^>]*class\s*=\s*["'][^"']*\bo_mail_wrapper\b[^"']*["'][^>]*>\s*"""
        r"""<div\b[^>]*class\s*=\s*["'][^"']*\brow\b[^"']*["'][^>]*>\s*"""
        r"""<div\b[^>]*class\s*=\s*["'][^"']*\bo_mail_wrapper_td\b[^"']*["'][^>]*>""",
        re.IGNORECASE | re.DOTALL,
    )
    close_wrapper_re = re.compile(r"""</div>\s*</div>\s*</div>\s*</div>\s*$""", re.IGNORECASE | re.DOTALL)
    if not open_wrapper_re.search(html):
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


def fix_odoo_email_html_for_gmail(html):
    if not html:
        return html
    html = rewrite_legacy_qweb_fields(html)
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

    def _ensure_qweb_fields_normalized(self):
        """Rewrite any legacy x_studio_* field references in stored mailing fields before QWeb rendering."""
        for rec in self:
            vals = {}
            for fname in ("subject", "body_arch", "body_html"):
                raw = rec[fname]
                if isinstance(raw, str) and "x_studio_" in raw:
                    fixed = rewrite_legacy_qweb_fields(raw)
                    if fixed != raw:
                        vals[fname] = fixed
            if vals:
                rec.sudo().write(vals)

    def _render_field(self, field, res_ids, *args, **kwargs):
        self._ensure_qweb_fields_normalized()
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
            if source:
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
