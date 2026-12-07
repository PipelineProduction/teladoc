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
        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin1"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")

    try:
        decoded = base64.b64decode(raw.strip())
        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin1"):
            try:
                return decoded.decode(enc)
            except UnicodeDecodeError:
                continue
    except Exception:
        pass

    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _read_csv(binary):
    try:
        text = _decode_binary_to_text(binary)
    except Exception as exc:
        raise UserError(_("Could not decode CSV: %s") % exc)
    if not text:
        raise UserError(_("The CSV file is empty."))
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise UserError(_("CSV has no header row."))
    return [{(k or "").strip(): (v or "").strip() for k, v in row.items()} for row in reader]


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
                        sub_client = _get(row, "x_studio_sub_client", "sub-client", "sub_client", "sub client", "company name")
                        sub_group = _get(row, "x_studio_sub_group", "sub group", "sub_group")
                        product_raw = _get(row, "product_code", "product", "x_drip_product_ids", "x_studio_products_2")
                        is_unsub = _get(row, "isunsub", "unsubscribed", "opt_out").lower() in ("1", "true", "yes")

                        products = Product
                        if product_raw:
                            for code in [c.strip() for c in re.split(r"[,;]+", product_raw) if c.strip()]:
                                p = Product.search(["|", ("product_value", "=ilike", code), ("name", "=ilike", code)], limit=1)
                                if p:
                                    products |= p
                                    if not cohort and p.cohort_name:
                                        cohort = p.cohort_name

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
                            "x_drip_country": country,
                            "x_studio_sub_client": sub_client,
                            "x_studio_sub_group": sub_group,
                            "x_studio_vhealth_contact": True,
                            "x_studio_aetna_member_status": "Eligible",
                        }
                        if products:
                            vals["x_studio_products_2"] = [(4, p.id) for p in products]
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

                        code_raw = _get(row, "product code", "product_code", "product", "x_drip_product_ids", "x_studio_products_2")
                        products = Product
                        cohorts = []
                        extra_lists = self.env["mailing.list"]
                        if code_raw:
                            codes = [c.strip() for c in re.split(r"[,;]+", code_raw) if c.strip()]
                            for code in codes:
                                p = Product.search(["|", ("product_value", "=ilike", code), ("name", "=ilike", code)], limit=1)
                                if p:
                                    products |= p
                                    if p.cohort_name:
                                        cohorts.append(p.cohort_name)
                                    if p.target_mailing_list_id:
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
                            "x_drip_country": country,
                            "x_studio_sub_client": sub_client,
                            "x_studio_sub_group": sub_group,
                            "x_studio_location_us_or_canada": country.strip().lower() in ("us", "usa", "united states", "canada") if country else False,
                            "x_studio_vhealth_contact": True,
                            "x_studio_app_registered": "Yes",
                            "x_studio_app_unique_registered": "Yes",
                            "x_studio_aetna_status_live": True,
                            "x_studio_cohort_group": cohort,
                        }
                        if products:
                            vals["x_studio_products_2"] = [(4, p.id) for p in products]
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
