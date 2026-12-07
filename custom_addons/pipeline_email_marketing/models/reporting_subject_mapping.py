from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class DripReportingSubjectMapping(models.Model):
    """Maps internal mailing names/patterns to display Email Subject lines in reporting."""

    _name = "drip.reporting.subject.mapping"
    _description = "Reporting Email Subject Mapping"
    _order = "sequence asc, id asc"

    sequence = fields.Integer(string="Sequence", default=10)
    active = fields.Boolean(string="Active", default=True)
    match_type = fields.Selection(
        [
            ("exact", "Exact Match"),
            ("startswith", "Starts With"),
            ("contains", "Contains"),
        ],
        string="Match Type",
        default="exact",
        required=True,
    )
    source_pattern = fields.Char(
        string="Email / Pattern to Match",
        required=True,
        help="Matched case-insensitively against Internal Email Name, Subject, or Schedule Name (e.g. 'vHealth - Launch #2 (2025)').",
    )
    internal_email_name = fields.Char(
        string="Email (Internal Name)",
        help="Internal label shown under Email / Internal Email Name in reports. Leave blank to keep the matched name.",
    )
    display_subject = fields.Char(
        string="Email Subject",
        required=True,
        help="Subject line shown in dashboards and Excel exports (e.g. 'Free vHealth cover for you and the family').",
    )
    notes = fields.Char(string="Notes")

    @api.constrains("source_pattern", "display_subject")
    def _check_non_empty_fields(self):
        for rec in self:
            if not (rec.source_pattern or "").strip():
                raise ValidationError(_("Email / Pattern to Match cannot be empty."))
            if not (rec.display_subject or "").strip():
                raise ValidationError(_("Email Subject cannot be empty."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            for key in ("source_pattern", "internal_email_name", "display_subject"):
                if isinstance(vals.get(key), str):
                    vals[key] = vals[key].strip()
        return super().create(vals_list)

    def write(self, vals):
        cleaned = dict(vals)
        for key in ("source_pattern", "internal_email_name", "display_subject"):
            if isinstance(cleaned.get(key), str):
                cleaned[key] = cleaned[key].strip()
        return super().write(cleaned)

    @staticmethod
    def _match_pattern(candidates, match_type, pattern_low):
        for cand in candidates:
            if not cand:
                continue
            cand_low = cand.lower()
            if match_type == "exact" and cand_low == pattern_low:
                return True
            if match_type == "startswith" and cand_low.startswith(pattern_low):
                return True
            if match_type == "contains" and pattern_low in cand_low:
                return True
        return False

    @api.model
    def build_resolver(self):
        """Return a cached callable resolving (internal_name, display_subject) with 1 ORM read."""
        compiled = [
            (
                r.match_type or "exact",
                (r.source_pattern or "").strip().lower(),
                (r.internal_email_name or "").strip(),
                (r.display_subject or "").strip(),
            )
            for r in self.sudo().search([("active", "=", True)], order="sequence asc, id asc")
            if (r.source_pattern or "").strip() and (r.display_subject or "").strip()
        ]

        def resolve(raw_subject="", schedule_name="", mailing_internal_name="", mailing_display_subject=""):
            raw_s = (raw_subject or "").strip()
            sched_s = (schedule_name or "").strip()
            m_int = (mailing_internal_name or "").strip()
            m_disp = (mailing_display_subject or "").strip()

            matched_int = ""
            matched_disp = ""
            if compiled:
                candidates = [m_int, raw_s, sched_s]
                for mtype, pat_low, rule_int, rule_disp in compiled:
                    if DripReportingSubjectMapping._match_pattern(candidates, mtype, pat_low):
                        matched_int = rule_int
                        matched_disp = rule_disp
                        break

            final_internal = m_int or matched_int or sched_s or raw_s
            final_subject = m_disp or matched_disp or raw_s
            return final_internal, final_subject

        return resolve
