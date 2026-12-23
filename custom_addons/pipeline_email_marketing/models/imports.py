import base64
import csv
import io
import logging
import re
from datetime import datetime
from odoo import api, fields, models, _
from odoo.exceptions import UserError
from .mailing_contact import normalize_aetna_language as _normalize_language

_logger = logging.getLogger(__name__)


def _decode_bytes(data):
    if data[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
        raise UserError(_("The uploaded file appears to be an Excel/ZIP archive (.xlsx), not a CSV file. Please export it as CSV and re-upload."))
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _decode_binary_to_text(binary):
    if not binary:
        return ""
    if hasattr(binary, "content"):
        raw = binary.content
    elif isinstance(binary, memoryview):
        raw = bytes(binary)
    elif isinstance(binary, str):
        if binary.startswith("data:") and "," in binary:
            binary = binary.split(",", 1)[1]
        if "," in binary or ";" in binary:
            return binary
        try:
            raw = base64.b64decode(binary.strip())
        except Exception:
            return binary
    else:
        raw = bytes(binary)

    if raw.startswith(b"data:") and b"," in raw:
        raw = raw.split(b",", 1)[1]

    if b"," in raw or b";" in raw:
        return _decode_bytes(raw)

    try:
        decoded = base64.b64decode(raw.strip())
        return _decode_bytes(decoded)
    except UserError:
        raise
    except Exception:
        pass

    return _decode_bytes(raw)


def _read_csv(binary):
    try:
        text = _decode_binary_to_text(binary)
    except UserError:
        raise
    except Exception as exc:
        raise UserError(_("Could not decode CSV: %s") % exc)
    if not text:
        raise UserError(_("The CSV file is empty."))
    if csv.field_size_limit() < 10 * 1024 * 1024:
        csv.field_size_limit(10 * 1024 * 1024)
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""))
        if not reader.fieldnames:
            raise UserError(_("CSV has no header row."))
        return [
            {(k or "").strip(): (v or "").strip() for k, v in row.items() if k is not None}
            for row in reader
        ]
    except csv.Error as exc:
        raise UserError(_("Could not parse CSV: %s") % exc)


def _get(row, *keys):
    lookup = {k.strip().lower(): v for k, v in row.items()}
    for key in keys:
        value = lookup.get(key.lower())
        if value:
            return value.strip()
    return ""


def _as_date(value):
    if not value:
        return False
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(value[:10], fmt).date()
        except ValueError:
            pass
    raise ValueError("Invalid date: %s" % value)


def _get_or_create_list(env, name):
    clean_name = (name or "").strip()
    if not clean_name:
        return env["mailing.list"]
    List = env["mailing.list"].sudo()
    rec = List.search([("name", "=", clean_name)], limit=1)
    if not rec:
        rec = List.search([("name", "=ilike", clean_name)], limit=1)
    if not rec:
        rec = List.create({"name": clean_name})
    return rec


_COUNTRY_ALIAS_CODES = {
    "usa": "US",
    "u.s.": "US",
    "u.s.a.": "US",
    "united states of america": "US",
    "uk": "GB",
    "u.k.": "GB",
    "great britain": "GB",
    "england": "GB",
    "scotland": "GB",
    "wales": "GB",
    "uae": "AE",
    "u.a.e.": "AE",
    "hong kong sar": "HK",
    "russia": "RU",
    "turkey": "TR",
    "czechia": "CZ",
    "viet nam": "VN",
    "republic of korea": "KR",
    "korea, republic of": "KR",
    "holland": "NL",
    "the netherlands": "NL",
}


_US_CA_COUNTRY_NAMES = frozenset({
    "us", "usa", "u.s.", "u.s.a.", "united states", "united states of america",
    "ca", "can", "canada",
})


def _bool_csv(value):
    if not value:
        return None
    low = str(value).strip().lower()
    if low in ("1", "true", "yes", "y", "on"):
        return True
    if low in ("0", "false", "no", "n", "off"):
        return False
    return None


def _resolve_registration_location_us_or_canada(row, country, country_rec):
    """Default Location US or Canada? to True on registration imports unless explicitly False or non-US/CA."""
    explicit = _bool_csv(_get(
        row,
        "location us or canada?",
        "location us or canada",
        "x_studio_location_us_or_canada",
        "x_drip_location_qualified",
    ))
    if explicit is not None:
        return explicit
    if not country or not country.strip():
        return True
    if country_rec and getattr(country_rec, "code", None) in ("US", "CA"):
        return True
    return country.strip().lower() in _US_CA_COUNTRY_NAMES


def _resolve_country(env, raw_country):
    """Match a CSV country string (name, ISO-2 code, or common alias) to Odoo's res.country."""
    clean = (raw_country or "").strip()
    if not clean:
        return env["res.country"]
    Country = env["res.country"].sudo()
    low = clean.lower()
    alias_code = _COUNTRY_ALIAS_CODES.get(low)
    if alias_code:
        rec = Country.search([("code", "=", alias_code)], limit=1)
        if rec:
            return rec
    if len(clean) == 2 and clean.isalpha():
        rec = Country.search([("code", "=", clean.upper())], limit=1)
        if rec:
            return rec
    rec = Country.search([("name", "=ilike", clean)], limit=1)
    if rec:
        return rec
    return Country.browse()


def _product_candidates(code):
    """Generate ordered normalized lookup candidates for a single CSV product code."""
    clean = (code or "").strip()
    if not clean:
        return []
    candidates = [clean]
    # Support Odoo display_name exports such as "002 (prod-002)"
    paren = re.match(r"^(.+?)\s*\(([^)]+)\)$", clean)
    if paren:
        candidates.extend([paren.group(2).strip(), paren.group(1).strip()])

    expanded = []
    for cand in candidates:
        if cand and cand not in expanded:
            expanded.append(cand)
        # Strip client prefix before prod- (e.g. "aetna-prod-002" -> "prod-002")
        m_prod = re.match(r"^[a-z0-9_]+-(prod-.+)$", cand, re.I)
        if m_prod:
            stripped_prod = m_prod.group(1).strip()
            if stripped_prod not in expanded:
                expanded.append(stripped_prod)
        # Extract short code after prod- or trailing hyphen (e.g. "aetna-prod-002" -> "002")
        m_short = re.match(r"^(?:[a-z0-9_]+-)*prod-([a-z0-9_]+)$", cand, re.I)
        if m_short:
            short = m_short.group(1).strip()
            if short not in expanded:
                expanded.append(short)
        elif "-" in cand and " " not in cand and ")" not in cand:
            stripped = cand.split("-", 1)[1].strip()
            if stripped and stripped not in expanded:
                expanded.append(stripped)
            tail = cand.rsplit("-", 1)[-1].strip()
            if tail and tail not in expanded:
                expanded.append(tail)
        if cand.isdigit() and len(cand) < 3:
            padded = cand.zfill(3)
            if padded not in expanded:
                expanded.append(padded)
            prod_padded = f"prod-{padded}"
            if prod_padded not in expanded:
                expanded.append(prod_padded)
    return expanded


def _resolve_product_mappings(env, product_raw, cohort="", create_missing=False):
    """Resolve comma/semicolon-separated product codes to the x_studio_products_2 comodel."""
    Contact = env["mailing.contact"].sudo()
    target_model = (
        Contact._fields["x_studio_products_2"].comodel_name
        if "x_studio_products_2" in Contact._fields
        else "drip.product.mapping"
    )
    Product = env[target_model].sudo()
    if not product_raw:
        return Product
    val_field = next((f for f in ("product_value", "x_studio_product_value") if f in Product._fields), None)
    name_field = next((f for f in ("name", "x_name") if f in Product._fields), "name")

    matched = Product
    for raw_code in [c.strip() for c in re.split(r"[,;]+", product_raw) if c.strip()]:
        found = Product
        cands = _product_candidates(raw_code)
        for cand in cands:
            if val_field:
                dom = ["|", (val_field, "=ilike", cand), (name_field, "=ilike", cand)]
            else:
                dom = [(name_field, "=ilike", cand)]
            found = Product.search(dom, limit=1)
            if found:
                break
        if not found and val_field:
            for cand in cands:
                found = Product.search(
                    ["|", (val_field, "=ilike", f"%-{cand}"), (val_field, "=ilike", f"%-prod-{cand}")],
                    limit=1,
                )
                if found:
                    break
        if not found and create_missing:
            create_vals = {name_field: raw_code}
            if val_field:
                create_vals[val_field] = raw_code
            if "cohort_name" in Product._fields and cohort:
                create_vals["cohort_name"] = cohort
            found = Product.create(create_vals)
        if found:
            matched |= found
    return matched


class DripEligibilityImport(models.Model):
    _name = "drip.eligibility.import"
    _description = "Eligibility Member Import"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "sequence asc, id desc"

    name = fields.Char(string="Batch Name", required=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(string="Sequence", default=10)
    import_file = fields.Binary(string="CSV Import File", attachment=True)
    import_filename = fields.Char(string="Import Filename")
    target_mailing_list_id = fields.Many2one(
        "mailing.list",
        string="Override Target Mailing List",
        ondelete="set null",
        help="Optional explicit mailing list. If blank, creates/reuses a list matching List Name Pattern.",
    )
    list_name_pattern = fields.Char(
        string="Batch List Name Pattern",
        default="Eligible Members {launch_date}",
        help="Supports {launch_date} and {batch_name}. Ignored when Override Target Mailing List is set.",
    )
    apply_list_rules = fields.Boolean(
        string="Apply Configured Mailing List Rules",
        default=True,
        help="Evaluate active Mailing List Rules (with Auto-Apply During Imports enabled) for every imported contact.",
    )
    import_status = fields.Selection(
        [("Draft", "Draft"), ("Processing", "Processing"), ("Completed", "Completed"), ("Error", "Error")],
        string="Import Status",
        default="Draft",
        required=True,
    )
    total_records = fields.Integer(string="Total Records", readonly=True)
    processed_records = fields.Integer(string="Processed Records", readonly=True)
    created_contacts = fields.Integer(string="Created Contacts", readonly=True)
    updated_contacts = fields.Integer(string="Updated Contacts", readonly=True)
    error_message = fields.Text(string="Error Log", readonly=True)

    def action_process_import(self):
        Contact = self.env["mailing.contact"].sudo()
        ListRule = self.env["drip.mailing.list.rule"].sudo()
        Product = self.env["drip.product.mapping"].sudo()

        for rec in self:
            if not rec.import_file:
                raise UserError(_("Upload an eligibility CSV first."))
            rows = _read_csv(rec.import_file)
            created = updated = processed = 0
            errors = []
            rec.write({
                "import_status": "Processing",
                "total_records": len(rows),
                "processed_records": 0,
                "created_contacts": 0,
                "updated_contacts": 0,
                "error_message": False,
            })

            for index, row in enumerate(rows, start=2):
                try:
                    with self.env.cr.savepoint():
                        email = _get(row, "email", "client email", "id").lower()
                        if not email:
                            raise ValueError("Email is required")
                        first = _get(row, "x_drip_first_name", "first_name", "first name", "first", "x_studio_first_name")
                        last = _get(row, "x_drip_last_name", "last_name", "last name", "last", "surname", "x_studio_last_name")
                        name = _get(row, "name") or f"{first} {last}".strip() or email
                        cohort = _get(row, "x_drip_cohort_group", "cohort_group", "cohort group", "cohort", "x_studio_cohort_group")
                        lang = _normalize_language(_get(row, "x_drip_language", "preferred_language", "language", "x_studio_aetna_language", "aetna language"))
                        access = _get(row, "x_drip_access_code", "access_code", "client code", "access code", "x_studio_aetna_access_code", "aetna access code")
                        member_id = _get(row, "x_drip_member_id", "member_id", "member id", "x_studio_member_id")
                        eff_date = _as_date(_get(row, "x_drip_member_effective_date", "effective_date", "effective date", "x_studio_member_effective_date", "member effective date"))
                        launch_date = _as_date(_get(row, "x_drip_launch_date", "launch_date", "launch date", "x_studio_launch_date"))
                        country = _get(row, "x_drip_country", "country")
                        country_rec = _resolve_country(self.env, country)
                        sub_client = _get(row, "x_studio_sub_client", "sub-client", "sub_client", "sub client", "company name")
                        sub_group = _get(row, "x_studio_sub_group", "sub group", "sub_group")
                        product_raw = _get(row, "products", "product code", "product_code", "product", "x_drip_product_ids", "x_studio_products_2")
                        is_unsub = _get(row, "isunsub", "unsubscribed", "opt_out").lower() in ("1", "true", "yes")

                        products = _resolve_product_mappings(self.env, product_raw, cohort=cohort)
                        if not cohort:
                            for p in products:
                                if getattr(p, "cohort_name", False):
                                    cohort = p.cohort_name
                                    break

                        vals = {
                            "name": name,
                            "email": email,
                            "x_studio_first_name": first,
                            "x_studio_last_name": last,
                            "x_studio_aetna_language": lang,
                            "x_studio_aetna_access_code": access,
                            "x_studio_member_id": member_id,
                            "x_studio_member_effective_date": eff_date,
                            "x_studio_cohort_group": cohort or False,
                            "x_studio_launch_date": launch_date,
                            "country_id": country_rec.id if country_rec else None,
                            "x_drip_country": country_rec.name if country_rec else country,
                            "x_studio_sub_client": sub_client,
                            "x_studio_sub_group": sub_group,
                            "x_studio_vhealth_contact": True,
                            "x_studio_aetna_member_status": "Eligible",
                        }
                        if products:
                            vals["x_studio_products_2"] = [(4, p.id) for p in products]
                            if "x_studio_products" in Contact._fields:
                                vals["x_studio_products"] = True
                        vals = {k: v for k, v in vals.items() if v is not None and v != ""}

                        contact = Contact.search([("email", "=ilike", email)], limit=1)
                        if contact:
                            contact.write(vals)
                            updated += 1
                        else:
                            contact = Contact.create(vals)
                            created += 1

                        launch_label = vals.get("x_studio_launch_date") or fields.Date.context_today(rec)
                        if rec.target_mailing_list_id:
                            target_lists = rec.target_mailing_list_id
                        else:
                            pattern = (rec.list_name_pattern or "Eligible Members {launch_date}").strip()
                            list_name = pattern.format(launch_date=launch_label, batch_name=rec.name)
                            target_lists = _get_or_create_list(self.env, list_name)

                        for p in products:
                            if p.target_mailing_list_id:
                                target_lists |= p.target_mailing_list_id

                        if target_lists:
                            contact.write({"list_ids": [(4, lst.id) for lst in target_lists]})
                        if rec.apply_list_rules:
                            added_rule_lists = ListRule._sync_contact_membership(contact)
                            target_lists |= added_rule_lists

                        subs = getattr(contact, "subscription_ids", None) or getattr(contact, "subscription_list_ids", None)
                        if is_unsub and subs:
                            subs.filtered(lambda s: s.list_id in target_lists).write({"opt_out": True})
                    processed += 1
                except Exception as exc:
                    errors.append("Row %s: %s" % (index, exc))
                    _logger.exception("Eligibility import row failed")
                rec.write({"processed_records": processed, "created_contacts": created, "updated_contacts": updated})

            rec.write({
                "import_status": "Error" if errors else "Completed",
                "error_message": "\n".join(errors),
            })
        return True


class DripRegistrationImport(models.Model):
    _name = "drip.registration.import"
    _description = "Member Registration Import"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "sequence asc, id desc"

    name = fields.Char(string="Batch Name", required=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(string="Sequence", default=10)
    import_file = fields.Binary(string="CSV Import File", attachment=True)
    import_filename = fields.Char(string="Import Filename")
    apply_list_rules = fields.Boolean(string="Apply Configured Mailing List Rules", default=True)
    push_to_gsheet = fields.Boolean(
        string="Queue & Sync to Google Sheets",
        default=True,
        help="When enabled, creates outgoing sync queue records and triggers active Push rules.",
    )
    gsheet_sync_rule_id = fields.Many2one(
        "drip.gsheet.sync.rule",
        string="Target Google Sheet Push Rule",
        domain="[('direction', 'in', ('push', 'bidirectional')), ('active', '=', True)]",
        ondelete="set null",
        help="Optional specific Google Sheet sync rule for pushing imported registrations.",
    )
    import_status = fields.Selection(
        [("draft", "Draft"), ("processing", "Processing"), ("completed", "Completed"), ("error", "Error")],
        string="Import Status",
        default="draft",
        required=True,
    )
    total_records = fields.Integer(string="Total Records", readonly=True)
    processed_records = fields.Integer(string="Processed Records", readonly=True)
    created_contacts = fields.Integer(string="Created Contacts", readonly=True)
    updated_contacts = fields.Integer(string="Updated Contacts", readonly=True)
    error_records = fields.Integer(string="Error Records", readonly=True)
    error_message = fields.Text(string="Error Log", readonly=True)
    import_result = fields.Text(string="Import Summary", readonly=True)

    def action_process_import(self):
        Contact = self.env["mailing.contact"].sudo()
        Product = self.env["drip.product.mapping"].sudo()
        ListRule = self.env["drip.mailing.list.rule"].sudo()
        Queue = self.env["drip.gsheet.queue"].sudo()

        for rec in self:
            if not rec.import_file:
                raise UserError(_("Upload a registration CSV first."))
            rows = _read_csv(rec.import_file)
            created = updated = processed = 0
            errors = []
            rec.write({
                "import_status": "processing",
                "total_records": len(rows),
                "processed_records": 0,
                "created_contacts": 0,
                "updated_contacts": 0,
                "error_records": 0,
                "error_message": False,
            })

            for index, row in enumerate(rows, start=2):
                try:
                    with self.env.cr.savepoint():
                        email = _get(row, "client email", "email", "id").lower()
                        if not email:
                            raise ValueError("Email is required")

                        code_raw = _get(row, "products", "product code", "product_code", "product", "x_drip_product_ids", "x_studio_products_2")
                        products = _resolve_product_mappings(self.env, code_raw)
                        cohorts = []
                        extra_lists = self.env["mailing.list"]
                        for p in products:
                            if getattr(p, "cohort_name", False):
                                cohorts.append(p.cohort_name)
                            if getattr(p, "target_mailing_list_id", False):
                                extra_lists |= p.target_mailing_list_id

                        explicit_cohort = _get(row, "cohort", "cohort_group", "cohort group", "x_drip_cohort_group", "x_studio_cohort_group")
                        cohort = explicit_cohort or (" + ".join(dict.fromkeys(cohorts)) if cohorts else "")

                        first = _get(row, "client name", "first_name", "first name", "first", "x_drip_first_name", "x_studio_first_name")
                        surname = _get(row, "client surname", "last_name", "last name", "surname", "x_drip_last_name", "x_studio_last_name")
                        if surname and first.lower().endswith(" " + surname.lower()):
                            first = first[:-(len(surname) + 1)].strip()
                        name = _get(row, "name") or f"{first} {surname}".strip() or email

                        access_code = _get(row, "client code", "access_code", "access code", "x_drip_access_code", "x_studio_aetna_access_code")
                        gender = _get(row, "client gender", "gender", "x_drip_gender", "x_studio_gender")
                        language = _normalize_language(_get(row, "client language", "language", "x_drip_language", "x_studio_aetna_language"))
                        dob = _as_date(_get(row, "client dob", "dob", "x_drip_dob", "x_studio_dob"))
                        reg_date_str = _get(row, "client created date", "registration_date", "registration date", "x_drip_registration_date", "x_studio_registration_date")
                        reg_date = _as_date(reg_date_str)
                        phone = _get(row, "client prefix & phone", "phone", "mobile", "x_drip_phone")
                        country = _get(row, "client country", "country", "x_drip_country")
                        country_rec = _resolve_country(self.env, country)
                        sub_client = _get(row, "x_studio_sub_client", "sub-client", "sub_client", "sub client", "company name")
                        sub_group = _get(row, "x_studio_sub_group", "sub group", "sub_group")

                        vals = {
                            "name": name,
                            "email": email,
                            "x_studio_first_name": first,
                            "x_studio_last_name": surname,
                            "x_studio_aetna_access_code": access_code,
                            "x_studio_gender": gender,
                            "x_studio_aetna_language": language,
                            "x_studio_dob": dob,
                            "x_studio_registration_date": reg_date,
                            "x_drip_phone": phone,
                            "country_id": country_rec.id if country_rec else None,
                            "x_drip_country": country_rec.name if country_rec else country,
                            "x_studio_sub_client": sub_client,
                            "x_studio_sub_group": sub_group,
                            "x_studio_location_us_or_canada": _resolve_registration_location_us_or_canada(row, country, country_rec),
                            "x_studio_vhealth_contact": True,
                            "x_studio_app_registered": "Yes",
                            "x_studio_app_unique_registered": "Yes",
                            "x_studio_aetna_status_live": True,
                            "x_studio_cohort_group": cohort,
                        }
                        if products:
                            vals["x_studio_products_2"] = [(4, p.id) for p in products]
                            if "x_studio_products" in Contact._fields:
                                vals["x_studio_products"] = True
                        vals = {k: v for k, v in vals.items() if v is not None and v != ""}

                        contact = Contact.search([("email", "=ilike", email)], limit=1)
                        if contact:
                            contact.write(vals)
                            updated += 1
                        else:
                            contact = Contact.create(vals)
                            created += 1

                        if extra_lists:
                            contact.write({"list_ids": [(4, lst.id) for lst in extra_lists]})
                        if rec.apply_list_rules:
                            ListRule._sync_contact_membership(contact)

                        if rec.push_to_gsheet:
                            dup = Queue.search([
                                ("email", "=ilike", email),
                                ("registration_date", "=", reg_date_str),
                                ("access_code", "=", access_code),
                                ("sent", "=", False),
                            ], limit=1)
                            if not dup:
                                Queue.create({
                                    "sync_rule_id": rec.gsheet_sync_rule_id.id if rec.gsheet_sync_rule_id else False,
                                    "contact_id": contact.id,
                                    "email": email,
                                    "registration_date": reg_date_str,
                                    "phone": phone,
                                    "access_code": access_code,
                                })
                    processed += 1
                except Exception as exc:
                    errors.append("Row %s (%s): %s" % (index, _get(row, "client email", "email"), exc))
                    _logger.exception("Registration import row failed")
                rec.write({
                    "processed_records": processed,
                    "created_contacts": created,
                    "updated_contacts": updated,
                    "error_records": len(errors),
                })

            gs_sent = gs_errors = 0
            if rec.push_to_gsheet:
                try:
                    gs_sent, gs_errors = Queue._cron_send_queue(limit=500)
                except Exception as exc:
                    _logger.warning("Auto Google Sheets queue sync skipped/failed: %s", exc)

            summary = _("Processed %s of %s rows; created %s; updated %s; errors %s. Google Sheets: %s sent, %s errors.") % (
                processed, len(rows), created, updated, len(errors), gs_sent, gs_errors
            )
            rec.write({
                "import_status": "error" if errors else "completed",
                "error_message": "\n".join(errors),
                "import_result": summary,
            })
        return True


def _match_selection(Model, field_name, raw_val):
    if not raw_val or field_name not in Model._fields:
        return None
    field = Model._fields[field_name]
    selection = field.selection(Model) if callable(field.selection) else field.selection
    target = str(raw_val).strip().lower()
    for key, label in selection or []:
        if str(key).strip().lower() == target or str(label).strip().lower() == target:
            return key
    return None


class DripGlobalContactImport(models.Model):
    _name = "drip.global.contact.import"
    _description = "Global Contact Import (SharpSpring / Standard CSV)"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"

    name = fields.Char(string="Batch Name", required=True)
    active = fields.Boolean(default=True)
    import_file = fields.Binary(string="CSV Import File", attachment=True)
    import_filename = fields.Char(string="Import Filename")

    blacklist_unsubscribed = fields.Boolean(
        string="Blacklist Unsubscribed Emails (Is Unsubscribed = 1)",
        default=True,
        help="Adds globally unsubscribed emails to Odoo Mail Blacklist and logs Unsubscribe Reason(s) so no future campaign emails them.",
    )
    blacklist_hard_bounced = fields.Boolean(
        string="Blacklist Hard Bounced Emails",
        default=True,
        help="Adds emails flagged as Hard Bounced to Odoo Mail Blacklist to protect sender reputation.",
    )
    create_missing_products = fields.Boolean(
        string="Auto-Create Missing Product Mappings",
        default=False,
        help="When enabled, unknown product codes from the Products column create new Product & Cohort Mapping records automatically.",
    )
    apply_list_rules = fields.Boolean(
        string="Apply Mailing List Rules",
        default=False,
        help="Leave unchecked for a pure global contact import without automatic mailing list assignment.",
    )
    mark_program_contacts = fields.Boolean(
        string="Flag vHealth Program Contacts Automatically",
        default=True,
        help="Marks Program Contact when Client, Cohort Group, Access Code, or Products is present in the row.",
    )

    import_status = fields.Selection(
        [("draft", "Draft"), ("processing", "Processing"), ("completed", "Completed"), ("error", "Error")],
        string="Import Status",
        default="draft",
        required=True,
    )
    total_records = fields.Integer(string="Total Records", readonly=True)
    processed_records = fields.Integer(string="Processed Records", readonly=True)
    created_contacts = fields.Integer(string="Created Contacts", readonly=True)
    updated_contacts = fields.Integer(string="Updated Contacts", readonly=True)
    blacklisted_count = fields.Integer(string="Blacklisted / Suppressed", readonly=True)
    error_records = fields.Integer(string="Error Records", readonly=True)
    import_result = fields.Text(string="Import Summary", readonly=True)
    error_message = fields.Text(string="Error Log", readonly=True)

    def action_process_import(self):
        from odoo import tools
        Contact = self.env["mailing.contact"].sudo()
        Product = self.env["drip.product.mapping"].sudo()
        ListRule = self.env["drip.mailing.list.rule"].sudo()
        Blacklist = self.env["mail.blacklist"].sudo()
        Country = self.env["res.country"].sudo()

        for rec in self:
            if not rec.import_file:
                raise UserError(_("Upload a CSV file first."))
            rows = _read_csv(rec.import_file)
            created = updated = processed = blacklisted = 0
            errors = []
            rec.write({
                "import_status": "processing",
                "total_records": len(rows),
                "processed_records": 0,
                "created_contacts": 0,
                "updated_contacts": 0,
                "blacklisted_count": 0,
                "error_records": 0,
                "error_message": False,
                "import_result": False,
            })

            for index, row in enumerate(rows, start=2):
                try:
                    with self.env.cr.savepoint():
                        raw_email = _get(row, "email", "client email", "email address")
                        norm_email = (tools.email_normalize(raw_email, strict=False) or raw_email or "").strip().lower()
                        if not norm_email or "@" not in norm_email:
                            raise ValueError("Valid Email is required")

                        first = _get(row, "first name", "first_name", "x_studio_first_name", "first")
                        last = _get(row, "last name", "last_name", "x_studio_last_name", "surname", "last")
                        full_name = _get(row, "name", "contact name") or f"{first} {last}".strip() or norm_email
                        company = _get(row, "company name", "company")
                        sub_client = _get(row, "sub-client", "x_studio_sub_client", "sub_client", "sub client") or company
                        sub_group = _get(row, "sub group", "x_studio_sub_group", "sub_group")
                        phone = _get(row, "mobile phone", "phone number", "phone", "mobile", "x_drip_phone")
                        country_raw = _get(row, "country", "x_drip_country")
                        country_rec = _resolve_country(self.env, country_raw)

                        cohort = _get(row, "cohort group", "cohort_group", "cohort", "x_studio_cohort_group")
                        product_raw = _get(row, "products", "product code", "product_code", "product", "x_drip_product_ids", "x_studio_products_2")
                        products = _resolve_product_mappings(
                            self.env,
                            product_raw,
                            cohort=cohort,
                            create_missing=rec.create_missing_products,
                        )
                        if not cohort and products:
                            cohorts = [p.cohort_name for p in products if getattr(p, "cohort_name", False)]
                            if cohorts:
                                cohort = " + ".join(dict.fromkeys(cohorts))

                        lang_raw = _get(row, "aetna language", "language", "preferred_language", "x_studio_aetna_language")
                        access_code = _get(row, "aetna - access code", "access code", "access_code", "x_studio_aetna_access_code")
                        aetna_id = _get(row, "aetna id", "x_studio_aetna_id")
                        member_id = _get(row, "member id", "member_id", "x_studio_member_id")
                        eff_date = _as_date(_get(row, "member effective date", "effective date", "effective_date", "x_studio_member_effective_date"))
                        launch_date = _as_date(_get(row, "launch date", "launch_date", "x_studio_launch_date"))
                        reg_date = _as_date(_get(row, "registration date", "registration_date", "x_studio_registration_date"))
                        dob = _as_date(_get(row, "dob", "x_studio_dob"))

                        vals = {
                            "name": full_name,
                            "first_name": first,
                            "last_name": last,
                            "x_studio_first_name": first,
                            "x_studio_last_name": last,
                            "company_name": company or sub_client,
                            "email": norm_email,
                            "country_id": country_rec.id if country_rec else None,
                            "x_drip_country": country_rec.name if country_rec else country_raw,
                            "x_drip_phone": phone,
                            "x_studio_sub_client": sub_client,
                            "x_studio_sub_group": sub_group,
                            "x_studio_cohort_group": cohort,
                            "x_studio_aetna_access_code": access_code,
                            "x_studio_aetna_id": aetna_id,
                            "x_studio_member_id": member_id,
                            "x_studio_member_effective_date": eff_date,
                            "x_studio_launch_date": launch_date,
                            "x_studio_registration_date": reg_date,
                            "x_studio_dob": dob,
                            "x_studio_gender": _get(row, "gender", "x_studio_gender"),
                            "x_studio_1st_email_non_email": _get(row, "1st email - non-email", "x_studio_1st_email_non_email"),
                            "x_studio_primary_member_first_name": _get(row, "primary member first name"),
                            "x_studio_dependent_first_name": _get(row, "dependent first name"),
                            "x_studio_dependent_email": _get(row, "dependent email"),
                            "x_studio_dependent_mobile_number": _get(row, "dependent mobile number"),
                            "x_studio_family_invite_form_url": _get(row, "family invite form url"),
                        }
                        if lang_raw:
                            vals["x_studio_aetna_language"] = _normalize_language(lang_raw)

                        # Boolean fields (set only when explicitly present in CSV)
                        bool_map = {
                            "x_studio_aetna_status_live": _get(row, "aetna status live?"),
                            "x_studio_location_us_or_canada": _get(row, "location us or canada?"),
                            "x_studio_check_for_engagement": _get(row, "check for engagement"),
                            "x_studio_not_registered_anymore": _get(row, "not registered anymore"),
                            "x_studio_send_launch_sms": _get(row, "send launch sms"),
                            "x_studio_created_date_import": _get(row, "created date import"),
                            "x_studio_is_dependent_from_invite_form": _get(row, "is dependent from invite form?"),
                            "x_studio_vhealth90": _get(row, "vhealth90"),
                            "x_studio_registered_manual_action": _get(row, "registered - manual action"),
                            "x_studio_sms_stop_opted_out": _get(row, "sms - stop opted-out"),
                        }
                        for fname, raw_b in bool_map.items():
                            parsed_b = _bool_csv(raw_b)
                            if parsed_b is not None:
                                vals[fname] = parsed_b

                        explicit_consent_raw = _get(row, "family member - explicit consent")
                        if explicit_consent_raw:
                            sel_ec = _match_selection(Contact, "x_studio_family_member_explicit_consent_1", explicit_consent_raw)
                            if sel_ec:
                                vals["x_studio_family_member_explicit_consent_1"] = sel_ec
                            bool_ec = _bool_csv(explicit_consent_raw)
                            if bool_ec is not None:
                                vals["x_studio_family_member_explicit_consent"] = bool_ec

                        # Selection fields matched safely by key or label
                        sel_map = {
                            "x_studio_client": _get(row, "client"),
                            "x_studio_app_registered": _get(row, "app - registered"),
                            "x_studio_app_unique_registered": _get(row, "app - unique registered"),
                            "x_studio_are_you_registered_with_vhealth_by_aetna": _get(row, "are you registered with vhealth by aetna?"),
                            "x_studio_nationality": _get(row, "nationality"),
                            "x_studio_member_type": _get(row, "member type"),
                            "x_studio_family_status": _get(row, "family status"),
                            "x_studio_do_you_have_children": _get(row, "do you have children?"),
                            "x_studio_what_is_your_marital_status": _get(row, "what is your marital status?"),
                            "x_studio_status": _get(row, "status"),
                            "x_studio_aetna_email_template": _get(row, "aetna - email template"),
                            "x_studio_aetna_consultation": _get(row, "[aetna] consultation"),
                            "x_studio_aetna_consultation_video": _get(row, "[aetna] consultation - video"),
                            "x_studio_aetna_consultation_call_back": _get(row, "[aetna] consultation - call back"),
                            "x_studio_invalid_phone_number": _get(row, "invalid phone number"),
                            "x_studio_sms_launch_no": _get(row, "sms launch no."),
                            "x_studio_sms_status_report": _get(row, "sms status report"),
                        }
                        for fname, raw_s in sel_map.items():
                            matched = _match_selection(Contact, fname, raw_s)
                            if matched is not None:
                                vals[fname] = matched

                        if products:
                            vals["x_studio_products_2"] = [(4, p.id) for p in products]
                            if "x_studio_products" in Contact._fields:
                                vals["x_studio_products"] = True

                        if rec.mark_program_contacts and any((vals.get("x_studio_client"), cohort, access_code, products)):
                            vals["x_studio_vhealth_contact"] = True

                        # Preserve explicit False booleans while dropping blank strings/None so updates don't wipe fields
                        clean_vals = {
                            k: v for k, v in vals.items()
                            if v is not None and v != ""
                        }

                        contact_model = Contact if rec.apply_list_rules else Contact.with_context(skip_drip_workflows=True, skip_drip_list_rules=True)
                        contact = contact_model.search([("email", "=ilike", norm_email)], limit=1)
                        if contact:
                            contact.write(clean_vals)
                            updated += 1
                        else:
                            contact = contact_model.create(clean_vals)
                            created += 1

                        bounce_raw = _get(row, "number of bounces")
                        if bounce_raw.isdigit() and int(bounce_raw) > 0 and "message_bounce" in Contact._fields:
                            if contact.message_bounce < int(bounce_raw):
                                contact.write({"message_bounce": int(bounce_raw)})

                        if rec.apply_list_rules:
                            ListRule._sync_contact_membership(contact)

                        # Global suppression for SharpSpring Is Unsubscribed / Hard Bounced Email Address
                        is_unsub = _bool_csv(_get(row, "is unsubscribed", "unsubscribed", "opt_out")) is True
                        hard_bounce_raw = _get(row, "hard bounced email address")
                        is_hard_bounce = _bool_csv(hard_bounce_raw) is True or (
                            bool(hard_bounce_raw) and _bool_csv(hard_bounce_raw) is None
                        )

                        suppress_reasons = []
                        if rec.blacklist_unsubscribed and is_unsub:
                            unsub_r = _get(row, "unsubscribe reason(s)")
                            unsub_other = _get(row, "unsubscribe reason other")
                            reason_txt = " / ".join([x for x in (unsub_r, unsub_other) if x])
                            suppress_reasons.append(
                                f"SharpSpring Is Unsubscribed=1 ({reason_txt})" if reason_txt else "SharpSpring Is Unsubscribed=1"
                            )
                            subs = getattr(contact, "subscription_ids", None) or getattr(contact, "subscription_list_ids", None)
                            if subs:
                                subs.filtered(lambda s: not s.opt_out).write({"opt_out": True})

                        if rec.blacklist_hard_bounced and is_hard_bounce:
                            suppress_reasons.append(f"SharpSpring Hard Bounced ({hard_bounce_raw})")

                        if suppress_reasons:
                            Blacklist._add(norm_email, message="; ".join(suppress_reasons))
                            blacklisted += 1

                    processed += 1
                except Exception as exc:
                    errors.append("Row %s (%s): %s" % (index, _get(row, "email", "client email"), exc))
                    _logger.exception("Global contact import row failed")
                rec.write({
                    "processed_records": processed,
                    "created_contacts": created,
                    "updated_contacts": updated,
                    "blacklisted_count": blacklisted,
                    "error_records": len(errors),
                })

            summary = _("Processed %s of %s rows; created %s; updated %s; blacklisted/suppressed %s; errors %s.") % (
                processed, len(rows), created, updated, blacklisted, len(errors)
            )
            rec.write({
                "import_status": "error" if errors else "completed",
                "error_message": "\n".join(errors),
                "import_result": summary,
            })
        return True
