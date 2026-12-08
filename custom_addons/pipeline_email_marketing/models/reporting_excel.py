import base64
import io
from odoo import api, fields, models, _
from odoo.exceptions import UserError


CATEGORY_LABELS = {
    "launch": "Launch Email",
    "family_invite": "Family Invite Email",
    "seasonal_registered": "Registered Seasonal",
    "seasonal_non_registered": "Non-Registered Seasonal",
    "targeted": "Targeted / Regional",
    "other": "Other Campaign",
}


class DripReportingExcel(models.AbstractModel):
    _name = "drip.reporting.excel"
    _description = "vHealth Monthly Excel Report Generator"

    def _create_formats(self, wb):
        return {
            "title": wb.add_format({
                "bold": True, "font_size": 14, "font_color": "#FFFFFF",
                "bg_color": "#5E2A84", "align": "left", "valign": "vcenter",
            }),
            "subtitle": wb.add_format({
                "italic": True, "font_size": 10, "font_color": "#363C44",
                "bg_color": "#F3EDF7", "align": "left", "valign": "vcenter",
            }),
            "section": wb.add_format({
                "bold": True, "font_size": 11, "font_color": "#FFFFFF",
                "bg_color": "#363C44", "align": "left", "valign": "vcenter",
            }),
            "header": wb.add_format({
                "bold": True, "font_size": 10, "font_color": "#FFFFFF",
                "bg_color": "#7C3F96", "border": 1, "text_wrap": True,
                "align": "center", "valign": "vcenter",
            }),
            "text": wb.add_format({
                "font_size": 10, "border": 1, "valign": "vcenter",
            }),
            "text_wrap": wb.add_format({
                "font_size": 10, "border": 1, "text_wrap": True, "valign": "vcenter",
            }),
            "int": wb.add_format({
                "font_size": 10, "border": 1, "num_format": "#,##0",
                "align": "right", "valign": "vcenter",
            }),
            "dec": wb.add_format({
                "font_size": 10, "border": 1, "num_format": "0.00",
                "align": "right", "valign": "vcenter",
            }),
            "pct": wb.add_format({
                "font_size": 10, "border": 1, "num_format": "0.00%",
                "align": "right", "valign": "vcenter",
            }),
            "total_label": wb.add_format({
                "bold": True, "font_size": 10, "border": 1, "bg_color": "#EAE4F2",
                "align": "left", "valign": "vcenter",
            }),
            "total_int": wb.add_format({
                "bold": True, "font_size": 10, "border": 1, "bg_color": "#EAE4F2",
                "num_format": "#,##0", "align": "right", "valign": "vcenter",
            }),
            "total_pct": wb.add_format({
                "bold": True, "font_size": 10, "border": 1, "bg_color": "#EAE4F2",
                "num_format": "0.00%", "align": "right", "valign": "vcenter",
            }),
            "note": wb.add_format({
                "font_size": 9, "italic": True, "font_color": "#4B5563",
                "text_wrap": True, "valign": "top",
            }),
        }

    def _fit_columns(self, ws, widths):
        for idx, width in enumerate(widths):
            ws.set_column(idx, idx, width)

    def _write_table_headers(self, ws, row_idx, headers, fmt, row_height=28):
        ws.set_row(row_idx, row_height)
        for col_idx, h in enumerate(headers):
            ws.write(row_idx, col_idx, h, fmt)

    def _period_label(self, filters, window):
        if filters.get("date_preset") == "month" and filters.get("report_month"):
            return filters["report_month"]
        d_from = (window.get("date_from") or "")[:10]
        d_to = (window.get("date_to") or "")[:10]
        if d_from and d_to:
            return f"{d_from} to {d_to}"
        return "All Time"

    def _write_launch_result_sheet(self, wb, fmt, data):
        ws = wb.add_worksheet("Result")
        ws.hide_gridlines(2)
        period = self._period_label(data["filters"], data["window"])
        attr_days = int(data["filters"].get("attribution_days") or 7)
        rob_sec = int(data["filters"].get("robot_window_seconds") or 3)

        ws.set_row(0, 28)
        ws.merge_range(0, 0, 0, 21, f"vHealth Monthly Report: Launch Emails & Family Invites — {period}", fmt["title"])
        ws.set_row(1, 20)
        ws.merge_range(
            1, 0, 1, 21,
            f"Generated {fields.Datetime.now().strftime('%Y-%m-%d %H:%M UTC')} | Robot Click Burst Filter: ±{rob_sec}s | Attribution Window: 0–{attr_days} days | Unique Clickers = Clicked Reg + Clicked Non-Reg + Clicked Unclassified",
            fmt["subtitle"],
        )

        headers = [
            "Category", "Internal Email Name", "Email Subject", "Send Date",
            "Targeted", "Delivered", "Unique Opens", "Unique Clickers", "Total Human Clicks",
            "Clicked & Not Registered", "Clicked & Registered (All)", f"Clicked & Reg (0-{attr_days}d)",
            "Clicked & Unclassified", "Open % (of Deliv)", "Unique Click % (of Deliv)", "CTOR % (Unique)",
            "Clicked & Not Reg %", "Clicked & Reg %", "Robot Clicks Excluded",
            "Unsubscribes", "Hard Bounce", "Soft Bounce",
        ]

        rows_all = data["mailing_rows"]
        launch_rows = [r for r in rows_all if r["report_category"] == "launch"]
        family_rows = [r for r in rows_all if r["report_category"] == "family_invite"]
        other_rows = [r for r in rows_all if r["report_category"] not in ("launch", "family_invite")]

        r_idx = 3
        section_subtotal_rows = []

        def _write_launch_section(title_text, section_rows, placeholder_name=None):
            nonlocal r_idx
            ws.set_row(r_idx, 22)
            ws.merge_range(r_idx, 0, r_idx, 21, title_text, fmt["section"])
            r_idx += 1
            self._write_table_headers(ws, r_idx, headers, fmt["header"])
            r_idx += 1
            start_excel_row = r_idx + 1
            effective_rows = section_rows
            if not effective_rows and placeholder_name:
                effective_rows = [{
                    "report_category": "family_invite",
                    "internal_name": placeholder_name,
                    "subject": "No emails sent in selected period",
                    "sent_date": "",
                    "total": 0, "delivered": 0, "opened": 0, "unique_clicks": 0, "total_clicks": 0,
                    "clicked_non_registered": 0, "clicked_registered": 0, "clicked_reg_in_window": 0,
                    "clicked_unclassified": 0, "robot_clicks": 0, "unsubscribed": 0,
                    "hard_bounced": 0, "soft_bounced": 0,
                }]
            for row in effective_rows:
                er = r_idx + 1
                ws.write(r_idx, 0, CATEGORY_LABELS.get(row["report_category"], row["report_category"]), fmt["text"])
                ws.write(r_idx, 1, row["internal_name"], fmt["text_wrap"])
                ws.write(r_idx, 2, row["subject"], fmt["text_wrap"])
                ws.write(r_idx, 3, row["sent_date"], fmt["text"])
                ws.write_number(r_idx, 4, row["total"], fmt["int"])
                ws.write_number(r_idx, 5, row["delivered"], fmt["int"])
                ws.write_number(r_idx, 6, row["opened"], fmt["int"])
                ws.write_number(r_idx, 7, row["unique_clicks"], fmt["int"])
                ws.write_number(r_idx, 8, row["total_clicks"], fmt["int"])
                ws.write_number(r_idx, 9, row["clicked_non_registered"], fmt["int"])
                ws.write_number(r_idx, 10, row["clicked_registered"], fmt["int"])
                ws.write_number(r_idx, 11, row["clicked_reg_in_window"], fmt["int"])
                ws.write_number(r_idx, 12, row["clicked_unclassified"], fmt["int"])
                ws.write_formula(r_idx, 13, f'=IFERROR(G{er}/F{er}, 0)', fmt["pct"])
                ws.write_formula(r_idx, 14, f'=IFERROR(H{er}/F{er}, 0)', fmt["pct"])
                ws.write_formula(r_idx, 15, f'=IFERROR(H{er}/G{er}, 0)', fmt["pct"])
                ws.write_formula(r_idx, 16, f'=IFERROR(J{er}/H{er}, 0)', fmt["pct"])
                ws.write_formula(r_idx, 17, f'=IFERROR(K{er}/H{er}, 0)', fmt["pct"])
                ws.write_number(r_idx, 18, row["robot_clicks"], fmt["int"])
                ws.write_number(r_idx, 19, row["unsubscribed"], fmt["int"])
                ws.write_number(r_idx, 20, row["hard_bounced"], fmt["int"])
                ws.write_number(r_idx, 21, row["soft_bounced"], fmt["int"])
                r_idx += 1

            end_excel_row = r_idx
            tot_er = r_idx + 1
            ws.write(r_idx, 0, f"{title_text} — Subtotal", fmt["total_label"])
            ws.write(r_idx, 1, f"{len(section_rows)} mailing(s)", fmt["total_label"])
            ws.write(r_idx, 2, "", fmt["total_label"])
            ws.write(r_idx, 3, "", fmt["total_label"])
            for col_i, col_let in ((4, "E"), (5, "F"), (6, "G"), (7, "H"), (8, "I"), (9, "J"), (10, "K"), (11, "L"), (12, "M"), (18, "S"), (19, "T"), (20, "U"), (21, "V")):
                ws.write_formula(r_idx, col_i, f"=SUM({col_let}{start_excel_row}:{col_let}{end_excel_row})", fmt["total_int"])
            ws.write_formula(r_idx, 13, f"=IFERROR(G{tot_er}/F{tot_er}, 0)", fmt["total_pct"])
            ws.write_formula(r_idx, 14, f"=IFERROR(H{tot_er}/F{tot_er}, 0)", fmt["total_pct"])
            ws.write_formula(r_idx, 15, f"=IFERROR(H{tot_er}/G{tot_er}, 0)", fmt["total_pct"])
            ws.write_formula(r_idx, 16, f"=IFERROR(J{tot_er}/H{tot_er}, 0)", fmt["total_pct"])
            ws.write_formula(r_idx, 17, f"=IFERROR(K{tot_er}/H{tot_er}, 0)", fmt["total_pct"])
            section_subtotal_rows.append(tot_er)
            r_idx += 2

        _write_launch_section("1. Launch Emails", launch_rows)
        _write_launch_section("2. Family Invite Emails", family_rows, placeholder_name="vHealth Worldwide - Family Invited")
        if other_rows:
            _write_launch_section("3. Other Included Mailings", other_rows)

        # Grand total across subtotals
        gt_er = r_idx + 1
        ws.write(r_idx, 0, "GRAND TOTAL (Launch + Family Invite)", fmt["total_label"])
        ws.write(r_idx, 1, f"{len(rows_all)} mailing(s)", fmt["total_label"])
        ws.write(r_idx, 2, "", fmt["total_label"])
        ws.write(r_idx, 3, "", fmt["total_label"])
        for col_i, col_let in ((4, "E"), (5, "F"), (6, "G"), (7, "H"), (8, "I"), (9, "J"), (10, "K"), (11, "L"), (12, "M"), (18, "S"), (19, "T"), (20, "U"), (21, "V")):
            refs = ",".join(f"{col_let}{sr}" for sr in section_subtotal_rows)
            ws.write_formula(r_idx, col_i, f"=SUM({refs})", fmt["total_int"])
        ws.write_formula(r_idx, 13, f"=IFERROR(G{gt_er}/F{gt_er}, 0)", fmt["total_pct"])
        ws.write_formula(r_idx, 14, f"=IFERROR(H{gt_er}/F{gt_er}, 0)", fmt["total_pct"])
        ws.write_formula(r_idx, 15, f"=IFERROR(H{gt_er}/G{gt_er}, 0)", fmt["total_pct"])
        ws.write_formula(r_idx, 16, f"=IFERROR(J{gt_er}/H{gt_er}, 0)", fmt["total_pct"])
        ws.write_formula(r_idx, 17, f"=IFERROR(K{gt_er}/H{gt_er}, 0)", fmt["total_pct"])
        r_idx += 2

        # Unique-Member Rollup Reconciliation Box
        kpis = data["kpis"]
        ws.merge_range(r_idx, 0, r_idx, 5, "Unique Member Roll-Up & Reconciliation", fmt["section"])
        r_idx += 1
        recon_items = [
            ("Distinct Contacts Reached (Unique Members)", kpis["unique_contacts"]),
            ("Distinct Members Who Clicked (Human)", kpis["unique_click_contacts"]),
            ("Unique Clicking Members — Registered", kpis["unique_clicked_registered"]),
            ("Unique Clicking Members — Non-Registered", kpis["unique_clicked_non_registered"]),
            ("Unique Clicking Members — Unclassified (Not Selected / Unknown)", kpis["unique_clicked_unclassified"]),
            ("Total Automated / Robot Clicks Excluded", kpis["robot_clicks"]),
            ("Total Non-CTA / Footer Clicks Excluded", kpis["non_cta_clicks"]),
            ("Bot-Only Opens Excluded from Verified Opens", kpis["bot_only_opens"]),
        ]
        for lbl, val in recon_items:
            ws.merge_range(r_idx, 0, r_idx, 3, lbl, fmt["text"])
            ws.write_number(r_idx, 4, val, fmt["int"])
            r_idx += 1

        self._fit_columns(ws, [20, 28, 36, 19, 11, 11, 13, 14, 15, 16, 16, 16, 16, 13, 14, 13, 15, 14, 15, 13, 12, 12])

    def _write_campaigns_result_sheet(self, wb, fmt, data):
        ws = wb.add_worksheet("Result")
        ws.hide_gridlines(2)
        period = self._period_label(data["filters"], data["window"])
        rob_sec = int(data["filters"].get("robot_window_seconds") or 3)

        ws.set_row(0, 28)
        ws.merge_range(0, 0, 0, 19, f"vHealth Monthly Report: Campaigns & Targeted Audiences — {period}", fmt["title"])
        ws.set_row(1, 20)
        ws.merge_range(
            1, 0, 1, 19,
            f"Generated {fields.Datetime.now().strftime('%Y-%m-%d %H:%M UTC')} | Robot Click Burst Filter: ±{rob_sec}s | Unique Clickers = Clicked Reg + Clicked Non-Reg + Clicked Unclassified",
            fmt["subtitle"],
        )

        # Block 0: Original Group Data from Aetna (static baseline + pie chart)
        elig = data["eligibility"]
        static = elig.get("static_baseline") or {}
        has_static = bool(static.get("has_data"))
        static_te = int(static["total_eligible"]) if has_static else int(elig["eligible_contacts"])
        static_mm = int(static["marketable_members"]) if has_static else int(elig["marketable_members"])
        source_tag = f"Snapshot ({static.get('report_month') or 'All'})" if has_static else "Live Eligibility Fallback"

        r_idx = 3
        ws.set_row(r_idx, 22)
        ws.merge_range(r_idx, 0, r_idx, 2, f"Original Group Data from Aetna (static) — {source_tag}", fmt["section"])
        r_idx += 1
        self._write_table_headers(
            ws,
            r_idx,
            ["Total eligible members", "No email addresses or duplicate email address used", "Marketable members"],
            fmt["header"],
            row_height=34,
        )
        r_idx += 1
        ws.set_row(r_idx, 20)
        ws.write_number(r_idx, 0, static_te, fmt["int"])
        ws.write_formula(r_idx, 1, "=MAX(A6-C6, 0)", fmt["int"])
        ws.write_number(r_idx, 2, static_mm, fmt["int"])
        r_idx += 1
        ws.set_row(r_idx, 20)
        ws.write(r_idx, 0, "", fmt["text"])
        ws.write_formula(r_idx, 1, "=IFERROR(B6/A6, 0)", fmt["pct"])
        ws.write_formula(r_idx, 2, "=IFERROR(C6/A6, 0)", fmt["pct"])
        r_idx += 2

        ws.set_row(r_idx, 20)
        ws.write(r_idx, 0, "Marketable members", fmt["text"])
        ws.write_formula(r_idx, 1, "=C6", fmt["int"])
        ws.merge_range(
            r_idx, 2, r_idx, 3,
            static.get("note") or ("Entered static group baseline" if has_static else "Using live Eligible contacts until a static snapshot is saved"),
            fmt["note"],
        )
        r_idx += 1
        ws.set_row(r_idx, 20)
        ws.write(r_idx, 0, "Members in this report", fmt["text"])
        ws.write_number(r_idx, 1, elig["unique_traced_emails"], fmt["int"])
        ws.merge_range(r_idx, 2, r_idx, 3, "Unique recipient email addresses traced across selected campaigns", fmt["note"])
        r_idx += 1
        ws.set_row(r_idx, 28)
        ws.write(r_idx, 0, "Difference", fmt["total_label"])
        ws.write_formula(r_idx, 1, "=B9-B10", fmt["total_int"])
        ws.merge_range(
            r_idx, 2, r_idx, 3,
            "Positive = unengaged/excluded marketable members; negative = members reached outside static list (e.g. personal email or added post-snapshot)",
            fmt["note"],
        )

        pie = wb.add_chart({"type": "pie"})
        pie.add_series({
            "name": "Original Group Data from Aetna (static)",
            "categories": ["Result", 4, 1, 4, 2],
            "values": ["Result", 5, 1, 5, 2],
            "points": [
                {"fill": {"color": "#3366CC"}},
                {"fill": {"color": "#DC3912"}},
            ],
            "data_labels": {"percentage": True, "value": True, "separator": "\n"},
        })
        pie.set_title({"name": "Marketable vs No Email / Duplicate"})
        pie.set_legend({"position": "top"})
        pie.set_size({"width": 440, "height": 230})
        ws.insert_chart(3, 4, pie)

        # Block 1: Audience & Eligibility Reconciliation (below chart area)
        r_idx = 15
        ws.set_row(r_idx, 22)
        ws.merge_range(r_idx, 0, r_idx, 7, "Audience Eligibility & Marketable Member Reconciliation", fmt["section"])
        r_idx += 1
        elig_headers = ["Metric", "Count", "Share / Notes"]
        self._write_table_headers(ws, r_idx, ["Audience Metric", "Count", "Rate / Explanation"], fmt["header"], row_height=22)
        ws.merge_range(r_idx, 2, r_idx, 7, "Rate / Explanation", fmt["header"])
        r_idx += 1
        elig_rows = [
            ("Total Program Contacts (in Scope)", elig["total_program_contacts"], "All active/historical program contacts matching segment filters"),
            ("Eligible Contacts", elig["eligible_contacts"], "Contacts with Member Status = Eligible"),
            ("Marketable Unique Members", elig["marketable_members"], f"{elig['marketable_pct']:.2f}% of Eligible (valid unique email, not opted out/blacklisted)"),
            ("Non-Marketable / Missing Email / Duplicate", elig["non_marketable_or_duplicate"], f"{elig['non_marketable_pct']:.2f}% of Eligible (missing email, duplicate address, opt-out, or blacklisted)"),
            ("Unique Email Recipients in This Report", elig["unique_traced_emails"], "Distinct recipient addresses traced across selected campaigns"),
            ("Unengaged / Not Targeted in Period", elig["unengaged_or_not_targeted"], "Marketable members not traced in the selected period"),
            ("Excluded / Cancelled in Mailings", elig["unique_excluded_in_mailings"], "Opted-out, blacklisted, or invalid at dispatch time"),
            ("Registered Outside Eligibility Base", elig["registered_outside_eligibility_base"], "Members who registered with personal email addresses outside the eligibility list"),
        ]
        for lbl, cnt, note in elig_rows:
            ws.write(r_idx, 0, lbl, fmt["text"])
            ws.write_number(r_idx, 1, cnt, fmt["int"])
            ws.merge_range(r_idx, 2, r_idx, 7, note, fmt["note"])
            r_idx += 1

        r_idx += 1
        # Block 2: Campaign Performance Table
        headers = [
            "Campaign Type", "Audience Tag", "Internal Email Name", "Email Subject", "Send Date",
            "Targeted", "Delivered", "Unique Opens", "Unique Clickers", "Total Human Clicks",
            "Clicked & Registered", "Clicked & Non-Registered", "Clicked & Unclassified",
            "Open %", "Unique Click %", "CTOR %", "Unsubscribes", "Hard Bounce", "Soft Bounce", "Robot Clicks Excluded",
        ]
        rows_all = data["mailing_rows"]
        reg_seasonal = [r for r in rows_all if r["report_category"] == "seasonal_registered"]
        nonreg_seasonal = [r for r in rows_all if r["report_category"] == "seasonal_non_registered"]
        targeted_rows = [r for r in rows_all if r["report_category"] not in ("seasonal_registered", "seasonal_non_registered")]

        subtotal_excel_rows = []

        def _write_campaign_section(title_text, sec_rows):
            nonlocal r_idx
            if not sec_rows:
                return
            ws.set_row(r_idx, 22)
            ws.merge_range(r_idx, 0, r_idx, 19, title_text, fmt["section"])
            r_idx += 1
            self._write_table_headers(ws, r_idx, headers, fmt["header"])
            r_idx += 1
            start_er = r_idx + 1
            for row in sec_rows:
                er = r_idx + 1
                ws.write(r_idx, 0, CATEGORY_LABELS.get(row["report_category"], row["report_category"]), fmt["text"])
                ws.write(r_idx, 1, row["audience_tag"] or "Global / All", fmt["text"])
                ws.write(r_idx, 2, row["internal_name"], fmt["text_wrap"])
                ws.write(r_idx, 3, row["subject"], fmt["text_wrap"])
                ws.write(r_idx, 4, row["sent_date"], fmt["text"])
                ws.write_number(r_idx, 5, row["total"], fmt["int"])
                ws.write_number(r_idx, 6, row["delivered"], fmt["int"])
                ws.write_number(r_idx, 7, row["opened"], fmt["int"])
                ws.write_number(r_idx, 8, row["unique_clicks"], fmt["int"])
                ws.write_number(r_idx, 9, row["total_clicks"], fmt["int"])
                ws.write_number(r_idx, 10, row["clicked_registered"], fmt["int"])
                ws.write_number(r_idx, 11, row["clicked_non_registered"], fmt["int"])
                ws.write_number(r_idx, 12, row["clicked_unclassified"], fmt["int"])
                ws.write_formula(r_idx, 13, f"=IFERROR(H{er}/G{er}, 0)", fmt["pct"])
                ws.write_formula(r_idx, 14, f"=IFERROR(I{er}/G{er}, 0)", fmt["pct"])
                ws.write_formula(r_idx, 15, f"=IFERROR(I{er}/H{er}, 0)", fmt["pct"])
                ws.write_number(r_idx, 16, row["unsubscribed"], fmt["int"])
                ws.write_number(r_idx, 17, row["hard_bounced"], fmt["int"])
                ws.write_number(r_idx, 18, row["soft_bounced"], fmt["int"])
                ws.write_number(r_idx, 19, row["robot_clicks"], fmt["int"])
                r_idx += 1
            end_er = r_idx
            tot_er = r_idx + 1
            ws.write(r_idx, 0, f"{title_text} — Subtotal", fmt["total_label"])
            ws.write(r_idx, 1, f"{len(sec_rows)} mailing(s)", fmt["total_label"])
            ws.write(r_idx, 2, "", fmt["total_label"])
            ws.write(r_idx, 3, "", fmt["total_label"])
            ws.write(r_idx, 4, "", fmt["total_label"])
            for col_i, col_let in ((5, "F"), (6, "G"), (7, "H"), (8, "I"), (9, "J"), (10, "K"), (11, "L"), (12, "M"), (16, "Q"), (17, "R"), (18, "S"), (19, "T")):
                ws.write_formula(r_idx, col_i, f"=SUM({col_let}{start_er}:{col_let}{end_er})", fmt["total_int"])
            ws.write_formula(r_idx, 13, f"=IFERROR(H{tot_er}/G{tot_er}, 0)", fmt["total_pct"])
            ws.write_formula(r_idx, 14, f"=IFERROR(I{tot_er}/G{tot_er}, 0)", fmt["total_pct"])
            ws.write_formula(r_idx, 15, f"=IFERROR(I{tot_er}/H{tot_er}, 0)", fmt["total_pct"])
            subtotal_excel_rows.append(tot_er)
            r_idx += 2

        _write_campaign_section("1. Registered Seasonal Campaigns", reg_seasonal)
        _write_campaign_section("2. Non-Registered Seasonal Campaigns", nonreg_seasonal)
        _write_campaign_section("3. Targeted / Regional & Other Campaigns", targeted_rows)

        if not subtotal_excel_rows:
            ws.set_row(r_idx, 22)
            ws.merge_range(r_idx, 0, r_idx, 19, "Campaign Performance", fmt["section"])
            r_idx += 1
            self._write_table_headers(ws, r_idx, headers, fmt["header"])
            r_idx += 1
            ws.merge_range(r_idx, 0, r_idx, 19, "No campaign mailings matched the selected filters/period.", fmt["text"])
            r_idx += 2
        else:
            gt_er = r_idx + 1
            ws.write(r_idx, 0, "GRAND TOTAL (All Campaigns)", fmt["total_label"])
            ws.write(r_idx, 1, f"{len(rows_all)} mailing(s)", fmt["total_label"])
            ws.write(r_idx, 2, "", fmt["total_label"])
            ws.write(r_idx, 3, "", fmt["total_label"])
            ws.write(r_idx, 4, "", fmt["total_label"])
            for col_i, col_let in ((5, "F"), (6, "G"), (7, "H"), (8, "I"), (9, "J"), (10, "K"), (11, "L"), (12, "M"), (16, "Q"), (17, "R"), (18, "S"), (19, "T")):
                refs = ",".join(f"{col_let}{sr}" for sr in subtotal_excel_rows)
                ws.write_formula(r_idx, col_i, f"=SUM({refs})", fmt["total_int"])
            ws.write_formula(r_idx, 13, f"=IFERROR(H{gt_er}/G{gt_er}, 0)", fmt["total_pct"])
            ws.write_formula(r_idx, 14, f"=IFERROR(I{gt_er}/G{gt_er}, 0)", fmt["total_pct"])
            ws.write_formula(r_idx, 15, f"=IFERROR(I{gt_er}/H{gt_er}, 0)", fmt["total_pct"])
            r_idx += 2

        # Block 3: Sub-Client Click Engagement Breakdown
        ws.set_row(r_idx, 22)
        ws.merge_range(r_idx, 0, r_idx, 10, "Sub-Client Click Engagement Breakdown (Groups by Click Engagement)", fmt["section"])
        r_idx += 1
        sc_headers = [
            "Sub-Client", "Targeted", "Delivered", "Unique Opens", "Unique Clickers",
            "Total Human Clicks", "Clicked & Reg", "Clicked & Non-Reg", "Clicked & Unclassified",
            "Open %", "Unique Click %",
        ]
        self._write_table_headers(ws, r_idx, sc_headers, fmt["header"], row_height=24)
        r_idx += 1
        sc_start = r_idx + 1
        sc_rows = data["sub_client_rows"]
        if not sc_rows:
            ws.merge_range(r_idx, 0, r_idx, 10, "No sub-client trace data for the selected filters.", fmt["text"])
            r_idx += 1
        else:
            for sc in sc_rows:
                er = r_idx + 1
                ws.write(r_idx, 0, sc["sub_client"], fmt["text"])
                ws.write_number(r_idx, 1, sc["total"], fmt["int"])
                ws.write_number(r_idx, 2, sc["delivered"], fmt["int"])
                ws.write_number(r_idx, 3, sc["opened"], fmt["int"])
                ws.write_number(r_idx, 4, sc["clicked"], fmt["int"])
                ws.write_number(r_idx, 5, sc["total_clicks"], fmt["int"])
                ws.write_number(r_idx, 6, sc["clicked_registered"], fmt["int"])
                ws.write_number(r_idx, 7, sc["clicked_non_registered"], fmt["int"])
                ws.write_number(r_idx, 8, sc["clicked_unclassified"], fmt["int"])
                ws.write_formula(r_idx, 9, f"=IFERROR(D{er}/C{er}, 0)", fmt["pct"])
                ws.write_formula(r_idx, 10, f"=IFERROR(E{er}/C{er}, 0)", fmt["pct"])
                r_idx += 1
            sc_end = r_idx
            tot_er = r_idx + 1
            ws.write(r_idx, 0, "Sub-Client Total (Reconciled)", fmt["total_label"])
            for col_i, col_let in ((1, "B"), (2, "C"), (3, "D"), (4, "E"), (5, "F"), (6, "G"), (7, "H"), (8, "I")):
                ws.write_formula(r_idx, col_i, f"=SUM({col_let}{sc_start}:{col_let}{sc_end})", fmt["total_int"])
            ws.write_formula(r_idx, 9, f"=IFERROR(D{tot_er}/C{tot_er}, 0)", fmt["total_pct"])
            ws.write_formula(r_idx, 10, f"=IFERROR(E{tot_er}/C{tot_er}, 0)", fmt["total_pct"])
            r_idx += 1

        self._fit_columns(ws, [26, 24, 28, 36, 19, 11, 11, 13, 14, 15, 14, 16, 16, 11, 13, 11, 13, 12, 12, 15])

    def _write_group_data_history_tab(self, wb, fmt, history_rows):
        ws = wb.add_worksheet("GroupDataHistory")
        ws.hide_gridlines(2)
        headers = [
            "Updated On", "Updated By", "Month / Scope",
            "Total Eligible Members", "No Email / Duplicate", "No Email %",
            "Marketable Members", "Marketable %", "Note",
        ]
        self._write_table_headers(ws, 0, headers, fmt["header"], row_height=26)
        r_idx = 1
        if not history_rows:
            ws.merge_range(r_idx, 0, r_idx, 8, "No static group eligibility snapshots recorded yet.", fmt["text"])
        else:
            for row in history_rows:
                ws.write(r_idx, 0, row.get("updated_on") or "", fmt["text"])
                ws.write(r_idx, 1, row.get("updated_by") or "", fmt["text"])
                ws.write(r_idx, 2, row.get("report_month") or "All / Default", fmt["text"])
                ws.write_number(r_idx, 3, int(row.get("total_eligible") or 0), fmt["int"])
                ws.write_number(r_idx, 4, int(row.get("no_email_or_duplicate") or 0), fmt["int"])
                ws.write_number(r_idx, 5, float(row.get("no_email_or_duplicate_pct") or 0.0) / 100.0, fmt["pct"])
                ws.write_number(r_idx, 6, int(row.get("marketable_members") or 0), fmt["int"])
                ws.write_number(r_idx, 7, float(row.get("marketable_pct") or 0.0) / 100.0, fmt["pct"])
                ws.write(r_idx, 8, row.get("note") or "", fmt["text_wrap"])
                r_idx += 1
        self._fit_columns(ws, [20, 22, 16, 20, 20, 12, 18, 13, 40])

    def _write_segment_tab(self, wb, fmt, sheet_name, seg_key, seg_label, rows):
        ws = wb.add_worksheet(sheet_name)
        ws.hide_gridlines(2)
        headers = [
            seg_label, "Targeted", "Delivered", "Unique Opens", "Unique Clickers",
            "Total Human Clicks", "Unique Click Contacts", "Robot Clicks",
            "Clicked & Reg", "Clicked & Non-Reg", "Clicked & Unclassified",
            "Bounced", "Open %", "Unique Click %", "CTOR %",
        ]
        self._write_table_headers(ws, 0, headers, fmt["header"])
        r_idx = 1
        for r in rows:
            er = r_idx + 1
            ws.write(r_idx, 0, r.get(seg_key) or "Unspecified", fmt["text"])
            ws.write_number(r_idx, 1, r["total"], fmt["int"])
            ws.write_number(r_idx, 2, r["delivered"], fmt["int"])
            ws.write_number(r_idx, 3, r["opened"], fmt["int"])
            ws.write_number(r_idx, 4, r["clicked"], fmt["int"])
            ws.write_number(r_idx, 5, r["total_clicks"], fmt["int"])
            ws.write_number(r_idx, 6, r["unique_click_contacts"], fmt["int"])
            ws.write_number(r_idx, 7, r["robot_clicks"], fmt["int"])
            ws.write_number(r_idx, 8, r["clicked_registered"], fmt["int"])
            ws.write_number(r_idx, 9, r["clicked_non_registered"], fmt["int"])
            ws.write_number(r_idx, 10, r["clicked_unclassified"], fmt["int"])
            ws.write_number(r_idx, 11, r["bounced"], fmt["int"])
            ws.write_formula(r_idx, 12, f"=IFERROR(D{er}/C{er}, 0)", fmt["pct"])
            ws.write_formula(r_idx, 13, f"=IFERROR(E{er}/C{er}, 0)", fmt["pct"])
            ws.write_formula(r_idx, 14, f"=IFERROR(E{er}/D{er}, 0)", fmt["pct"])
            r_idx += 1
        self._fit_columns(ws, [32, 11, 11, 13, 14, 15, 16, 12, 14, 15, 16, 11, 11, 13, 11])

    def _write_clicks_tab(self, wb, fmt, sheet_name, click_rows):
        ws = wb.add_worksheet(sheet_name)
        ws.hide_gridlines(2)
        headers = [
            "Sent Timestamp", "Category", "Email Subject", "Click Date", "Days Between Sent & Click",
            "URL Clicked", "Email", "Contact Name", "Sub-Client", "Country", "Cohort", "Language",
            "Reg Status", "App Registered", "App UNIQUE Registered", "Registration Date",
            "In Attribution Window", "Is Robot", "Is Non-CTA", "Click IP",
        ]
        self._write_table_headers(ws, 0, headers, fmt["header"])
        for r_idx, c in enumerate(click_rows, start=1):
            ws.write(r_idx, 0, c["sent_timestamp"], fmt["text"])
            ws.write(r_idx, 1, CATEGORY_LABELS.get(c["report_category"], c["report_category"]), fmt["text"])
            ws.write(r_idx, 2, c["email_subject"], fmt["text"])
            ws.write(r_idx, 3, c["click_date"], fmt["text"])
            ws.write_number(r_idx, 4, c["days_between"], fmt["dec"])
            ws.write(r_idx, 5, c["url_clicked"] or "", fmt["text"])
            ws.write(r_idx, 6, c["email"] or "", fmt["text"])
            ws.write(r_idx, 7, c["contact_name"] or "", fmt["text"])
            ws.write(r_idx, 8, c["sub_client"] or "", fmt["text"])
            ws.write(r_idx, 9, c["country"] or "", fmt["text"])
            ws.write(r_idx, 10, c["cohort_group"] or "", fmt["text"])
            ws.write(r_idx, 11, c["language"] or "", fmt["text"])
            ws.write(r_idx, 12, c["registration_status"], fmt["text"])
            ws.write(r_idx, 13, c["app_registered"], fmt["text"])
            ws.write(r_idx, 14, c["app_unique_registered"], fmt["text"])
            ws.write(r_idx, 15, c["registration_date"], fmt["text"])
            ws.write(r_idx, 16, "Yes" if c["in_attribution_window"] else "No", fmt["text"])
            ws.write(r_idx, 17, "Yes" if c["is_robot"] else "No", fmt["text"])
            ws.write(r_idx, 18, "Yes" if c["is_non_cta"] else "No", fmt["text"])
            ws.write(r_idx, 19, c.get("click_ip") or "", fmt["text"])
        self._fit_columns(ws, [19, 18, 32, 19, 14, 42, 28, 22, 24, 16, 14, 12, 14, 14, 16, 15, 14, 10, 10, 15])

    def _write_raw_mailings_tab(self, wb, fmt, mailing_rows):
        ws = wb.add_worksheet("ReportRaw")
        ws.hide_gridlines(2)
        headers = [
            "Mailing ID", "Category", "Audience Tag", "Internal Name", "Email Subject", "Mailing List",
            "Action Group", "Step #", "State", "Send Date", "Targeted", "Sent Attempts", "Delivered",
            "Unique Opens", "Bot-Only Opens", "Unique Clickers", "Total Human Clicks", "Robot Clicks",
            "Non-CTA Clicks", "Clicked & Reg", "Clicked & Non-Reg", "Clicked & Unclassified",
            "Unsubscribes", "Hard Bounce", "Soft Bounce", "Total Bounce", "Failed / Cancelled",
            "SES Confirmed Delivered", "SES Complaints",
        ]
        self._write_table_headers(ws, 0, headers, fmt["header"])
        for r_idx, m in enumerate(mailing_rows, start=1):
            ws.write_number(r_idx, 0, m["id"], fmt["int"])
            ws.write(r_idx, 1, CATEGORY_LABELS.get(m["report_category"], m["report_category"]), fmt["text"])
            ws.write(r_idx, 2, m["audience_tag"], fmt["text"])
            ws.write(r_idx, 3, m["internal_name"], fmt["text"])
            ws.write(r_idx, 4, m["subject"], fmt["text"])
            ws.write(r_idx, 5, m["mailing_list_name"], fmt["text"])
            ws.write(r_idx, 6, m["action_group_name"], fmt["text"])
            ws.write_number(r_idx, 7, m["step_number"], fmt["int"])
            ws.write(r_idx, 8, m["state"], fmt["text"])
            ws.write(r_idx, 9, m["sent_date"], fmt["text"])
            ws.write_number(r_idx, 10, m["total"], fmt["int"])
            ws.write_number(r_idx, 11, m["sent"], fmt["int"])
            ws.write_number(r_idx, 12, m["delivered"], fmt["int"])
            ws.write_number(r_idx, 13, m["opened"], fmt["int"])
            ws.write_number(r_idx, 14, m["bot_only_opens"], fmt["int"])
            ws.write_number(r_idx, 15, m["unique_clicks"], fmt["int"])
            ws.write_number(r_idx, 16, m["total_clicks"], fmt["int"])
            ws.write_number(r_idx, 17, m["robot_clicks"], fmt["int"])
            ws.write_number(r_idx, 18, m["non_cta_clicks"], fmt["int"])
            ws.write_number(r_idx, 19, m["clicked_registered"], fmt["int"])
            ws.write_number(r_idx, 20, m["clicked_non_registered"], fmt["int"])
            ws.write_number(r_idx, 21, m["clicked_unclassified"], fmt["int"])
            ws.write_number(r_idx, 22, m["unsubscribed"], fmt["int"])
            ws.write_number(r_idx, 23, m["hard_bounced"], fmt["int"])
            ws.write_number(r_idx, 24, m["soft_bounced"], fmt["int"])
            ws.write_number(r_idx, 25, m["bounced"], fmt["int"])
            ws.write_number(r_idx, 26, m["failed"], fmt["int"])
            ws.write_number(r_idx, 27, m.get("ses_confirmed_delivered", 0), fmt["int"])
            ws.write_number(r_idx, 28, m.get("ses_complaints", 0), fmt["int"])
        self._fit_columns(ws, [10, 18, 16, 26, 34, 24, 24, 8, 10, 19, 10, 12, 11, 13, 13, 14, 15, 12, 12, 13, 14, 15, 12, 12, 12, 12, 14, 18, 14])

    @api.model
    def generate_monthly_xlsx(self, report_type="launch_emails", filters=None):
        try:
            import xlsxwriter
        except ImportError as exc:
            raise UserError(_("xlsxwriter Python library is required for Excel exports: %s") % exc)

        filters = dict(filters or {})
        data = self.env["drip.reporting.dashboard"].get_monthly_report_data(report_type=report_type, filters=filters)

        output = io.BytesIO()
        wb = xlsxwriter.Workbook(output, {"in_memory": True})
        fmt = self._create_formats(wb)

        if report_type == "launch_emails":
            self._write_launch_result_sheet(wb, fmt, data)
            self._write_segment_tab(wb, fmt, "SubClientBreakdown", "sub_client", "Sub-Client", data["sub_client_rows"])
            prefix = "vHealth_Report_Launch_Emails"
        else:
            self._write_campaigns_result_sheet(wb, fmt, data)
            self._write_group_data_history_tab(wb, fmt, data["eligibility"].get("baseline_history") or [])
            self._write_segment_tab(wb, fmt, "CountryBreakdown", "country", "Country", data["country_rows"])
            self._write_segment_tab(wb, fmt, "CohortBreakdown", "cohort", "Cohort Group", data["cohort_rows"])
            self._write_segment_tab(wb, fmt, "LanguageBreakdown", "language", "Language", data["language_rows"])
            prefix = "vHealth_Report_Campaigns"

        self._write_clicks_tab(wb, fmt, "ClicksOUTPUT", data["human_clicks"])
        self._write_clicks_tab(wb, fmt, "RobotClicksExcluded", data["robot_clicks"])
        self._write_raw_mailings_tab(wb, fmt, data["mailing_rows"])

        wb.close()
        raw_bytes = output.getvalue()
        period_slug = self._period_label(filters, data["window"]).replace(" ", "_").replace("/", "-")
        filename = f"{prefix}_{period_slug}.xlsx"
        return {
            "filename": filename,
            "content_b64": base64.b64encode(raw_bytes).decode("ascii"),
            "report_type": report_type,
        }
