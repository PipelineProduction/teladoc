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


def _upsert_inline_style(existing, replacements):
    """Set/override specific CSS properties in an inline style string while preserving other properties."""
    parts = [p.strip() for p in (existing or "").split(";") if ":" in p]
    override_map = {}
    for prop in replacements.split(";"):
        if ":" not in prop:
            continue
        k, v = prop.split(":", 1)
        override_map[k.strip().lower()] = (k.strip(), v.strip())
    kept = []
    seen = set()
    for part in parts:
        k, v = part.split(":", 1)
        kl = k.strip().lower()
        if kl in override_map:
            if kl not in seen:
                ok, ov = override_map[kl]
                kept.append(f"{ok}: {ov}")
                seen.add(kl)
        else:
            kept.append(f"{k.strip()}: {v.strip()}")
    for kl, (ok, ov) in override_map.items():
        if kl not in seen:
            kept.append(f"{ok}: {ov}")
    return "; ".join(kept) + (";" if kept else "")


def _remove_attr(tag, attr_name):
    return re.sub(rf"""\s+\b{attr_name}\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", "", tag, flags=re.IGNORECASE)


MOBILE_EMAIL_CSS = (
    "body, table, td, a { -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }\n"
    "table, td { mso-table-lspace: 0pt; mso-table-rspace: 0pt; }\n"
    "img { -ms-interpolation-mode: bicubic; border: 0; height: auto; outline: none; text-decoration: none; max-width: 100%; }\n"
    "@media screen and (max-width: 1135px) {\n"
    "  img:only-child:not(.img-fluid) { min-width: 0 !important; object-fit: contain !important; }\n"
    "}\n"
    "@media only screen and (max-width: 620px) {\n"
    "  .vh-outer-td { padding: 8px 4px !important; }\n"
    "  .vh-container { width: 100% !important; max-width: 100% !important; min-width: 0 !important; }\n"
    "  .vh-section-td { padding-left: 14px !important; padding-right: 14px !important; }\n"
    "  .vh-mobile-table { width: 100% !important; max-width: 100% !important; table-layout: auto !important; }\n"
    "  .vh-mobile-table > tbody,\n"
    "  .vh-mobile-table > tbody > tr,\n"
    "  .vh-mobile-table > tr { display: block !important; width: 100% !important; max-width: 100% !important; }\n"
    "  .vh-mobile-table > colgroup,\n"
    "  .vh-mobile-table > colgroup > col { display: none !important; width: auto !important; }\n"
    "  .vh-mobile-table > tbody > tr > td,\n"
    "  .vh-mobile-table > tbody > tr > th,\n"
    "  .vh-mobile-table > tr > td,\n"
    "  .vh-mobile-table > tr > th,\n"
    "  .vh-stack-col {\n"
    "    display: block !important;\n"
    "    width: 100% !important;\n"
    "    max-width: 100% !important;\n"
    "    min-width: 0 !important;\n"
    "    box-sizing: border-box !important;\n"
    "    padding-bottom: 14px !important;\n"
    "  }\n"
    "  .vh-mobile-table > tbody > tr > td:last-child,\n"
    "  .vh-mobile-table > tbody > tr > th:last-child,\n"
    "  .vh-mobile-table > tr > td:last-child,\n"
    "  .vh-mobile-table > tr > th:last-child,\n"
    "  .vh-stack-col:last-child { padding-bottom: 0 !important; }\n"
    "  .vh-mobile-table > tbody > tr > td img,\n"
    "  .vh-mobile-table > tr > td img,\n"
    "  .vh-stack-col img { max-width: 100% !important; height: auto !important; }\n"
    "  .vh-mobile-table > tbody > tr > td[style*=\"text-align: center\"] img,\n"
    "  .vh-mobile-table > tr > td[style*=\"text-align: center\"] img,\n"
    "  .vh-center-mobile img { margin-left: auto !important; margin-right: auto !important; }\n"
    "  .o_stacking_wrapper { width: 100% !important; max-width: 100% !important; display: block !important; height: auto !important; }\n"
    "  .o_stacking_wrapper > table { width: 100% !important; max-width: 100% !important; }\n"
    "  img:only-child:not(.img-fluid) { min-width: 0 !important; object-fit: contain !important; }\n"
    "  h1 { font-size: 24px !important; line-height: 1.3 !important; }\n"
    "  h2 { font-size: 20px !important; line-height: 1.35 !important; }\n"
    "  a.btn-primary, a.btn-fill-primary, a.btn-secondary, a.btn-fill-secondary {\n"
    "    max-width: 100% !important;\n"
    "    box-sizing: border-box !important;\n"
    "  }\n"
    "}"
)


_DESIGN_ELEMENT_STYLE_RE = re.compile(
    r"""<style\b[^>]*\bid\s*=\s*["']design-element["'][^>]*>.*?</style>""",
    re.IGNORECASE | re.DOTALL,
)

_VH_MOBILE_STYLE_RE = re.compile(
    r"""<style\b[^>]*\bid\s*=\s*["']vh-mobile-email-css["'][^>]*>.*?</style>""",
    re.IGNORECASE | re.DOTALL,
)

_RELATIVE_STATIC_SRC_RE = re.compile(
    r"""(\bsrc\s*=\s*)(["'])(/pipeline_email_marketing/static/[^"']+)(\2)""",
    re.IGNORECASE,
)


def _is_tracking_img(tag):
    src = (_get_attr(tag, "src") or "").lower()
    if "/mail/track/" in src or "blank.gif" in src:
        return True
    w = (_get_attr(tag, "width") or "").strip()
    h = (_get_attr(tag, "height") or "").strip()
    return w == "1" and h == "1"


def _parse_px_value(val):
    if not val:
        return None
    m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(?:px)?\s*$", str(val), re.IGNORECASE)
    if not m:
        return None
    return float(m.group(1))


def _sanitize_mobile_dimension_styles(tag_name, style, is_container=False):
    if not style:
        return style
    # Strip oversized min-width (> 300px) that forces horizontal overflow on phones
    def _clean_min_w(m):
        px = _parse_px_value(m.group(1))
        if px is not None and px > 300:
            return ""
        return m.group(0)

    style = re.sub(r"\bmin-width\s*:\s*([^;]+);?", _clean_min_w, style, flags=re.IGNORECASE)
    # Normalize Odoo's 1320px / 720px container widths to 600px
    style = re.sub(r"\bmax-width\s*:\s*(?:1320|720)px\b", "max-width: 600px", style, flags=re.IGNORECASE)

    if tag_name == "table" and not is_container:
        w_match = re.search(r"(?:^|;)\s*width\s*:\s*([0-9]+(?:\.[0-9]+)?px)\s*(?:;|$)", style, re.IGNORECASE)
        if w_match:
            px = _parse_px_value(w_match.group(1))
            if px is not None and px > 300:
                capped = int(min(px, 600))
                style = re.sub(
                    r"((?:^|;)\s*)width\s*:\s*[0-9]+(?:\.[0-9]+)?px",
                    rf"\1width: 100%; max-width: {capped}px",
                    style,
                    count=1,
                    flags=re.IGNORECASE,
                )
    return style.strip()


def _harden_gmail_inline_styles(html):
    if not html:
        return html

    class_style_rules = {
        "bg-o-color-5": "background-color: #363C44; color: #FFFFFF;",
        "o_cc4": "background-color: #35979C; color: #FFFFFF;",
        "o_cc5": "background-color: #363C44; color: #FFFFFF;",
        "text-o-color-3": "color: #FFFFFF;",
        "text-o-color-4": "color: #FFFFFF;",
        "text-muted": "color: #6C757D;",
        "text-center": "text-align: center;",
        "text-end": "text-align: right;",
        "text-start": "text-align: left;",
        "border": "border: 1px solid #DEE2E6; box-sizing: border-box;",
        "card": "border: 1px solid #DEE2E6; border-radius: 6px; background-color: #FFFFFF; box-sizing: border-box;",
        "card-body": "padding: 16px;",
        "card-title": "margin-top: 0; margin-bottom: 8px; font-weight: bold;",
        "card-text": "margin-top: 0; margin-bottom: 12px;",
        "row": "margin-left: 0; margin-right: 0;",
        "pt48": "padding-top: 48px;",
        "pb48": "padding-bottom: 48px;",
        "pt40": "padding-top: 40px;",
        "pb40": "padding-bottom: 40px;",
        "pt32": "padding-top: 32px;",
        "pb32": "padding-bottom: 32px;",
        "pt24": "padding-top: 24px;",
        "pb24": "padding-bottom: 24px;",
        "pt16": "padding-top: 16px;",
        "pb16": "padding-bottom: 16px;",
        "pt8": "padding-top: 8px;",
        "pb8": "padding-bottom: 8px;",
        "pb4": "padding-bottom: 4px;",
        "p-3": "padding: 16px;",
        "p-4": "padding: 24px;",
        "p-5": "padding: 32px;",
        "px-3": "padding-left: 16px; padding-right: 16px;",
        "px-4": "padding-left: 24px; padding-right: 24px;",
        "py-3": "padding-top: 16px; padding-bottom: 16px;",
        "py-4": "padding-top: 16px; padding-bottom: 16px;",
        "ps-md-4": "padding-left: 20px;",
        "pe-md-4": "padding-right: 20px;",
        "pt0": "padding-top: 0;",
        "pb0": "padding-bottom: 0;",
    }

    def _process_tag(match):
        tag = match.group(0)
        tag_m = re.match(r"<\s*([a-zA-Z0-9:-]+)", tag)
        if not tag_m:
            return tag
        tag_name = tag_m.group(1).lower()
        if tag_name in ("t", "style", "script", "meta", "link", "title", "head", "html"):
            return tag
        raw_style = _get_attr(tag, "style") or ""
        style = re.sub(r"\bbackground(?:-color)?\s*:\s*red\s*;?", "", raw_style, flags=re.IGNORECASE).strip()
        cls_raw = _get_attr(tag, "class") or ""
        classes = cls_raw.split()
        cls_lower = cls_raw.lower()
        is_container = "vh-container" in classes
        style = _sanitize_mobile_dimension_styles(tag_name, style, is_container=is_container)
        additions = []

        for c in classes:
            if c in class_style_rules:
                additions.append(class_style_rules[c])

        if "o_mail_col_container" in cls_lower or "col-lg-" in cls_lower or "col-md-" in cls_lower:
            if "vh-stack-col" not in cls_lower:
                tag = _set_attr(tag, "class", f"{cls_raw} vh-stack-col".strip())
        if tag_name == "table" and not is_container:
            w_attr = _parse_px_value(_get_attr(tag, "width"))
            if w_attr is not None and w_attr > 600:
                tag = _set_attr(tag, "width", "600")
                additions.append("width: 100%; max-width: 600px;")
        if tag_name == "a" and ("btn-primary" in cls_lower or "btn-fill-primary" in cls_lower):
            additions.append(
                "display: inline-block; background-color: #7C3F96; color: #FFFFFF; "
                "border: 1px solid #7C3F96; border-radius: 50px; padding: 12px 28px; "
                "font-family: Arial, Helvetica, sans-serif; font-size: 18px; font-weight: bold; "
                "text-decoration: none; line-height: 1.4; max-width: 100%; box-sizing: border-box; text-align: center;"
            )
        elif tag_name == "a" and ("btn-secondary" in cls_lower or "btn-fill-secondary" in cls_lower):
            additions.append(
                "display: inline-block; background-color: #685563; color: #FFFFFF; "
                "border: 1px solid #685563; border-radius: 50px; padding: 10px 24px; "
                "font-family: Arial, Helvetica, sans-serif; font-size: 16px; font-weight: bold; "
                "text-decoration: none; line-height: 1.4; max-width: 100%; box-sizing: border-box; text-align: center;"
            )
        if tag_name == "hr":
            additions.append("border: 0; border-top: 1px solid #212529; width: 100%; margin: 16px 0;")
        if tag_name == "img":
            if _is_tracking_img(tag):
                return tag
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
                # Strip fixed height attribute so mobile width scaling keeps aspect ratio
                if _parse_px_value(_get_attr(tag, "height")) is not None:
                    tag = _remove_attr(tag, "height")
                w_attr = _parse_px_value(_get_attr(tag, "width"))
                if w_attr is not None and w_attr > 600:
                    tag = _set_attr(tag, "width", "600")
                # Replace pixel height in inline style with auto
                style = re.sub(r"\bheight\s*:\s*[0-9]+(?:\.[0-9]+)?px\s*;?", "", style, flags=re.IGNORECASE).strip()
                # Convert oversized pixel inline width (> 280px) to fluid width + max-width
                w_style_m = re.search(r"(?:^|;)\s*width\s*:\s*([0-9]+(?:\.[0-9]+)?px)\s*(?:;|$)", style, re.IGNORECASE)
                if w_style_m:
                    w_px = _parse_px_value(w_style_m.group(1))
                    if w_px is not None and w_px > 280:
                        capped_w = int(min(w_px, 600))
                        style = re.sub(
                            r"((?:^|;)\s*)width\s*:\s*[0-9]+(?:\.[0-9]+)?px",
                            rf"\1width: 100%; max-width: {capped_w}px",
                            style,
                            count=1,
                            flags=re.IGNORECASE,
                        )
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


def _mark_multicolumn_tables_for_mobile(html):
    """Add vh-mobile-table class to inner 2- or 3-column tables so cells stack cleanly on mobile."""
    if not html or "<table" not in html.lower():
        return html

    token_re = re.compile(
        r"<table\b[^>]*>|</table>|<colgroup\b[^>]*>.*?</colgroup>|<tr\b[^>]*>|</tr>|<t[dh]\b[^>]*>",
        re.IGNORECASE | re.DOTALL,
    )
    stack = []
    patches = []

    for m in token_re.finditer(html):
        tok = m.group(0)
        low = tok.lstrip("<").lower()
        if low.startswith("table"):
            cls_val = _get_attr(tok, "class") or ""
            is_outer = "vh-container" in cls_val or "background-color: #f7f7f7" in tok.lower()
            stack.append({
                "start": m.start(),
                "end": m.end(),
                "tag": tok,
                "is_outer": is_outer,
                "has_multi_col": False,
                "tr_td_count": 0,
            })
        elif low.startswith("/table"):
            if stack:
                info = stack.pop()
                if info["has_multi_col"] and not info["is_outer"]:
                    cls_val = _get_attr(info["tag"], "class") or ""
                    if "vh-mobile-table" not in cls_val.split():
                        new_cls = f"{cls_val} vh-mobile-table".strip()
                        new_tag = _set_attr(info["tag"], "class", new_cls)
                        patches.append((info["start"], info["end"], new_tag))
        elif low.startswith("colgroup") and stack:
            col_count = len(re.findall(r"<col\b", tok, re.IGNORECASE))
            if 2 <= col_count <= 3:
                stack[-1]["has_multi_col"] = True
        elif low.startswith("tr") and stack:
            stack[-1]["tr_td_count"] = 0
        elif (low.startswith("td") or low.startswith("th")) and stack:
            stack[-1]["tr_td_count"] += 1
        elif low.startswith("/tr") and stack:
            if 2 <= stack[-1]["tr_td_count"] <= 3:
                stack[-1]["has_multi_col"] = True

    if not patches:
        return html
    out = []
    cursor = 0
    for start, end, new_tag in sorted(patches, key=lambda item: item[0]):
        out.append(html[cursor:start])
        out.append(new_tag)
        cursor = end
    out.append(html[cursor:])
    return "".join(out)


def _extract_col_span(cls_str):
    """Return desktop Bootstrap column span (1..12) or None for bare 'col'."""
    if not cls_str:
        return None
    for prefix in ("col-xl-", "col-lg-", "col-md-", "col-sm-", "col-"):
        m = re.search(rf"(?:^|\s){prefix}(\d{{1,2}})(?=\s|$)", cls_str)
        if m:
            val = int(m.group(1))
            if 1 <= val <= 12:
                return val
    return None


def _is_bootstrap_col_class(cls_str):
    return bool(re.search(r"(?:^|\s)col(?:-(?:xs|sm|md|lg|xl|xxl))?(?:-\d{1,2})?(?=\s|$)", cls_str or ""))


def _format_pct(value):
    rounded = round(value, 2)
    if abs(rounded - round(rounded)) < 0.01:
        return f"{int(round(rounded))}%"
    return f"{rounded:.2f}".rstrip("0").rstrip(".") + "%"


def _convert_bootstrap_rows_to_tables(html):
    """Convert multi-column Bootstrap .row/.col-* grids into Gmail-safe desktop tables that stack on mobile."""
    if not html or "row" not in html.lower() or "col" not in html.lower():
        return html

    row_open_re = re.compile(
        r"""<div\b[^>]*\bclass\s*=\s*(?:"[^"]*\brow\b[^"]*"|'[^']*\brow\b[^']*')[^>]*>""",
        re.IGNORECASE,
    )
    token_re = re.compile(r"<div\b[^>]*>|</div>|<t\b[^>]*>|</t>", re.IGNORECASE)

    pos = 0
    out = []
    while True:
        row_m = row_open_re.search(html, pos)
        if not row_m:
            out.append(html[pos:])
            break

        # Find matching </div> for this .row
        div_depth = 1
        row_close_start = None
        row_close_end = None
        for tm in token_re.finditer(html, row_m.end()):
            tok_low = tm.group(0).lstrip("<").lower()
            if tok_low.startswith("div"):
                div_depth += 1
            elif tok_low.startswith("/div"):
                div_depth -= 1
                if div_depth == 0:
                    row_close_start = tm.start()
                    row_close_end = tm.end()
                    break
        if row_close_start is None:
            out.append(html[pos:row_m.end()])
            pos = row_m.end()
            continue

        row_cls = _get_attr(row_m.group(0), "class") or ""
        if "o_mail_wrapper" in row_cls:
            out.append(html[pos:row_m.end()])
            pos = row_m.end()
            continue

        inner = html[row_m.end():row_close_start]

        # Inspect direct <div> children of .row
        sub_depth = 0
        t_depth = 0
        has_direct_qweb = False
        direct_cols = []
        col_open_pos = None
        col_open_tag = None
        col_inner_start = None
        last_end = 0
        extra_fragments = []

        for tm in token_re.finditer(inner):
            tok = tm.group(0)
            tok_low = tok.lstrip("<").lower()
            if tok_low.startswith("t") and not tok_low.startswith("td") and not tok_low.startswith("th") and not tok_low.startswith("tr") and not tok_low.startswith("table"):
                if sub_depth == 0:
                    has_direct_qweb = True
                    break
                if not tok.rstrip().endswith("/>"):
                    t_depth += 1
            elif tok_low.startswith("/t"):
                if sub_depth == 0:
                    has_direct_qweb = True
                    break
                if t_depth > 0:
                    t_depth -= 1
            elif tok_low.startswith("div"):
                if sub_depth == 0:
                    extra_fragments.append(inner[last_end:tm.start()])
                    col_open_pos = tm.start()
                    col_open_tag = tok
                    col_inner_start = tm.end()
                sub_depth += 1
            elif tok_low.startswith("/div"):
                sub_depth -= 1
                if sub_depth == 0 and col_open_pos is not None:
                    direct_cols.append((col_open_tag, inner[col_inner_start:tm.start()]))
                    col_open_pos = None
                    last_end = tm.end()

        if not has_direct_qweb:
            extra_fragments.append(inner[last_end:])

        def _only_ws_or_comments(frag):
            cleaned = re.sub(r"<!--.*?-->", "", frag, flags=re.DOTALL)
            return not cleaned.strip()

        if has_direct_qweb or len(direct_cols) < 2 or not all(_only_ws_or_comments(f) for f in extra_fragments):
            out.append(html[pos:row_m.end()])
            pos = row_m.end()
            continue

        col_metas = []
        valid_cols = True
        for c_tag, c_inner in direct_cols:
            c_cls = _get_attr(c_tag, "class") or ""
            if not _is_bootstrap_col_class(c_cls):
                valid_cols = False
                break
            col_metas.append({
                "tag": c_tag,
                "class": c_cls,
                "style": _get_attr(c_tag, "style") or "",
                "size": _extract_col_span(c_cls),
                "inner": c_inner,
            })

        if not valid_cols:
            out.append(html[pos:row_m.end()])
            pos = row_m.end()
            continue

        fixed_sum = sum(c["size"] for c in col_metas if c["size"] is not None)
        auto_cnt = sum(1 for c in col_metas if c["size"] is None)
        auto_size = max(1, (12 - fixed_sum) // auto_cnt) if auto_cnt else 0
        for c in col_metas:
            if c["size"] is None:
                c["size"] = auto_size

        # Skip single-column-per-row (e.g. col-md-12 + col-md-12) so vertical stacked sections remain untouched
        if all(c["size"] >= 12 for c in col_metas):
            out.append(html[pos:row_m.end()])
            pos = row_m.end()
            continue

        # Convert nested .row grids inside each column first
        for c in col_metas:
            c["inner"] = _convert_bootstrap_rows_to_tables(c["inner"])

        valign = "middle" if "align-items-center" in row_cls else "top"
        # Group into 12-col table rows
        tr_groups = []
        current_group = []
        current_sum = 0
        for c in col_metas:
            if current_group and current_sum + c["size"] > 12:
                tr_groups.append(current_group)
                current_group = [c]
                current_sum = c["size"]
            else:
                current_group.append(c)
                current_sum += c["size"]
        if current_group:
            tr_groups.append(current_group)

        trs_html = []
        for group in tr_groups:
            group_total = sum(c["size"] for c in group)
            denom = 12.0 if group_total <= 12 else float(group_total)
            tds_html = []
            for c in group:
                pct = _format_pct((c["size"] / denom) * 100.0)
                td_cls = c["class"]
                if "vh-stack-col" not in td_cls.split():
                    td_cls = f"{td_cls} vh-stack-col".strip()
                td_style = _merge_inline_style(
                    c["style"],
                    f"width: {pct}; vertical-align: {valign}; box-sizing: border-box;",
                )
                tds_html.append(
                    f'<td class="{td_cls.replace(chr(34), "&quot;")}" width="{pct}" '
                    f'style="{td_style.replace(chr(34), "&quot;")}">{c["inner"]}</td>'
                )
            if group_total < 12:
                rem_pct = _format_pct(((12.0 - group_total) / 12.0) * 100.0)
                tds_html.append(
                    f'<td class="vh-stack-col" width="{rem_pct}" style="width: {rem_pct}; vertical-align: {valign};">&nbsp;</td>'
                )
            trs_html.append(f"<tr>{''.join(tds_html)}</tr>")

        row_style = _get_attr(row_m.group(0), "style") or ""
        tbl_style = _merge_inline_style(row_style, "width: 100%; border-collapse: collapse; table-layout: fixed;")
        replacement = (
            f'<table role="presentation" class="vh-mobile-table" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="{tbl_style.replace(chr(34), "&quot;")}">'
            f'<tbody>{"".join(trs_html)}</tbody></table>'
        )
        out.append(html[pos:row_m.start()])
        out.append(replacement)
        pos = row_close_end

    return "".join(out)


def _find_matching_layout_close_span(html, start_pos, expected_depth=4):
    """Find the span of closing </div> tags ending the layout wrapper."""
    div_re = re.compile(r"<div\b[^>]*>|</div>", re.IGNORECASE)
    depth = expected_depth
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
    if depth != 0 or len(close_positions) < expected_depth:
        return None
    tail = close_positions[-expected_depth:]
    for idx in range(expected_depth - 1):
        between = html[tail[idx][2]:tail[idx + 1][1]]
        if between.strip():
            return None
    return tail[0][1], tail[-1][2]


def _build_mobile_table_shell():
    table_open = (
        '<div style="background-color: #F7F7F7; margin: 0; padding: 0;">'
        f'<style id="vh-mobile-email-css" type="text/css">{MOBILE_EMAIL_CSS}</style>'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="background-color: #F7F7F7; border-collapse: collapse; width: 100%; margin: 0; padding: 0;">'
        '<tbody><tr><td align="center" class="vh-outer-td" style="padding: 16px 8px; vertical-align: top;">'
        '<table role="presentation" class="vh-container" align="center" width="600" cellpadding="0" cellspacing="0" border="0" '
        'style="width: 100%; max-width: 600px; margin: 0 auto; background-color: #FFFFFF; border-collapse: collapse; font-family: Arial, Helvetica, sans-serif;">'
        '<tbody>'
    )
    table_close = '</tbody></table></td></tr></tbody></table></div>'
    return table_open, table_close


def _convert_sections_to_rows(html):
    section_re = re.compile(r"<section\b([^>]*)>(.*?)</section>", re.IGNORECASE | re.DOTALL)

    def _section_to_row(m):
        attrs, inner = m.group(1), m.group(2)
        tag = f"<section{attrs}>"
        style = _get_attr(tag, "style") or ""
        cls_raw = (_get_attr(tag, "class") or "").strip()
        snippet = (_get_attr(tag, "data-snippet") or "").lower()
        default_pad = "padding: 10px 0 16px 0;" if snippet == "s_image_card" else "padding-left: 20px; padding-right: 20px;"
        if "padding-left" not in style.lower() and "padding:" not in style.lower():
            style = _merge_inline_style(style, default_pad)
        style = _merge_inline_style(style, "font-family: Arial, Helvetica, sans-serif; vertical-align: top;")
        if cls_raw and snippet != "s_image_card" and "vh-section-td" not in cls_raw.split():
            cls_raw = f"{cls_raw} vh-section-td".strip()
        cls_attr = f' class="{cls_raw.replace(chr(34), "&quot;")}"' if cls_raw else ""
        return f'<tr><td{cls_attr} style="{style.replace(chr(34), "&quot;")}">{inner}</td></tr>'

    return section_re.sub(_section_to_row, html)


def _convert_o_layout_sections_to_gmail_table(html):
    """Wrap Odoo o_layout / o_mail_wrapper / raw sections inside a centered 600px responsive table."""
    if not html:
        return html
    if "vh-container" in html:
        return _convert_sections_to_rows(html)

    between_wrappers = r"""(?:\s|<!--.*?-->|<style\b[^>]*>.*?</style>)*"""
    open_wrapper_re = re.compile(
        rf"""<div\b[^>]*class\s*=\s*["'][^"']*\bo_layout\b[^"']*["'][^>]*>{between_wrappers}"""
        rf"""<div\b[^>]*class\s*=\s*["'][^"']*\bo_mail_wrapper\b[^"']*["'][^>]*>{between_wrappers}"""
        rf"""<div\b[^>]*class\s*=\s*["'][^"']*\brow\b[^"']*["'][^>]*>{between_wrappers}"""
        rf"""<div\b[^>]*class\s*=\s*["'][^"']*\bo_mail_wrapper_td\b[^"']*["'][^>]*>""",
        re.IGNORECASE | re.DOTALL,
    )
    table_open, table_close = _build_mobile_table_shell()

    open_m = open_wrapper_re.search(html)
    if open_m:
        close_span = _find_matching_layout_close_span(html, open_m.end(), expected_depth=4)
        if close_span:
            inner_body = html[open_m.end():close_span[0]]
            html = html[:open_m.start()] + table_open + inner_body + table_close + html[close_span[1]:]
            return _convert_sections_to_rows(html)

    # Fallback for Odoo Basic Theme / ThemeStructure (o_layout without o_mail_wrapper_td)
    basic_layout_re = re.compile(
        rf"""<div\b[^>]*class\s*=\s*["'][^"']*\bo_layout\b[^"']*["'][^>]*>{between_wrappers}"""
        r"""(?:<div\b[^>]*class\s*=\s*["'][^"']*\boe_structure\b[^"']*["'][^>]*>)?""",
        re.IGNORECASE | re.DOTALL,
    )
    basic_m = basic_layout_re.search(html)
    if basic_m:
        has_oe_structure = "oe_structure" in basic_m.group(0).lower()
        exp_depth = 2 if has_oe_structure else 1
        close_span = _find_matching_layout_close_span(html, basic_m.end(), expected_depth=exp_depth)
        if close_span:
            inner_body = html[basic_m.end():close_span[0]]
            if "<section" in inner_body.lower():
                wrapped_inner = _convert_sections_to_rows(inner_body)
            else:
                wrapped_inner = f'<tr><td class="vh-section-td" style="padding: 16px 20px; font-family: Arial, Helvetica, sans-serif; vertical-align: top;">{inner_body}</td></tr>'
            return html[:basic_m.start()] + table_open + wrapped_inner + table_close + html[close_span[1]:]

    # Standalone <section> or container/table email templates without o_layout wrapper
    lower_html = html.lower()
    if "<section" in lower_html:
        converted = _convert_sections_to_rows(html)
        return f"{table_open}{converted}{table_close}"
    if any(marker in lower_html for marker in ("<table", 'class="container', "class='container", 'class="row', "class='row")):
        if "o_stacking_wrapper" not in lower_html and "vh-outer-td" not in lower_html:
            return f'{table_open}<tr><td class="vh-section-td" style="padding: 16px 20px; font-family: Arial, Helvetica, sans-serif; vertical-align: top;">{html}</td></tr>{table_close}'

    return html


def _inject_mobile_head_css(html):
    """For full HTML documents, place viewport meta and MOBILE_EMAIL_CSS cleanly in <head>."""
    if not html or "</head>" not in html.lower():
        return html

    # Normalize Odoo's semicolon-separated viewport meta to standard comma-separated syntax
    html = re.sub(
        r"""<meta\b[^>]*name\s*=\s*["']viewport["'][^>]*>""",
        '<meta name="viewport" content="width=device-width, initial-scale=1.0"/>',
        html,
        flags=re.IGNORECASE,
    )
    if 'name="viewport"' not in html.lower() and "name='viewport'" not in html.lower():
        html = re.sub(
            r"(<head\b[^>]*>)",
            r'\1<meta name="viewport" content="width=device-width, initial-scale=1.0"/>',
            html,
            count=1,
            flags=re.IGNORECASE,
        )

    # Remove any duplicate vh-mobile-email-css style blocks (whether in <head> or <body>)
    html = _VH_MOBILE_STYLE_RE.sub("", html)
    style_tag = f'<style id="vh-mobile-email-css" type="text/css">{MOBILE_EMAIL_CSS}</style>'
    return re.sub(r"(</head>)", lambda m: f"{style_tag}{m.group(1)}", html, count=1, flags=re.IGNORECASE)


_QWEB_DIRECTIVE_RE = re.compile(r"<t\b|\bt-(?:if|elif|else|out|esc|foreach|set|call)\s*=", re.IGNORECASE)


def _contains_qweb_directives(html):
    return bool(isinstance(html, str) and _QWEB_DIRECTIVE_RE.search(html))


def _body_html_needs_clean_rebuild(body_arch, body_html):
    """Return True when body_arch has editable o_layout/<section> markup and body_html has Odoo ToInline bloat, stripped QWeb, or outdated mobile layout."""
    if not body_arch or not ("o_mail_wrapper" in body_arch or "o_layout" in body_arch or "<section" in body_arch.lower()):
        return False
    if not body_html:
        return True
    lower_html = body_html.lower()
    lower_without_vh_css = _VH_MOBILE_STYLE_RE.sub("", body_html).lower()
    if any(
        marker in lower_without_vh_css
        for marker in ("design-element", "o_stacking_wrapper", "1320px", "o_converted_col", "<section")
    ):
        return True
    if "t-if=" in body_arch.lower() and "t-if=" not in lower_html:
        return True
    if "vh-outer-td" not in lower_html:
        return True
    if "<colgroup" in body_arch.lower() and "vh-mobile-table" not in lower_html:
        return True
    return False


def _rebuild_clean_body_html_sql(env, rec):
    """Rebuild Gmail-safe QWeb body_html from body_arch via SQL so fields.Html sanitization cannot strip <t> tags."""
    if not isinstance(rec.id, int):
        return False
    source = rec.body_arch or rec.body_html
    if not source:
        return False
    rebuilt = fix_odoo_email_html_for_gmail(source)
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


def _fix_fragment_for_gmail_and_mobile(html):
    html = rewrite_email_image_urls(html)
    html = _DESIGN_ELEMENT_STYLE_RE.sub("", html)
    html = _convert_o_layout_sections_to_gmail_table(html)
    html = _convert_bootstrap_rows_to_tables(html)
    html = _propagate_colgroup_widths(html)
    html = _mark_multicolumn_tables_for_mobile(html)
    html = _harden_gmail_inline_styles(html)
    return html


def fix_odoo_email_html_for_gmail(html):
    if not html:
        return html
    body_match = re.search(r"(<body\b[^>]*>)(.*?)(</body>)", html, re.IGNORECASE | re.DOTALL)
    if body_match and "</head>" in html.lower():
        fixed_body = _fix_fragment_for_gmail_and_mobile(body_match.group(2))
        rebuilt = f"{html[:body_match.start(2)]}{fixed_body}{html[body_match.end(2):]}"
        return _inject_mobile_head_css(rebuilt)
    return _fix_fragment_for_gmail_and_mobile(html)


def _normalize_contacts_language_for_render(env, res_ids):
    if not res_ids:
        return
    try:
        with env.cr.savepoint():
            contacts = env["mailing.contact"].sudo().browse(list(res_ids)).exists()
            for c in contacts:
                if c.x_studio_aetna_language not in ("English", "Spanish"):
                    c.write({"x_studio_aetna_language": normalize_aetna_language(c.x_studio_aetna_language)})
    except Exception as exc:
        _logger.warning("Contact language normalization skipped before render: %s", exc)


def _finalize_rendered_email_html(env, html, contact_rec=None, base_url=""):
    if not isinstance(html, str) or not html:
        return html
    hardened = fix_odoo_email_html_for_gmail(html)
    if contact_rec:
        hardened = _rewrite_sharpspring_landing_links(hardened, contact_rec)
    if base_url and ('"/pipeline_email_marketing/static/' in hardened or "'/pipeline_email_marketing/static/" in hardened):
        hardened = _RELATIVE_STATIC_SRC_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{base_url}{m.group(3)}{m.group(4)}", hardened)
    return hardened


def _get_public_base_url(env):
    try:
        raw_base = (get_config_param(env, "web.base.url") or "").strip().rstrip("/")
        if raw_base.startswith(("http://", "https://")) and "localhost" not in raw_base and "127.0.0.1" not in raw_base:
            return raw_base
    except Exception:
        pass
    return ""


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
                if not mailing.is_template:
                    resolved_internal, resolved_subject = mailing._resolve_mapped_subject_and_internal()
                    updates = {}
                    if resolved_subject and resolved_subject != (mailing.subject or ""):
                        updates["subject"] = resolved_subject
                    if resolved_internal and resolved_internal != (mailing.drip_internal_name or ""):
                        updates["drip_internal_name"] = resolved_internal
                    if updates:
                        mailing.write(updates)
                try:
                    if isinstance(mailing.id, int) and _body_html_needs_clean_rebuild(mailing.body_arch, mailing.body_html):
                        with self.env.cr.savepoint():
                            _rebuild_clean_body_html_sql(self.env, mailing)
                except Exception as exc:
                    _logger.warning("Clean body_html rebuild skipped before send for mailing %s: %s", mailing.id, exc)
                if mailing.mailing_model_real == "mailing.contact":
                    target_ids = res_ids or mailing._get_remaining_recipients()
                    _normalize_contacts_language_for_render(self.env, target_ids)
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
            _normalize_contacts_language_for_render(self.env, res_ids)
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
            base_url = _get_public_base_url(self.env)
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
                    res[rec_id] = _finalize_rendered_email_html(
                        self.env,
                        val,
                        contact_rec=contacts_by_id.get(rec_id),
                        base_url=base_url,
                    )
        return res

    def action_fix_gmail_layout(self):
        updated = 0
        for rec in self:
            source = rec.body_arch or rec.body_html or ""
            if not source:
                continue
            if _contains_qweb_directives(source):
                if _rebuild_clean_body_html_sql(self.env, rec):
                    updated += 1
                continue
            fixed = fix_odoo_email_html_for_gmail(source)
            if fixed != rec.body_html:
                rec.write({"body_html": fixed})
                updated += 1
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Mobile & Gmail Layout Updated"),
                "message": _("%d mailing(s) hardened for mobile devices and Gmail.") % updated,
                "type": "success",
                "sticky": False,
            },
        }


class MailComposeMessageMobileMixin(models.TransientModel):
    _inherit = "mail.compose.message"

    def _prepare_mail_values(self, res_ids):
        if self._is_mass_mailing() and self.model == "mailing.contact" and res_ids:
            _normalize_contacts_language_for_render(self.env, res_ids)
        mail_values_all = super()._prepare_mail_values(res_ids)
        if not self._is_mass_mailing():
            return mail_values_all
        base_url = _get_public_base_url(self.env)
        contacts_by_id = {}
        if self.model == "mailing.contact" and res_ids:
            try:
                contacts_by_id = {
                    c.id: c
                    for c in self.env["mailing.contact"].sudo().browse(list(res_ids)).exists()
                }
            except Exception:
                contacts_by_id = {}
        for res_id, mail_values in mail_values_all.items():
            body_html = mail_values.get("body_html")
            if isinstance(body_html, str) and body_html:
                mail_values["body_html"] = _finalize_rendered_email_html(
                    self.env,
                    body_html,
                    contact_rec=contacts_by_id.get(res_id),
                    base_url=base_url,
                )
        return mail_values_all


class MailingMailingTestSubjectMixin(models.TransientModel):
    _inherit = "mailing.mailing.test"

    def _compute_mailing_preview(self):
        super()._compute_mailing_preview()
        base_url = _get_public_base_url(self.env)
        for record in self:
            mailing = record.mass_mailing_id
            if not mailing:
                continue
            _, resolved_subject = mailing._resolve_mapped_subject_and_internal()
            if resolved_subject and resolved_subject != (mailing.subject or "") and "{{" not in resolved_subject and "<t" not in resolved_subject:
                record.subject = resolved_subject
            if not record.preview_record_ref and isinstance(record.body_html, str) and record.body_html:
                record.body_html = _finalize_rendered_email_html(self.env, record.body_html, base_url=base_url)
