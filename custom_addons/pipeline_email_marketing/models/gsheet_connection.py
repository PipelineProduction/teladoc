import base64
import csv
import io
import json
import logging
import re
import time
from urllib.parse import quote

import requests
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from .list_rule import _parse_domain_safely

_logger = logging.getLogger(__name__)

SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
SHEETS_API_BASE = "https://sheets.googleapis.com/v4/spreadsheets"


def _b64url(raw_bytes):
    return base64.urlsafe_b64encode(raw_bytes).rstrip(b"=").decode("ascii")


def _extract_spreadsheet_id(url_or_id):
    text = (url_or_id or "").strip()
    if not text:
        return ""
    match = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", text)
    if match:
        return match.group(1)
    return text


def _col_index_to_letter(idx):
    """Convert 0-based column index to A1 column letter (0 -> A, 25 -> Z, 26 -> AA)."""
    result = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result or "A"


class DripGsheetConnection(models.Model):
    _name = "drip.gsheet.connection"
    _description = "Google Sheet Connection"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "name asc, id asc"

    name = fields.Char(string="Connection Name", required=True, tracking=True)
    active = fields.Boolean(string="Active", default=True)
    auth_type = fields.Selection(
        [
            ("service_account", "Google Service Account (API v4 - Push & Pull)"),
            ("webhook", "Apps Script Webhook URL"),
        ],
        string="Connection Method",
        default="service_account",
        required=True,
        tracking=True,
    )
    spreadsheet_url = fields.Char(
        string="Google Sheet URL or ID",
        help="Paste the full Google Sheets URL or the spreadsheet ID.",
    )
    spreadsheet_id = fields.Char(
        string="Spreadsheet ID",
        compute="_compute_spreadsheet_id",
        store=True,
        readonly=False,
    )
    service_account_json = fields.Text(
        string="Service Account JSON Key",
        help="Paste the JSON credentials downloaded from Google Cloud Console. Share the target Sheet with the displayed Service Account Email as Editor.",
    )
    service_account_email = fields.Char(
        string="Service Account Email (Share Sheet With This)",
        compute="_compute_service_account_email",
        store=True,
    )
    webhook_url = fields.Char(
        string="Webhook URL",
        help="Google Apps Script /exec URL for webhook-based Push or Pull requests.",
    )
    webhook_secret = fields.Char(
        string="Webhook Secret Token",
        help="Optional shared secret sent in the JSON payload ('secret') for Apps Script verification.",
    )
    available_worksheets = fields.Text(
        string="Discovered Worksheets",
        readonly=True,
    )
    last_tested_at = fields.Datetime(string="Last Tested", readonly=True)
    sync_rule_ids = fields.One2many(
        "drip.gsheet.sync.rule",
        "connection_id",
        string="Worksheet Sync Rules",
    )

    @api.depends("spreadsheet_url")
    def _compute_spreadsheet_id(self):
        for rec in self:
            rec.spreadsheet_id = _extract_spreadsheet_id(rec.spreadsheet_url)

    @api.depends("service_account_json")
    def _compute_service_account_email(self):
        for rec in self:
            email = ""
            if rec.service_account_json:
                try:
                    data = json.loads(rec.service_account_json)
                    email = (data.get("client_email") or "").strip()
                except Exception:
                    email = ""
            rec.service_account_email = email

    def _parse_service_account_data(self):
        self.ensure_one()
        if not self.service_account_json:
            raise UserError(_("Service Account JSON Key is empty on connection '%s'.") % self.name)
        try:
            data = json.loads(self.service_account_json)
        except Exception as exc:
            raise UserError(_("Invalid Service Account JSON: %s") % exc)
        if not data.get("client_email") or not data.get("private_key"):
            raise UserError(_("Service Account JSON must include 'client_email' and 'private_key'."))
        return data

    def _mint_jwt_assertion(self, sa_data):
        now = int(time.time())
        header = {"alg": "RS256", "typ": "JWT"}
        claims = {
            "iss": sa_data["client_email"],
            "scope": SHEETS_SCOPE,
            "aud": sa_data.get("token_uri") or GOOGLE_TOKEN_URL,
            "iat": now,
            "exp": now + 3600,
        }
        signing_input = f"{_b64url(json.dumps(header).encode('utf-8'))}.{_b64url(json.dumps(claims).encode('utf-8'))}"
        private_key = load_pem_private_key(sa_data["private_key"].encode("utf-8"), password=None)
        signature = private_key.sign(signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
        return f"{signing_input}.{_b64url(signature)}"

    def _get_google_access_token(self):
        self.ensure_one()
        sa_data = self._parse_service_account_data()
        assertion = self._mint_jwt_assertion(sa_data)
        token_url = sa_data.get("token_uri") or GOOGLE_TOKEN_URL
        resp = requests.post(
            token_url,
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            },
            timeout=20,
        )
        resp.raise_for_status()
        token = (resp.json() or {}).get("access_token")
        if not token:
            raise UserError(_("Google OAuth did not return an access_token."))
        return token

    def _sheets_request(self, method, path, params=None, json_body=None):
        self.ensure_one()
        if not self.spreadsheet_id:
            raise UserError(_("Google Sheet URL / Spreadsheet ID is missing on '%s'.") % self.name)
        token = self._get_google_access_token()
        url = f"{SHEETS_API_BASE}/{self.spreadsheet_id}{path}"
        resp = requests.request(
            method,
            url,
            headers={"Authorization": f"Bearer {token}"},
            params=params,
            json=json_body,
            timeout=30,
        )
        if not resp.ok:
            raise UserError(_("Google Sheets API error (%s): %s") % (resp.status_code, resp.text[:500]))
        return resp.json() if resp.content else {}

    def _fetch_worksheet_titles(self):
        self.ensure_one()
        data = self._sheets_request("GET", "", params={"fields": "properties.title,sheets.properties.title"})
        sheets = data.get("sheets") or []
        return [s.get("properties", {}).get("title", "") for s in sheets if s.get("properties", {}).get("title")]

    def action_test_connection(self):
        self.ensure_one()
        if self.auth_type == "webhook":
            if not self.webhook_url:
                raise UserError(_("Please enter a Webhook URL first."))
            payload = {"action": "ping", "secret": self.webhook_secret or ""}
            resp = requests.post(self.webhook_url.strip(), json=payload, timeout=20)
            resp.raise_for_status()
            self.write({"last_tested_at": fields.Datetime.now()})
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Google Sheets Webhook"),
                    "message": _("Webhook responded with HTTP %s.") % resp.status_code,
                    "type": "success",
                    "sticky": False,
                },
            }

        titles = self._fetch_worksheet_titles()
        self.write({
            "available_worksheets": "\n".join(titles),
            "last_tested_at": fields.Datetime.now(),
        })
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Google Sheets Connected"),
                "message": _("Found %d worksheet(s): %s") % (len(titles), ", ".join(titles) or _("None")),
                "type": "success",
                "sticky": False,
            },
        }


class DripGsheetSyncRule(models.Model):
    _name = "drip.gsheet.sync.rule"
    _description = "Google Sheet Worksheet Sync Rule"
    _order = "sequence asc, name asc, id asc"

    name = fields.Char(string="Rule Name", required=True)
    active = fields.Boolean(string="Active", default=True)
    sequence = fields.Integer(string="Sequence", default=10)
    connection_id = fields.Many2one(
        "drip.gsheet.connection",
        string="Google Sheet Connection",
        required=True,
        ondelete="cascade",
    )
    worksheet_name = fields.Char(
        string="Worksheet / Tab Name",
        required=True,
        default="Sheet1",
        help="Exact tab name in the spreadsheet (e.g. Sheet1, Registrations, Eligibility).",
    )
    direction = fields.Selection(
        [
            ("push", "Push (Odoo -> Google Sheet)"),
            ("pull", "Pull (Google Sheet -> Odoo)"),
            ("bidirectional", "Bidirectional (Pull then Push)"),
        ],
        string="Sync Direction",
        default="push",
        required=True,
    )
    push_source_mode = fields.Selection(
        [
            ("contacts", "Mailing Contacts (Filtered)"),
            ("queue", "Outgoing Sync Queue (drip.gsheet.queue)"),
        ],
        string="Push Data Source",
        default="contacts",
        required=True,
    )
    push_domain = fields.Char(
        string="Push Contact Filter",
        default="[('x_studio_app_registered', '=', 'Yes')]",
        help="Odoo domain evaluated on mailing.contact when Push Source is Mailing Contacts.",
    )
    pull_target_mode = fields.Selection(
        [
            ("upsert_contacts", "Upsert Mailing Contacts Directly"),
            ("eligibility_batch", "Create Eligibility Import Batch"),
            ("registration_batch", "Create Registration Import Batch"),
        ],
        string="Pull Target Behavior",
        default="upsert_contacts",
        required=True,
        help="Choose whether pulled worksheet rows update Mailing Contacts directly or generate a tracked Import Batch.",
    )
    pull_mailing_list_id = fields.Many2one(
        "mailing.list",
        string="Add Pulled Contacts to List",
        ondelete="set null",
        help="Optional mailing list automatically assigned when Pull Target Behavior is 'Upsert Mailing Contacts Directly'.",
    )
    match_key_field_id = fields.Many2one(
        "ir.model.fields",
        string="Contact Match Key Field",
        domain="[('model', '=', 'mailing.contact'), ('store', '=', True)]",
        ondelete="set null",
        help="Field on mailing.contact used to match existing contacts/rows (defaults to email if blank).",
    )
    match_sheet_header = fields.Char(
        string="Key Column Header in Sheet",
        default="Email",
        help="Column header in the worksheet used for row deduplication/updates.",
    )
    auto_sync_cron = fields.Boolean(string="Auto-Sync via Scheduled Cron", default=False)
    last_sync_at = fields.Datetime(string="Last Synced At", readonly=True)
    last_sync_summary = fields.Text(string="Last Sync Summary", readonly=True)
    mapping_ids = fields.One2many(
        "drip.gsheet.mapping",
        "rule_id",
        string="Column Mappings",
        copy=True,
    )

    @api.constrains("push_domain")
    def _check_push_domain(self):
        for rec in self:
            if rec.push_domain:
                _parse_domain_safely(rec.push_domain)

    def _sheet_range(self, cell_range):
        self.ensure_one()
        safe_tab = self.worksheet_name.replace("'", "''")
        return quote(f"'{safe_tab}'!{cell_range}", safe="!' :")

    def _read_sheet_values(self, cell_range="A1:ZZ"):
        self.ensure_one()
        if self.connection_id.auth_type == "webhook":
            if not self.connection_id.webhook_url:
                raise UserError(_("Webhook URL is not configured."))
            resp = requests.post(
                self.connection_id.webhook_url.strip(),
                json={
                    "action": "pull",
                    "worksheet": self.worksheet_name,
                    "secret": self.connection_id.webhook_secret or "",
                },
                timeout=30,
            )
            resp.raise_for_status()
            data = resp.json() or {}
            return data.get("values") or data.get("rows") or []

        data = self.connection_id._sheets_request("GET", f"/values/{self._sheet_range(cell_range)}")
        return data.get("values") or []

    def action_load_sheet_headers(self):
        self.ensure_one()
        values = self._read_sheet_values("1:1")
        if not values or not values[0]:
            raise UserError(_("No header row found in worksheet '%s'.") % self.worksheet_name)
        headers = [str(h).strip() for h in values[0] if str(h).strip()]
        existing_headers = {m.sheet_header.strip().lower() for m in self.mapping_ids if m.sheet_header}

        Field = self.env["ir.model.fields"].sudo()
        contact_fields = Field.search([("model", "=", "mailing.contact"), ("store", "=", True)])
        by_name = {f.name.lower(): f for f in contact_fields}
        by_label = {(f.field_description or "").strip().lower(): f for f in contact_fields}

        created = 0
        seq = (max(self.mapping_ids.mapped("sequence")) if self.mapping_ids else 0) + 10
        for header in headers:
            key = header.lower()
            if key in existing_headers:
                continue
            matched = by_name.get(key) or by_name.get(f"x_studio_{key.replace(' ', '_')}") or by_name.get(f"x_drip_{key.replace(' ', '_')}") or by_label.get(key)
            self.env["drip.gsheet.mapping"].create({
                "rule_id": self.id,
                "sequence": seq,
                "sheet_header": header,
                "contact_field_id": matched.id if matched else False,
                "transform": "lower" if matched and matched.name == "email" else "none",
                "is_key": bool(matched and matched.name == "email"),
            })
            seq += 10
            created += 1

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Headers Loaded"),
                "message": _("Added %d new column mapping row(s) from '%s'.") % (created, self.worksheet_name),
                "type": "success",
                "sticky": False,
            },
        }

    def _transform_for_sheet(self, value, mapping):
        if value is False or value is None:
            return ""
        if hasattr(value, "strftime"):
            return value.strftime("%Y-%m-%d")
        if isinstance(value, bool):
            return "Yes" if value else "No"
        if hasattr(value, "mapped"):
            return ", ".join(value.mapped("display_name"))
        if hasattr(value, "display_name"):
            return value.display_name or ""
        if mapping.transform == "date_ymd":
            return str(value).split(" ")[0].strip()
        if mapping.transform == "lower":
            return str(value).strip().lower()
        return str(value)

    def _transform_from_sheet(self, raw_val, mapping, ContactModel):
        val = "" if raw_val is None else str(raw_val).strip()
        fname = mapping._effective_field_name()
        if not fname or fname not in ContactModel._fields:
            return None
        field = ContactModel._fields[fname]
        if mapping.transform == "lower" or fname == "email":
            return val.lower() if val else ""
        if field.type == "boolean":
            return val.lower() in ("1", "true", "yes", "y", "on")
        if field.type == "date":
            return val[:10] if val else False
        if field.type == "selection":
            selection = field.selection(ContactModel) if callable(field.selection) else field.selection
            labels = {str(lbl).lower(): k for k, lbl in selection}
            keys = {str(k).lower(): k for k, _lbl in selection}
            low = val.lower()
            return keys.get(low) or labels.get(low) or (val or False)
        return val or ""

    def _build_push_rows(self):
        self.ensure_one()
        mappings = self.mapping_ids.sorted(key=lambda m: (m.sequence, m.id))
        Contact = self.env["mailing.contact"].sudo()

        if self.push_source_mode == "queue":
            queue_recs = self.env["drip.gsheet.queue"].sudo().search([
                ("sent", "=", False),
                ("retry_count", "<", 8),
                "|", ("sync_rule_id", "=", self.id), ("sync_rule_id", "=", False),
            ], limit=500)
            if not mappings:
                headers = ["Email", "Registration Date", "Phone", "Access Code"]
                rows = [
                    [q.email or "", (q.registration_date or "").split(" ")[0], q.phone or "", q.access_code or ""]
                    for q in queue_recs
                ]
                return headers, rows, queue_recs
            headers = [m.sheet_header for m in mappings]
            rows = []
            for q in queue_recs:
                row = []
                for m in mappings:
                    fname = m._effective_field_name()
                    val = getattr(q.contact_id, fname, "") if (q.contact_id and fname and hasattr(q.contact_id, fname)) else getattr(q, fname, "")
                    row.append(self._transform_for_sheet(val, m))
                rows.append(row)
            return headers, rows, queue_recs

        domain = _parse_domain_safely(self.push_domain)
        contacts = Contact.search(domain, limit=1000)
        if not mappings:
            headers = ["Email", "Name", "Cohort", "Registered", "Registration Date"]
            rows = [
                [
                    c.email or "",
                    c.name or "",
                    c.x_studio_cohort_group or "",
                    c.x_studio_app_registered or "",
                    str(c.x_studio_registration_date or ""),
                ]
                for c in contacts
            ]
            return headers, rows, self.env["drip.gsheet.queue"]
        headers = [m.sheet_header for m in mappings]
        rows = []
        for c in contacts:
            rows.append([
                self._transform_for_sheet(getattr(c, m._effective_field_name(), ""), m)
                if m._effective_field_name() and hasattr(c, m._effective_field_name()) else ""
                for m in mappings
            ])
        return headers, rows, self.env["drip.gsheet.queue"]

    def _push_via_service_account(self, headers, rows):
        self.ensure_one()
        existing = self._read_sheet_values("A1:ZZ")
        if not existing:
            self.connection_id._sheets_request(
                "PUT",
                f"/values/{self._sheet_range('A1')}",
                params={"valueInputOption": "USER_ENTERED"},
                json_body={"values": [headers] + rows},
            )
            return len(rows), 0

        sheet_headers = [str(h).strip() for h in existing[0]]
        key_header = (self.match_sheet_header or "").strip()
        key_map = self.mapping_ids.filtered(lambda m: m.is_key)[:1]
        if key_map and key_map.sheet_header:
            key_header = key_map.sheet_header.strip()

        key_idx_sheet = next((i for i, h in enumerate(sheet_headers) if h.lower() == key_header.lower()), None)
        key_idx_row = next((i for i, h in enumerate(headers) if h.lower() == key_header.lower()), None)

        existing_row_by_key = {}
        if key_idx_sheet is not None:
            for row_num, r in enumerate(existing[1:], start=2):
                kval = str(r[key_idx_sheet]).strip().lower() if key_idx_sheet < len(r) else ""
                if kval:
                    existing_row_by_key[kval] = row_num

        updated = 0
        to_append = []
        last_col = _col_index_to_letter(max(len(headers), len(sheet_headers)) - 1)
        for row in rows:
            # Align row columns to sheet headers when sheet already has headers
            aligned = []
            row_by_h = {headers[i].lower(): row[i] for i in range(min(len(headers), len(row)))}
            for sh in sheet_headers:
                aligned.append(row_by_h.get(sh.lower(), ""))
            if not aligned:
                aligned = row

            kval = str(row[key_idx_row]).strip().lower() if (key_idx_row is not None and key_idx_row < len(row)) else ""
            if kval and kval in existing_row_by_key:
                rnum = existing_row_by_key[kval]
                self.connection_id._sheets_request(
                    "PUT",
                    f"/values/{self._sheet_range(f'A{rnum}:{last_col}{rnum}')}",
                    params={"valueInputOption": "USER_ENTERED"},
                    json_body={"values": [aligned]},
                )
                updated += 1
            else:
                to_append.append(aligned)

        appended = 0
        if to_append:
            self.connection_id._sheets_request(
                "POST",
                f"/values/{self._sheet_range('A1')}:append",
                params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
                json_body={"values": to_append},
            )
            appended = len(to_append)
        return appended, updated

    def action_push_now(self):
        self.ensure_one()
        if self.direction == "pull":
            raise UserError(_("Sync rule '%s' is configured as Pull-only.") % self.name)
        headers, rows, queue_recs = self._build_push_rows()
        if not rows:
            summary = _("Push skipped: 0 matching records found.")
            self.write({"last_sync_at": fields.Datetime.now(), "last_sync_summary": summary})
            return self._notify(_("Google Sheets Push"), summary, "info")

        if self.connection_id.auth_type == "webhook":
            if not self.connection_id.webhook_url:
                raise UserError(_("Webhook URL is missing on '%s'.") % self.connection_id.name)
            resp = requests.post(
                self.connection_id.webhook_url.strip(),
                json={
                    "action": "push",
                    "worksheet": self.worksheet_name,
                    "headers": headers,
                    "rows": rows,
                    "secret": self.connection_id.webhook_secret or "",
                },
                timeout=30,
            )
            resp.raise_for_status()
            appended, updated = len(rows), 0
        else:
            appended, updated = self._push_via_service_account(headers, rows)

        if queue_recs:
            queue_recs.write({"sent": True, "last_error": False})

        summary = _("Pushed to '%s': %d appended, %d updated.") % (self.worksheet_name, appended, updated)
        self.write({"last_sync_at": fields.Datetime.now(), "last_sync_summary": summary})
        return self._notify(_("Google Sheets Push"), summary, "success")

    def _rows_from_sheet_values(self, values):
        if not values:
            return []
        if isinstance(values[0], dict):
            return [{str(k).strip(): ("" if v is None else str(v).strip()) for k, v in r.items()} for r in values]
        headers = [str(h).strip() for h in values[0]]
        out = []
        for raw_row in values[1:]:
            if not any(str(cell).strip() for cell in raw_row):
                continue
            row_dict = {}
            for idx, h in enumerate(headers):
                if h:
                    row_dict[h] = str(raw_row[idx]).strip() if idx < len(raw_row) and raw_row[idx] is not None else ""
            out.append(row_dict)
        return out

    def action_pull_now(self):
        self.ensure_one()
        if self.direction == "push":
            raise UserError(_("Sync rule '%s' is configured as Push-only.") % self.name)
        values = self._read_sheet_values("A1:ZZ")
        dict_rows = self._rows_from_sheet_values(values)
        if not dict_rows:
            summary = _("Pull completed: 0 data rows found in '%s'.") % self.worksheet_name
            self.write({"last_sync_at": fields.Datetime.now(), "last_sync_summary": summary})
            return self._notify(_("Google Sheets Pull"), summary, "info")

        # Option A/B: Generate tracked Import Batch directly from pulled rows
        if self.pull_target_mode in ("eligibility_batch", "registration_batch"):
            buf = io.StringIO()
            field_mappings = {m.sheet_header.strip().lower(): m._effective_field_name() for m in self.mapping_ids if m.sheet_header and m._effective_field_name()}
            raw_headers = list(dict_rows[0].keys())
            out_headers = [field_mappings.get(h.lower(), h) for h in raw_headers]
            writer = csv.writer(buf)
            writer.writerow(out_headers)
            for row in dict_rows:
                writer.writerow([row.get(h, "") for h in raw_headers])
            csv_b64 = base64.b64encode(buf.getvalue().encode("utf-8")).decode("ascii")
            model_name = "drip.eligibility.import" if self.pull_target_mode == "eligibility_batch" else "drip.registration.import"
            batch = self.env[model_name].create({
                "name": _("Google Sheet Pull - %s (%s)") % (self.name, fields.Date.context_today(self)),
                "import_file": csv_b64,
                "import_filename": f"{self.worksheet_name}.csv",
            })
            batch.action_process_import()
            summary = _("Pulled %d rows into %s '%s' (Created: %d, Updated: %d).") % (
                len(dict_rows), model_name, batch.name, batch.created_contacts, batch.updated_contacts
            )
            self.write({"last_sync_at": fields.Datetime.now(), "last_sync_summary": summary})
            return self._notify(_("Google Sheets Pull"), summary, "success")

        # Option C: Direct Upsert into mailing.contact
        Contact = self.env["mailing.contact"].sudo()
        ListRule = self.env["drip.mailing.list.rule"].sudo()
        key_field_name = (self.match_key_field_id and self.match_key_field_id.name) or "email"
        key_mapping = self.mapping_ids.filtered(lambda m: m.is_key)[:1]
        key_header = (key_mapping.sheet_header if key_mapping else self.match_sheet_header) or "Email"

        created = updated = skipped = 0
        for row in dict_rows:
            row_ci = {k.lower(): v for k, v in row.items()}
            key_val = row_ci.get(key_header.strip().lower(), "").strip()
            if not key_val:
                skipped += 1
                continue

            vals = {}
            for m in self.mapping_ids:
                raw_val = row_ci.get((m.sheet_header or "").strip().lower())
                if raw_val is None:
                    continue
                fname = m._effective_field_name()
                if fname and fname in Contact._fields:
                    parsed = self._transform_from_sheet(raw_val, m, Contact)
                    if parsed is not None and parsed != "":
                        vals[fname] = parsed

            # Fallback defaults if minimal mappings
            if key_field_name == "email" and "email" not in vals:
                vals["email"] = key_val.lower()
            elif key_field_name not in vals:
                vals[key_field_name] = key_val
            if "name" not in vals:
                first = vals.get("x_studio_first_name") or vals.get("x_drip_first_name") or row_ci.get("first name") or ""
                last = vals.get("x_studio_last_name") or vals.get("x_drip_last_name") or row_ci.get("last name") or ""
                vals["name"] = f"{first} {last}".strip() or vals.get("email") or key_val

            op = "=ilike" if Contact._fields[key_field_name].type == "char" else "="
            lookup_val = key_val.lower() if key_field_name == "email" else key_val
            contact = Contact.search([(key_field_name, op, lookup_val)], limit=1)
            if contact:
                contact.write(vals)
                updated += 1
            else:
                contact = Contact.create(vals)
                created += 1

            if self.pull_mailing_list_id:
                contact.write({"list_ids": [(4, self.pull_mailing_list_id.id)]})
            ListRule._sync_contact_membership(contact)

        summary = _("Pulled %d rows from '%s': %d created, %d updated, %d skipped.") % (
            len(dict_rows), self.worksheet_name, created, updated, skipped
        )
        self.write({"last_sync_at": fields.Datetime.now(), "last_sync_summary": summary})
        return self._notify(_("Google Sheets Pull"), summary, "success")

    def action_sync_now(self):
        self.ensure_one()
        if self.direction in ("pull", "bidirectional"):
            self.action_pull_now()
        if self.direction in ("push", "bidirectional"):
            self.action_push_now()
        return True

    def _notify(self, title, message, notif_type="success"):
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"title": title, "message": message, "type": notif_type, "sticky": False},
        }

    @api.model
    def _cron_run_auto_sync(self):
        rules = self.sudo().search([("active", "=", True), ("auto_sync_cron", "=", True)])
        for rule in rules:
            try:
                with self.env.cr.savepoint():
                    rule.action_sync_now()
            except Exception as exc:
                _logger.exception("Google Sheet sync rule '%s' failed: %s", rule.name, exc)
                rule.write({"last_sync_summary": _("CRON ERROR: %s") % exc})


class DripGsheetMapping(models.Model):
    _name = "drip.gsheet.mapping"
    _description = "Google Sheet Column Mapping"
    _order = "sequence asc, id asc"

    rule_id = fields.Many2one("drip.gsheet.sync.rule", required=True, ondelete="cascade")
    sequence = fields.Integer(string="Sequence", default=10)
    sheet_header = fields.Char(string="Sheet Column Header", required=True)
    contact_field_id = fields.Many2one(
        "ir.model.fields",
        string="Mailing Contact Field",
        domain="[('model', '=', 'mailing.contact'), ('store', '=', True)]",
        ondelete="set null",
    )
    contact_field_name = fields.Char(
        string="Technical Field Name",
        help="Optional fallback technical field name on mailing.contact.",
    )
    transform = fields.Selection(
        [
            ("none", "As-Is"),
            ("lower", "Lowercase (Email)"),
            ("date_ymd", "Date (YYYY-MM-DD)"),
        ],
        string="Transform",
        default="none",
        required=True,
    )
    is_key = fields.Boolean(string="Match Key")

    def _effective_field_name(self):
        self.ensure_one()
        return (self.contact_field_id and self.contact_field_id.name) or (self.contact_field_name or "").strip()


class DripGsheetQueue(models.Model):
    _name = "drip.gsheet.queue"
    _description = "Google Sheet Outgoing Sync Queue"
    _order = "id desc"

    name = fields.Char(string="Description", default="Registration Sync")
    active = fields.Boolean(default=True)
    sequence = fields.Integer(string="Sequence", default=10)
    sync_rule_id = fields.Many2one(
        "drip.gsheet.sync.rule",
        string="Google Sheet Sync Rule",
        ondelete="set null",
    )
    contact_id = fields.Many2one("mailing.contact", string="Contact", ondelete="set null")
    email = fields.Char(string="Email", required=True, index=True)
    registration_date = fields.Char(string="Registration Date")
    phone = fields.Char(string="Phone")
    access_code = fields.Char(string="Access Code")
    sent = fields.Boolean(string="Sent", default=False, index=True)
    retry_count = fields.Integer(string="Retry Count", default=0)
    last_error = fields.Text(string="Last Error")

    def _resolve_target_rule(self):
        self.ensure_one()
        if self.sync_rule_id and self.sync_rule_id.active:
            return self.sync_rule_id
        Rule = self.env["drip.gsheet.sync.rule"].sudo()
        return Rule.search([
            ("active", "=", True),
            ("direction", "in", ("push", "bidirectional")),
            ("push_source_mode", "=", "queue"),
        ], limit=1) or Rule.search([
            ("active", "=", True),
            ("direction", "in", ("push", "bidirectional")),
        ], limit=1)

    def _send_record(self):
        self.ensure_one()
        rule = self._resolve_target_rule()
        if not rule:
            raise UserError(_("No active Google Sheet Push rule found in Configuration -> Google Sheet Connections."))
        if rule.connection_id.auth_type == "webhook":
            if not rule.connection_id.webhook_url:
                raise UserError(_("Webhook URL missing on connection '%s'.") % rule.connection_id.name)
            payload = {
                "action": "push",
                "worksheet": rule.worksheet_name,
                "email": self.email,
                "registration_date": (self.registration_date or "").split(" ")[0].strip(),
                "phone": self.phone or "",
                "access_code": self.access_code or "",
                "queue_id": self.id,
                "secret": rule.connection_id.webhook_secret or "",
            }
            resp = requests.post(rule.connection_id.webhook_url.strip(), json=payload, timeout=25)
            resp.raise_for_status()
            body = resp.json() if resp.content else {}
            if isinstance(body, dict) and body.get("success") is False:
                raise ValueError(body.get("error") or "Webhook returned success=false")
            self.write({"sent": True, "last_error": False})
            return body

        headers = ["Email", "Registration Date", "Phone", "Access Code"]
        row = [self.email or "", (self.registration_date or "").split(" ")[0].strip(), self.phone or "", self.access_code or ""]
        rule._push_via_service_account(headers, [row])
        self.write({"sent": True, "last_error": False})
        return True

    def action_send_now(self):
        self.ensure_one()
        try:
            self._send_record()
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Google Sheets"),
                    "message": _("Synced %s successfully to Google Sheets.") % self.email,
                    "type": "success",
                    "sticky": False,
                },
            }
        except Exception as exc:
            self.write({"retry_count": self.retry_count + 1, "last_error": str(exc)})
            raise UserError(_("Failed to send to Google Sheets: %s") % exc)

    def action_process_queue(self):
        sent, errs = self._cron_send_queue(limit=500)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Google Sheets Sync"),
                "message": _("Processed queue: %s sent, %s errors.") % (sent, errs),
                "type": "success" if errs == 0 else "warning",
                "sticky": False,
            },
        }

    @api.model
    def _cron_send_queue(self, limit=100):
        success = errors = 0
        pending = self.search([("sent", "=", False), ("retry_count", "<", 8)], limit=limit)
        if not pending:
            return 0, 0
        for rec in pending:
            try:
                with self.env.cr.savepoint():
                    rec._send_record()
                success += 1
            except Exception as exc:
                errors += 1
                try:
                    with self.env.cr.savepoint():
                        rec.write({"retry_count": rec.retry_count + 1, "last_error": str(exc)})
                except Exception:
                    pass
                _logger.exception("Google Sheet queue record %s failed", rec.id)
        return success, errors
