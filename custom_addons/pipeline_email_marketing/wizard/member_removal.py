import csv
import io
from odoo import api, fields, models, _
from odoo.exceptions import UserError
from ..models.imports import _decode_binary_to_text


class DripMemberRemoval(models.Model):
    _name = "drip.member.removal"
    _description = "Member Removal Batch"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "sequence asc, id desc"

    name = fields.Char(string="Batch Name", required=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(string="Sequence", default=10)
    import_file = fields.Binary(string="CSV Removal File", attachment=True)
    import_filename = fields.Char(string="Import Filename")
    import_date = fields.Datetime(string="Processed Date", readonly=True)
    removal_mode = fields.Selection(
        [
            ("soft_status", "Mark as Removed & Inactive (Keep History)"),
            ("permanent_delete", "Permanently Delete Contacts"),
        ],
        string="Removal Action",
        default="soft_status",
        required=True,
    )
    confirm_permanent_delete = fields.Boolean(string="Confirm permanent deletion (cannot be undone)")
    import_status = fields.Selection(
        [("Draft", "Draft"), ("Processing", "Processing"), ("Completed", "Completed"), ("Error", "Error")],
        string="Status",
        default="Draft",
        required=True,
    )
    total_records = fields.Integer(string="Total Rows", readonly=True)
    removed_contacts = fields.Integer(string="Processed Removals", readonly=True)
    not_found = fields.Integer(string="Not Found", readonly=True)
    error_message = fields.Text(string="Error Log", readonly=True)

    def action_process_removal(self):
        Contact = self.env["mailing.contact"].sudo()
        for rec in self:
            if not rec.import_file:
                raise UserError(_("Upload a removal CSV file first."))
            if rec.removal_mode == "permanent_delete" and not rec.confirm_permanent_delete:
                raise UserError(_("Tick 'Confirm permanent deletion' before deleting contacts."))
            try:
                text = _decode_binary_to_text(rec.import_file)
                if not text:
                    raise UserError(_("The CSV file is empty."))
                reader = csv.DictReader(io.StringIO(text, newline=""))
                if not reader.fieldnames:
                    raise UserError(_("CSV has no header row."))
                headers = {h.strip().lower(): h for h in reader.fieldnames if h}
                email_col = headers.get("email") or headers.get("email address") or headers.get("client email")
                status_col = (
                    headers.get("member_status")
                    or headers.get("member status")
                    or headers.get("status")
                    or headers.get("x_drip_member_status")
                    or headers.get("x_studio_aetna_member_status")
                    or headers.get("aetna member status")
                )
                if not email_col or not status_col:
                    raise UserError(_("CSV must contain Email and Status / Member Status columns."))

                rows = list(reader)
                removed = not_found = 0
                errors = []
                for line_no, row in enumerate(rows, start=2):
                    email = (row.get(email_col) or "").strip().lower()
                    status = (row.get(status_col) or "").strip().lower()
                    if status != "remove":
                        continue
                    if not email:
                        errors.append("Row %s: missing email" % line_no)
                        continue
                    contacts = Contact.search([("email", "=ilike", email)])
                    if not contacts:
                        not_found += 1
                        continue
                    try:
                        with self.env.cr.savepoint():
                            if rec.removal_mode == "permanent_delete":
                                removed += len(contacts)
                                contacts.unlink()
                            else:
                                contacts.write({
                                    "x_studio_aetna_member_status": "Removed",
                                    "x_studio_vhealth_contact": False,
                                    "x_studio_aetna_status_live": False,
                                })
                                removed += len(contacts)
                    except Exception as exc:
                        errors.append("Row %s (%s): %s" % (line_no, email, exc))

                rec.write({
                    "import_status": "Completed" if not errors else "Error",
                    "import_date": fields.Datetime.now(),
                    "total_records": len(rows),
                    "removed_contacts": removed,
                    "not_found": not_found,
                    "error_message": "\n".join(errors),
                    "confirm_permanent_delete": False,
                })
            except Exception as exc:
                rec.write({"import_status": "Error", "error_message": str(exc)})
                if isinstance(exc, UserError):
                    raise
        return True
