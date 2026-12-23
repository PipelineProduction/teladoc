import base64
import json
from datetime import timedelta
from unittest.mock import MagicMock, patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPipelineEmailMarketingCore(TransactionCase):
    def test_models_and_menus_loaded(self):
        for model_name in (
            "drip.product.mapping",
            "drip.mailing.list.rule",
            "drip.gsheet.connection",
            "drip.gsheet.sync.rule",
            "drip.gsheet.mapping",
            "drip.gsheet.queue",
            "drip.eligibility.import",
            "drip.registration.import",
            "drip.member.removal",
            "drip.action.group",
            "drip.action.group.step",
            "drip.action.group.schedule",
            "drip.action.group.schedule.line",
            "drip.schedule.action.group.wizard",
            "drip.rebuild.mailing.lists.wizard",
        ):
            self.assertIn(model_name, self.env)

        root_menu = self.env.ref("pipeline_email_marketing.menu_drip_process_root", raise_if_not_found=False)
        self.assertTrue(root_menu)
        self.assertEqual(root_menu.name, "Pipeline Email marketing")

    def test_dynamic_list_rules_and_rebuild_preserves_opt_out(self):
        List = self.env["mailing.list"]
        Contact = self.env["mailing.contact"]
        Rule = self.env["drip.mailing.list.rule"]
        Rebuild = self.env["drip.rebuild.mailing.lists.wizard"]

        reg_list = List.create({"name": "Client B Registered"})
        seg_a_list = List.create({"name": "Client B Segment A"})

        c1 = Contact.create({
            "name": "Alice",
            "email": "alice@clientb.com",
            "x_studio_vhealth_contact": True,
            "x_studio_app_registered": "Yes",
            "x_studio_cohort_group": "Segment A",
        })
        c2 = Contact.create({
            "name": "Bob",
            "email": "bob@clientb.com",
            "x_studio_vhealth_contact": False,
            "x_studio_app_registered": "Yes",
            "x_studio_cohort_group": "Segment A",
        })
        # Stale contact that should be removed during rebuild
        stale = Contact.create({
            "name": "Stale",
            "email": "stale@clientb.com",
            "x_studio_vhealth_contact": True,
            "x_studio_app_registered": "No",
            "list_ids": [(4, reg_list.id)],
        })
        # Mark Alice opted out on reg_list to ensure rebuild preserves subscription opt_out
        c1.write({"list_ids": [(4, reg_list.id)]})
        c1.subscription_ids.filtered(lambda s: s.list_id == reg_list).write({"opt_out": True})

        r_reg = Rule.create({
            "name": "Registered Rule",
            "mailing_list_id": reg_list.id,
            "require_active_member": True,
            "filter_domain": "[('x_studio_app_registered', '=', 'Yes')]",
        })
        r_seg = Rule.create({
            "name": "Segment A Rule",
            "mailing_list_id": seg_a_list.id,
            "require_active_member": True,
            "filter_domain": "[('x_studio_cohort_group', '=', 'Segment A')]",
        })

        wiz = Rebuild.create({"rule_ids": [(6, 0, [r_reg.id, r_seg.id])]})
        wiz.action_rebuild_lists()
        self.assertEqual(wiz.state, "done")
        self.assertIn(c1.id, reg_list.contact_ids.ids)
        self.assertNotIn(c2.id, reg_list.contact_ids.ids)
        self.assertNotIn(stale.id, reg_list.contact_ids.ids)
        self.assertIn(c1.id, seg_a_list.contact_ids.ids)
        self.assertTrue(c1.subscription_ids.filtered(lambda s: s.list_id == reg_list).opt_out)

    def test_imports_product_mapping_and_removal(self):
        Product = self.env["drip.product.mapping"]
        List = self.env["mailing.list"]
        Rule = self.env["drip.mailing.list.rule"]
        Contact = self.env["mailing.contact"]

        seg_list = List.create({"name": "All Gold Members"})
        Product.create({
            "name": "G01",
            "product_value": "client-gold-01",
            "cohort_name": "Gold",
            "target_mailing_list_id": seg_list.id,
        })
        Rule.create({
            "name": "Registered Global",
            "default_list_name": "Registered Members Global",
            "require_active_member": True,
            "filter_domain": "[('x_studio_app_registered', '=', 'Yes')]",
            "auto_assign_on_import": True,
        })

        elig_csv = "email,first_name,last_name,language,product_code\nuser1@clientc.com,Cara,Lopez,spanish,client-gold-01\n"
        elig_batch = self.env["drip.eligibility.import"].create({
            "name": "Week 1 Eligibility",
            "import_file": base64.b64encode(elig_csv.encode("utf-8")).decode("ascii"),
            "list_name_pattern": "Launch Cohort {launch_date}",
        })
        elig_batch.action_process_import()
        self.assertEqual(elig_batch.import_status, "Completed")
        c = Contact.search([("email", "=", "user1@clientc.com")], limit=1)
        self.assertTrue(c)
        self.assertEqual(c.x_studio_aetna_language, "Spanish")
        self.assertEqual(c.x_studio_cohort_group, "Gold")
        self.assertIn(seg_list.id, c.list_ids.ids)

        reg_csv = "Client email,Product Code,Client Name,Client Surname,Client Created Date\nuser1@clientc.com,client-gold-01,Cara,Lopez,2026-11-30\n"
        reg_batch = self.env["drip.registration.import"].create({
            "name": "Week 1 Registration",
            "import_file": base64.b64encode(reg_csv.encode("utf-8")).decode("ascii"),
            "push_to_gsheet": False,
        })
        reg_batch.action_process_import()
        self.assertEqual(reg_batch.import_status, "completed")
        self.assertEqual(c.x_studio_app_registered, "Yes")
        self.assertTrue(c.x_studio_location_us_or_canada)
        self.assertIn("Registered Members Global", c.list_ids.mapped("name"))

        # Weekly registration defaults Location US or Canada? = True unless explicitly False or non-US/CA
        reg_loc_csv = (
            "Client email,Client Name,Client Surname,Client Country,Location US or Canada?\n"
            "reg.blank@clientc.com,Blank,Country,,\n"
            "reg.usa@clientc.com,Usa,Alias,United States of America,\n"
            "reg.uk@clientc.com,Uk,Member,United Kingdom,\n"
            "reg.explicit.no@clientc.com,Explicit,False,US,No\n"
        )
        reg_loc_batch = self.env["drip.registration.import"].create({
            "name": "Week 1 Location Rule Test",
            "import_file": base64.b64encode(reg_loc_csv.encode("utf-8")).decode("ascii"),
            "push_to_gsheet": False,
        })
        reg_loc_batch.action_process_import()
        self.assertEqual(reg_loc_batch.import_status, "completed")
        c_blank = Contact.search([("email", "=", "reg.blank@clientc.com")], limit=1)
        c_usa = Contact.search([("email", "=", "reg.usa@clientc.com")], limit=1)
        c_uk = Contact.search([("email", "=", "reg.uk@clientc.com")], limit=1)
        c_no = Contact.search([("email", "=", "reg.explicit.no@clientc.com")], limit=1)
        self.assertTrue(c_blank.x_studio_location_us_or_canada)
        self.assertTrue(c_usa.x_studio_location_us_or_canada)
        self.assertFalse(c_uk.x_studio_location_us_or_canada)
        self.assertFalse(c_no.x_studio_location_us_or_canada)

        rem_csv = "Email,Member Status\nuser1@clientc.com,Remove\n"
        rem_batch = self.env["drip.member.removal"].create({
            "name": "Removal Test",
            "import_file": base64.b64encode(rem_csv.encode("utf-8")).decode("ascii"),
            "removal_mode": "soft_status",
        })
        rem_batch.action_process_removal()
        self.assertEqual(rem_batch.removed_contacts, 1)
        self.assertFalse(c.x_studio_vhealth_contact)
        self.assertEqual(c.x_studio_aetna_member_status, "Removed")

    def test_action_group_custom_interval_and_catchup(self):
        ActionGroup = self.env["drip.action.group"]
        List = self.env["mailing.list"]
        Contact = self.env["mailing.contact"]
        Mailing = self.env["mailing.mailing"]
        Wizard = self.env["drip.schedule.action.group.wizard"]

        tmpl = Mailing.create({
            "subject": "Welcome Step 1",
            "is_template": True,
            "body_html": "<p>Hello</p>",
            "body_arch": "<p>Hello</p>",
        })
        src_list = List.create({"name": "Client B Launch List"})
        dest_list = List.create({"name": "Client B Followup"})
        c_elig = Contact.create({"name": "Elig", "email": "elig@clientb.com", "list_ids": [(4, src_list.id)], "x_studio_app_registered": "No"})
        Contact.create({"name": "Reg", "email": "reg@clientb.com", "list_ids": [(4, src_list.id)], "x_studio_app_registered": "Yes"})

        ag = ActionGroup.create({
            "name": "Client B Onboarding",
            "exclude_registered": True,
            "exclusion_domain": "[('x_studio_app_registered', '!=', 'Yes')]",
            "step_ids": [
                (0, 0, {"sequence": 10, "action_type": "send_email", "mailing_template_id": tmpl.id, "delay_days": 7}),
                (0, 0, {"sequence": 20, "action_type": "send_email", "mailing_template_id": tmpl.id, "delay_days": 7}),
                (0, 0, {"sequence": 30, "action_type": "add_to_list", "target_mailing_list_id": dest_list.id, "delay_days": 0}),
            ],
        })

        wiz = Wizard.create({
            "mailing_list_id": src_list.id,
            "action_group_id": ag.id,
            "schedule_type": "now",
            "custom_interval_minutes": 10,
        })
        self.assertIn("+10 min", wiz.summary_html)
        action = wiz.action_schedule()
        sched = self.env["drip.action.group.schedule"].browse(action["res_id"])
        self.assertEqual(sched.state, "running")
        self.assertEqual(sched.current_step, 1)
        first_mailing = sched.execution_line_ids[:1].mailing_id
        self.assertTrue(first_mailing)
        self.assertNotEqual(first_mailing.state, "in_queue")
        delta = sched.next_execution_date - fields.Datetime.now()
        self.assertGreaterEqual(delta, timedelta(minutes=8))
        self.assertLessEqual(delta, timedelta(minutes=11))

        # Backdate next_execution_date to verify Cycle 2 email dispatch + Cycle 3 catch-up
        sched.write({"next_execution_date": fields.Datetime.now() - timedelta(minutes=5)})
        sched.action_process_due_campaigns()
        self.assertEqual(sched.current_step, 2)
        second_mailing = sched.execution_line_ids.filtered(lambda l: l.cycle_number == 2)[:1].mailing_id
        self.assertTrue(second_mailing)
        self.assertNotEqual(second_mailing.state, "in_queue")
        self.assertNotIn("Sync failed", sched.execution_log or "")

        sched.write({"next_execution_date": fields.Datetime.now() - timedelta(minutes=5)})
        sched.action_process_due_campaigns()
        self.assertEqual(sched.state, "completed")
        self.assertIn(dest_list.id, c_elig.list_ids.ids)

        with self.assertRaises(ValidationError):
            sched.write({"custom_interval_minutes": -1})

    def test_gsheet_connection_service_account_push_and_rule_based_pull(self):
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("ascii")
        sa_json = json.dumps({
            "client_email": "sync@test-project.iam.gserviceaccount.com",
            "private_key": pem,
            "token_uri": "https://oauth2.googleapis.com/token",
        })

        conn = self.env["drip.gsheet.connection"].create({
            "name": "Client B Tracker",
            "auth_type": "service_account",
            "spreadsheet_url": "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz/edit#gid=0",
            "service_account_json": sa_json,
        })
        self.assertEqual(conn.spreadsheet_id, "1AbCdEfGhIjKlMnOpQrStUvWxYz")
        self.assertEqual(conn.service_account_email, "sync@test-project.iam.gserviceaccount.com")
        assertion = conn._mint_jwt_assertion(conn._parse_service_account_data())
        self.assertEqual(len(assertion.split(".")), 3)

        target_list = self.env["mailing.list"].create({"name": "Pulled Leads"})
        email_field = self.env["ir.model.fields"].search([("model", "=", "mailing.contact"), ("name", "=", "email")], limit=1)
        fname_field = self.env["ir.model.fields"].search([("model", "=", "mailing.contact"), ("name", "=", "x_studio_first_name")], limit=1)

        rule_upsert = self.env["drip.gsheet.sync.rule"].create({
            "name": "Pull Leads Upsert",
            "connection_id": conn.id,
            "worksheet_name": "Leads",
            "direction": "bidirectional",
            "pull_target_mode": "upsert_contacts",
            "pull_mailing_list_id": target_list.id,
            "match_sheet_header": "Email",
            "match_key_field_id": email_field.id,
            "mapping_ids": [
                (0, 0, {"sequence": 10, "sheet_header": "Email", "contact_field_id": email_field.id, "transform": "lower", "is_key": True}),
                (0, 0, {"sequence": 20, "sheet_header": "First Name", "contact_field_id": fname_field.id}),
            ],
        })

        mock_token_resp = MagicMock()
        mock_token_resp.raise_for_status = MagicMock()
        mock_token_resp.json.return_value = {"access_token": "tok_123"}

        mock_get_resp = MagicMock()
        mock_get_resp.ok = True
        mock_get_resp.content = b"{}"
        mock_get_resp.json.return_value = {
            "values": [
                ["Email", "First Name"],
                ["LEAD1@CLIENTB.COM", "Jordan"],
            ]
        }

        with patch("odoo.addons.pipeline_email_marketing.models.gsheet_connection.requests.post", return_value=mock_token_resp), \
             patch("odoo.addons.pipeline_email_marketing.models.gsheet_connection.requests.request", return_value=mock_get_resp):
            rule_upsert.action_pull_now()

        pulled = self.env["mailing.contact"].search([("email", "=", "lead1@clientb.com")], limit=1)
        self.assertTrue(pulled)
        self.assertEqual(pulled.x_studio_first_name, "Jordan")
        self.assertIn(target_list.id, pulled.list_ids.ids)

    def test_setup_wizard_preset_legacy_csv_headers_and_cohort_swap(self):
        Contact = self.env["mailing.contact"]
        List = self.env["mailing.list"]

        wiz = self.env["drip.setup.wizard"].create({
            "product_mappings_text": "001|prod-001|TH + MH|All Contacts - TH + MH\n002|prod-002|TH|All Contacts - TH",
        })
        wiz.action_apply_standard_config()
        self.assertEqual(wiz.state, "done")
        wiz2 = self.env["drip.setup.wizard"].create({
            "product_mappings_text": "001|prod-001|TH + MH|All Contacts - TH + MH\n002|prod-002|TH|All Contacts - TH",
        })
        wiz2.action_apply_standard_config()
        self.assertEqual(self.env["drip.product.mapping"].search_count([("name", "=", "001")]), 1)

        # Import legacy CSV headers (first time cohort TH, then updated to TH + MH)
        csv1 = (
            "Email,x_studio_first_name,x_studio_last_name,x_studio_aetna_language,x_studio_cohort_group,x_studio_aetna_access_code\n"
            "member_a@clienta.com,Ana,Silva,Spanish,TH,ACC-100\n"
        )
        batch1 = self.env["drip.eligibility.import"].create({
            "name": "Legacy Compat Batch 1",
            "import_file": base64.b64encode(csv1.encode("utf-8")).decode("ascii"),
        })
        batch1.action_process_import()
        c = Contact.search([("email", "=", "member_a@clienta.com")], limit=1)
        self.assertEqual(c.x_studio_aetna_language, "Spanish")
        self.assertEqual(c.x_studio_aetna_access_code, "ACC-100")
        list_th = List.search([("name", "=", "All Contacts - TH")], limit=1)
        list_thmh = List.search([("name", "=", "All Contacts - TH + MH")], limit=1)
        self.assertIn(list_th.id, c.list_ids.ids)

        # Re-import with updated cohort TH + MH -> removes TH and adds TH + MH automatically
        csv2 = "Email,x_studio_cohort_group\nmember_a@clienta.com,TH + MH\n"
        batch2 = self.env["drip.eligibility.import"].create({
            "name": "Legacy Compat Batch 2",
            "import_file": base64.b64encode(csv2.encode("utf-8")).decode("ascii"),
        })
        batch2.action_process_import()
        self.assertNotIn(list_th.id, c.list_ids.ids)
        self.assertIn(list_thmh.id, c.list_ids.ids)

        # Legacy removal column alias check
        rem_csv = "Email,AETNA Member Status\nmember_a@clienta.com,Remove\n"
        rem = self.env["drip.member.removal"].create({
            "name": "Legacy Removal Alias",
            "import_file": base64.b64encode(rem_csv.encode("utf-8")).decode("ascii"),
            "removal_mode": "soft_status",
        })
        rem.action_process_removal()
        self.assertEqual(rem.removed_contacts, 1)
        self.assertFalse(c.x_studio_vhealth_contact)

    def test_cleanup_orphaned_legacy_views_deactivates_broken_undefined_view(self):
        base_tree = self.env.ref("mass_mailing.mailing_contact_view_tree")
        with patch.object(type(self.env["ir.ui.view"]), "_check_xml", lambda _s: None):
            broken_view = self.env["ir.ui.view"].create({
                "name": "studio.broken.legacy.contact.tree",
                "model": "mailing.contact",
                "inherit_id": base_tree.id,
                "arch_db": (
                    '<xpath expr="//field[@name=\'email\']" position="after">'
                    '<field name="x_studio_nonexistent_removed_field"/>'
                    "</xpath>"
                ),
                "active": True,
            })
        disabled = self.env["drip.setup.wizard"]._cleanup_orphaned_legacy_views()
        self.assertGreaterEqual(disabled, 1)
        self.assertFalse(broken_view.active)

    def test_restored_custom_fields_and_display_labels(self):
        Contact = self.env["mailing.contact"]
        self.assertEqual(Contact._fields["x_studio_vhealth_contact"].string, "Program Contact")
        self.assertEqual(Contact._fields["x_studio_aetna_member_status"].string, "AETNA Member Status")
        self.assertEqual(Contact._fields["x_studio_cohort_group"].string, "Cohort Group")
        self.assertEqual(Contact._fields["x_studio_aetna_language"].string, "Aetna Language")
        self.assertEqual(Contact._fields["x_studio_aetna_access_code"].string, "Aetna - Access Code")
        self.assertEqual(Contact._fields["x_studio_app_registered"].string, "App - Registered")
        self.assertEqual(Contact._fields["x_studio_app_unique_registered"].string, "App - UNIQUE Registered")
        self.assertEqual(Contact._fields["x_studio_location_us_or_canada"].string, "Location US or Canada?")
        self.assertEqual(Contact._fields["x_studio_check_for_engagement"].string, "Check for engagement")
        self.assertIn("x_studio_family_invite_form_url", Contact._fields)
        self.assertIn("x_studio_dependent_email", Contact._fields)
        self.assertIn("x_studio_is_group_talent_trust", Contact._fields)
        self.assertIn("x_studio_vhealth90", Contact._fields)
        self.assertIn("x_studio_aetna_consultation", Contact._fields)

    def test_qweb_x_studio_templates_render_natively(self):
        Contact = self.env["mailing.contact"]
        Mailing = self.env["mailing.mailing"]
        c = Contact.create({
            "name": "Maria",
            "email": "maria@clienta.com",
            "x_studio_first_name": "Maria",
            "x_studio_aetna_language": "Spanish",
            "x_studio_aetna_access_code": "CODE-99",
        })
        m = Mailing.create({
            "subject": "Test Native QWeb",
            "is_template": True,
            "mailing_model_id": self.env.ref("mass_mailing.model_mailing_list").id,
            "body_arch": '<p><t t-if="object.x_studio_aetna_language == \'Spanish\'">Hola <t t-out="object.x_studio_first_name"/></t></p>',
            "body_html": '<p><t t-if="object.x_studio_aetna_language == \'Spanish\'">Hola <t t-out="object.x_studio_first_name"/></t> (<t t-out="object.x_studio_aetna_access_code"/>)</p>',
        })
        rendered = m._render_field("body_html", [c.id])[c.id]
        self.assertIn("Hola Maria", rendered)
        self.assertIn("CODE-99", rendered)
        self.assertIn("x_studio_aetna_language", m.body_arch)

    def test_email_image_url_rewrite_and_width_rules(self):
        from ..models.mailing import fix_odoo_email_html_for_gmail, rewrite_email_image_urls

        raw = (
            '<div class="o_layout"><div class="o_mail_wrapper"><div class="row"><div class="o_mail_wrapper_td">'
            '<section><img src="/vhealth_email_marketing/static/src/img/email/vhealth-email-head_launch-01_en-v3.jpg"/>'
            '<img src="/web/image/999/instructions-1_en.png?unique=abc"/></section>'
            '</div></div></div></div>'
        )
        rewritten = rewrite_email_image_urls(raw)
        self.assertNotIn("/vhealth_email_marketing/", rewritten)
        self.assertIn("/pipeline_email_marketing/static/src/img/email/vhealth-email-head_launch-01_en-v3.jpg", rewritten)
        self.assertIn("/pipeline_email_marketing/static/src/img/email/instructions-1_en.png", rewritten)

        hardened = fix_odoo_email_html_for_gmail(raw)
        self.assertIn('width="600"', hardened)
        self.assertIn('width="274"', hardened)

    def test_action_group_default_sender_override(self):
        ActionGroup = self.env["drip.action.group"]
        List = self.env["mailing.list"]
        Contact = self.env["mailing.contact"]
        Mailing = self.env["mailing.mailing"]
        Wizard = self.env["drip.schedule.action.group.wizard"]

        tmpl = Mailing.create({
            "subject": "Sender Override Test",
            "is_template": True,
            "email_from": "admin@example.com",
            "body_html": "<p>Test</p>",
            "body_arch": "<p>Test</p>",
        })
        lst = List.create({"name": "Sender Test List"})
        Contact.create({"name": "Test", "email": "rec@example.com", "list_ids": [(4, lst.id)]})
        ag = ActionGroup.create({
            "name": "Verified Sender Group",
            "default_email_from": "Member Support <support@verified-domain.test>",
            "default_reply_to": "reply@verified-domain.test",
            "step_ids": [
                (0, 0, {"sequence": 10, "action_type": "send_email", "mailing_template_id": tmpl.id, "delay_days": 0}),
            ],
        })
        wiz = Wizard.create({"mailing_list_id": lst.id, "action_group_id": ag.id, "schedule_type": "now"})
        act = wiz.action_schedule()
        sched = self.env["drip.action.group.schedule"].browse(act["res_id"])
        sent_mailing = sched.execution_line_ids[:1].mailing_id
        self.assertEqual(sent_mailing.email_from, "Member Support <support@verified-domain.test>")
        self.assertEqual(sent_mailing.reply_to, "reply@verified-domain.test")

    def test_qweb_sections_preserved_during_campaign_send_and_image_rewrite(self):
        ActionGroup = self.env["drip.action.group"]
        List = self.env["mailing.list"]
        Contact = self.env["mailing.contact"]
        Mailing = self.env["mailing.mailing"]
        Wizard = self.env["drip.schedule.action.group.wizard"]

        html_with_qweb = (
            '<div>'
            '<t t-if="(object.x_studio_aetna_language or \'\').strip().lower() == \'spanish\'">'
            '<h2>Hola</h2><img src="/vhealth_email_marketing/static/src/img/email/instructions-1_es-v3.png"/>'
            '</t>'
            '<t t-else="">'
            '<h2>Exclusive to Aetna International members</h2>'
            '<img src="/vhealth_email_marketing/static/src/img/email/instructions-1_en.png"/>'
            '</t>'
            '</div>'
        )
        tmpl = Mailing.create({
            "subject": "QWeb Preservation Test",
            "is_template": True,
            "mailing_model_id": self.env.ref("mass_mailing.model_mailing_list").id,
            "body_arch": html_with_qweb,
            "body_html": html_with_qweb,
        })
        lst = List.create({"name": "QWeb Keep List"})
        c = Contact.create({
            "name": "English Member",
            "email": "en@example.com",
            "x_studio_aetna_language": "English",
            "list_ids": [(4, lst.id)],
        })
        ag = ActionGroup.create({
            "name": "QWeb Keep Group",
            "step_ids": [
                (0, 0, {"sequence": 10, "action_type": "send_email", "mailing_template_id": tmpl.id, "delay_days": 0}),
            ],
        })
        wiz = Wizard.create({"mailing_list_id": lst.id, "action_group_id": ag.id, "schedule_type": "now"})
        act = wiz.action_schedule()
        sched = self.env["drip.action.group.schedule"].browse(act["res_id"])
        sent_mailing = sched.execution_line_ids[:1].mailing_id

        self.assertIn("t-if=", sent_mailing.body_html or "")
        self.assertIn("t-else=", sent_mailing.body_html or "")
        rendered = sent_mailing._render_field("body_html", [c.id])[c.id]
        self.assertIn("Exclusive to Aetna International members", rendered)
        self.assertIn("/pipeline_email_marketing/static/src/img/email/instructions-1_en.png", rendered)
        self.assertNotIn("/vhealth_email_marketing/", rendered)

    def test_design_element_layout_and_t_elif_language_fallback(self):
        from ..models.mailing import fix_odoo_email_html_for_gmail

        Contact = self.env["mailing.contact"]
        Mailing = self.env["mailing.mailing"]
        c_blank = Contact.create({"name": "Blank Lang", "email": "blanklang@example.com", "x_studio_aetna_language": False})
        self.assertEqual(c_blank.x_studio_aetna_language, "English")

        arch = (
            '<div class="o_layout" style="background-color: #F7F7F7;">'
            '<style id="design-element">.btn-primary { color: rgb(255,255,255); }</style>'
            '<div class="container o_mail_wrapper"><div class="row"><div class="col o_mail_wrapper_td">'
            '<section style="padding-top: 16px;">'
            '<t t-if="object.x_studio_aetna_language == \'Spanish\'"><h2>Hola</h2></t>'
            '<t t-elif="object.x_studio_aetna_language == \'English\'"><h2>Exclusive to Aetna</h2>'
            '<a class="btn btn-primary" style="background-color: rgb(124, 63, 150);">Register</a></t>'
            '</section>'
            '</div></div></div></div>'
        )
        m = Mailing.create({
            "subject": "Design Element Test",
            "is_template": True,
            "mailing_model_id": self.env.ref("mass_mailing.model_mailing_list").id,
            "body_arch": arch,
            "body_html": arch,
        })
        rendered = m._render_field("body_html", [c_blank.id])[c_blank.id]
        self.assertIn("Exclusive to Aetna", rendered)
        self.assertIn("vh-container", rendered)
        self.assertIn("color: #FFFFFF;", rendered)
        self.assertNotIn("design-element", rendered)
        self.assertNotIn("<section", rendered.lower())

        converted = fix_odoo_email_html_for_gmail(arch)
        self.assertIn("vh-container", converted)
        self.assertIn("color: #FFFFFF;", converted)

    def test_colgroup_width_propagation_does_not_leak_to_outer_table(self):
        from ..models.mailing import fix_odoo_email_html_for_gmail

        arch = (
            '<div class="o_layout"><div class="container o_mail_wrapper"><div class="row"><div class="col o_mail_wrapper_td">'
            '<section style="background-color: #7C3F96;"><p>Banner</p></section>'
            '<section><table><colgroup><col style="width: 50%;"/><col style="width: 50%;"/></colgroup>'
            '<tbody><tr><td>Left</td><td>Right</td></tr></tbody></table></section>'
            '</div></div></div></div>'
        )
        converted = fix_odoo_email_html_for_gmail(arch)
        self.assertNotIn('<td align="center" style="padding: 16px 8px; vertical-align: top; width: 50%;"', converted)
        self.assertNotIn('<td style="background-color: #7C3F96; padding-left: 20px; padding-right: 20px; font-family: Arial, Helvetica, sans-serif; vertical-align: top; width: 50%;"', converted)
        self.assertIn('<td width="50%" style="width: 50%;">Left</td>', converted)
        self.assertIn('<td width="50%" style="width: 50%;">Right</td>', converted)

        with_tracking = arch + '<img src="https://example.com/mail/track/1" width="1" height="1"/>'
        converted_tracked = fix_odoo_email_html_for_gmail(with_tracking)
        self.assertIn("vh-container", converted_tracked)
        self.assertNotIn("<section", converted_tracked.lower())
        self.assertIn("https://example.com/mail/track/1", converted_tracked)

    def test_toinline_bloat_rebuilt_from_body_arch_before_render(self):
        Contact = self.env["mailing.contact"]
        Mailing = self.env["mailing.mailing"]
        c = Contact.create({
            "name": "Maria",
            "email": "maria.bloat@example.com",
            "x_studio_aetna_language": "Spanish",
        })
        clean_arch = (
            '<div class="o_layout">'
            '<style id="design-element">.o_layout { color: var(--text-color); }</style>'
            '<div class="container o_mail_wrapper"><div class="row"><div class="col o_mail_wrapper_td">'
            '<section style="background-color: #7C3F96;"><t t-if="object.x_studio_aetna_language == \'Spanish\'"><h2>Hola</h2></t></section>'
            '</div></div></div></div>'
        )
        bloated_html = (
            '<table class="o_layout"><tbody><tr><td>'
            '<style id="design-element">.o_layout { color: var(--text-color); }</style>'
            '<div class="o_stacking_wrapper"><table style="max-width:1320px;"><tr><td>'
            '<t t-if="object.x_studio_aetna_language == \'Spanish\'"><h2>Hola</h2></t>'
            '</td></tr></table></div></td></tr></tbody></table>'
        )
        m = Mailing.create({
            "subject": "ToInline Rebuild Test",
            "is_template": True,
            "mailing_model_id": self.env.ref("mass_mailing.model_mailing_list").id,
            "body_arch": clean_arch,
            "body_html": bloated_html,
        })
        rendered = m._render_field("body_html", [c.id])[c.id]
        self.assertIn("Hola", rendered)
        self.assertIn("vh-container", rendered)
        self.assertNotIn("design-element", rendered)
        self.assertNotIn("o_stacking_wrapper", rendered)
        self.assertNotIn("1320px", rendered)
        self.assertIn("design-element", m.body_arch)

    def test_mobile_responsive_layout_bootstrap_rows_tables_and_images(self):
        from ..models.mailing import fix_odoo_email_html_for_gmail

        arch = (
            '<div class="o_layout"><div class="container o_mail_wrapper"><div class="row"><div class="col o_mail_wrapper_td">'
            '<section class="pt32 pb32"><div class="container"><div class="row align-items-center">'
            '<div class="col-md-6 col-12"><img src="/custom/hero.png" width="900" height="400" style="width: 500px; height: 250px;"/></div>'
            '<div class="col-md-6 col-12"><p>Column Two</p><a class="btn btn-primary" href="#">Click</a></div>'
            '</div></div></section>'
            '<section><table><colgroup><col style="width: 33.33%;"/><col style="width: 33.33%;"/><col style="width: 33.33%;"/></colgroup>'
            '<tbody><tr><td>A</td><td>B</td><td>C</td></tr></tbody></table></section>'
            '</div></div></div></div>'
        )
        converted = fix_odoo_email_html_for_gmail(arch)
        self.assertIn("vh-outer-td", converted)
        self.assertIn("vh-container", converted)
        self.assertIn("vh-mobile-table", converted)
        self.assertIn("vh-stack-col", converted)
        self.assertIn('width="50%"', converted)
        self.assertIn('width="33.33%"', converted)
        self.assertIn('width="600"', converted)
        self.assertIn("max-width: 500px", converted)
        self.assertIn("height: auto;", converted)
        self.assertNotIn("height: 250px", converted)
        self.assertNotIn('height="400"', converted)

        # Full document wrapping (like mass_mailing_mail_layout) puts viewport + responsive CSS inside <head>
        doc = (
            '<!DOCTYPE html><html><head>'
            '<meta name="viewport" content="width=device-width; initial-scale=1.0; maximum-scale=1.0; user-scalable=no;"/>'
            '<style>img:only-child:not(.img-fluid){min-width:100%!important;}</style>'
            '</head><body>' + converted + '<img src="https://example.com/mail/track/1/blank.gif" width="1" height="1"/></body></html>'
        )
        final_doc = fix_odoo_email_html_for_gmail(doc)
        head_part, body_part = final_doc.split("</head>", 1)
        self.assertIn('content="width=device-width, initial-scale=1.0"', head_part)
        self.assertIn('id="vh-mobile-email-css"', head_part)
        self.assertNotIn('id="vh-mobile-email-css"', body_part)
        self.assertIn("https://example.com/mail/track/1/blank.gif", body_part)

        # Basic theme without o_mail_wrapper
        basic_arch = '<div class="o_layout o_basic_theme"><div class="oe_structure"><p>Simple</p></div></div>'
        basic_converted = fix_odoo_email_html_for_gmail(basic_arch)
        self.assertIn("vh-container", basic_converted)
        self.assertIn("Simple", basic_converted)

    def test_mail_compose_mass_mail_hardens_outgoing_body_html(self):
        Contact = self.env["mailing.contact"]
        MailingList = self.env["mailing.list"]
        Mailing = self.env["mailing.mailing"]

        mlist = MailingList.create({"name": "Mobile Send List"})
        c = Contact.create({
            "name": "Mobile Tester",
            "email": "mobile.tester@example.com",
            "x_studio_aetna_language": "Spanish",
            "list_ids": [(4, mlist.id)],
        })
        arch = (
            '<div class="o_layout"><div class="container o_mail_wrapper"><div class="row"><div class="col o_mail_wrapper_td">'
            '<section><div class="container"><div class="row">'
            '<div class="col-md-6 col-12"><t t-if="object.x_studio_aetna_language == \'Spanish\'">Hola</t><t t-else="">Hello</t></div>'
            '<div class="col-md-6 col-12"><p>Col 2</p></div>'
            '</div></div></section>'
            '</div></div></div></div>'
        )
        m = Mailing.create({
            "subject": "Mobile Compose Test",
            "is_template": True,
            "mailing_model_id": self.env.ref("mass_mailing.model_mailing_contact").id,
            "body_arch": arch,
            "body_html": "<p>placeholder</p>",
        })
        m.action_fix_gmail_layout()
        self.assertIn("t-if=", m.body_html or "")
        self.assertIn("vh-mobile-table", m.body_html or "")

        composer = self.env["mail.compose.message"].create({
            "composition_mode": "mass_mail",
            "mass_mailing_id": m.id,
            "model": "mailing.contact",
            "subject": m.subject,
            "body": m.body_html,
        })
        mail_vals = composer._prepare_mail_values([c.id])[c.id]
        out_html = mail_vals["body_html"]
        self.assertIn("Hola", out_html)
        self.assertIn("vh-container", out_html)
        self.assertIn("vh-mobile-table", out_html)
        self.assertIn('id="vh-mobile-email-css"', out_html.split("</head>", 1)[0])
        self.assertIn('content="width=device-width, initial-scale=1.0"', out_html.split("</head>", 1)[0])

    def test_reporting_dashboard_real_data_and_sql_views(self):
        """Reporting service and SQL report views aggregate live mailings, traces, and drip funnel steps."""
        Mailing = self.env["mailing.mailing"]
        MailingList = self.env["mailing.list"]
        Contact = self.env["mailing.contact"]
        Trace = self.env["mailing.trace"]
        Report = self.env["drip.reporting.dashboard"]

        mlist = MailingList.create({"name": "Reporting Test List"})
        c1 = Contact.create({
            "name": "Alice Report",
            "email": "alice.report@example.com",
            "x_studio_cohort_group": "Cohort A",
            "x_studio_aetna_language": "English",
            "x_studio_app_registered": "Yes",
            "list_ids": [(4, mlist.id)],
        })
        c2 = Contact.create({
            "name": "Bob Report",
            "email": "bob.report@example.com",
            "x_studio_cohort_group": "Cohort B",
            "x_studio_aetna_language": "Spanish",
            "x_studio_app_registered": "No",
            "list_ids": [(4, mlist.id)],
        })

        mailing = Mailing.create({
            "subject": "Welcome Email #1",
            "is_template": False,
            "state": "done",
            "mailing_model_id": self.env.ref("mass_mailing.model_mailing_list").id,
            "contact_list_ids": [(4, mlist.id)],
        })
        now = fields.Datetime.now()
        Trace.create({
            "mass_mailing_id": mailing.id,
            "model": "mailing.contact",
            "res_id": c1.id,
            "email": c1.email,
            "trace_status": "open",
            "sent_datetime": now,
            "open_datetime": now,
            "links_click_datetime": now,
        })
        Trace.create({
            "mass_mailing_id": mailing.id,
            "model": "mailing.contact",
            "res_id": c2.id,
            "email": c2.email,
            "trace_status": "bounce",
            "sent_datetime": now,
            "failure_type": "mail_bounce",
            "failure_reason": "550 User unknown",
        })

        options = Report.get_filter_options()
        self.assertIn("mailing_lists", options)
        self.assertIn("cohorts", options)

        data = Report.get_dashboard_data({"date_preset": "all_time", "mailing_list_id": False})
        self.assertGreaterEqual(data["kpis"]["total"], 2)
        self.assertGreaterEqual(data["kpis"]["opened"], 1)
        self.assertGreaterEqual(data["kpis"]["clicked"], 1)
        self.assertGreaterEqual(data["kpis"]["bounced"], 1)
        self.assertTrue(data["charts"]["by_cohort"])
        self.assertTrue(data["charts"]["by_language"])

        campaigns_page = Report.get_campaigns_page({"date_preset": "all_time"}, offset=0, limit=25, search="Welcome Email")
        self.assertTrue(any(r["id"] == mailing.id for r in campaigns_page["rows"]))

        recipients_page = Report.get_recipients_page({"date_preset": "all_time"}, offset=0, limit=25, search="alice.report")
        self.assertEqual(recipients_page["total"], 1)
        self.assertEqual(recipients_page["rows"][0]["app_registered"], "Yes")

        csv_res = Report.export_report_csv({"date_preset": "all_time"}, section="campaigns", search="Welcome Email")
        self.assertEqual(csv_res["filename"], "email_marketing_campaigns_report.csv")
        self.assertTrue(csv_res["content_b64"])

        trace_rows = self.env["drip.mailing.trace.report"].search([("mailing_id", "=", mailing.id)])
        self.assertEqual(len(trace_rows), 2)
        self.assertEqual(sum(trace_rows.mapped("opened_count")), 1)
        self.assertEqual(sum(trace_rows.mapped("clicked_count")), 1)
        self.assertEqual(sum(trace_rows.mapped("bounced_count")), 1)

        funnel_model = self.env["drip.step.funnel.report"]
        self.assertGreaterEqual(funnel_model.search_count([]), 0)

    def test_vhealth_monthly_reporting_bot_filter_attribution_and_xlsx(self):
        """Verify robot-click burst exclusion, duplicate-click dedup, reconciliation, bounces, and Excel export."""
        import io
        import zipfile
        from datetime import timedelta

        Mailing = self.env["mailing.mailing"]
        MailingList = self.env["mailing.list"]
        Contact = self.env["mailing.contact"]
        Trace = self.env["mailing.trace"]
        Tracker = self.env["link.tracker"]
        Click = self.env["link.tracker.click"]
        RobotRule = self.env["drip.robot.click.rule"]
        Report = self.env["drip.reporting.dashboard"]
        Wizard = self.env["drip.monthly.report.wizard"]

        RobotRule.create({
            "name": "Exclude Sanctions Footer",
            "rule_purpose": "non_cta_url",
            "match_type": "url_contains",
            "pattern": "treasury.gov",
        })

        mlist = MailingList.create({"name": "Sept HK & Global List"})
        c_reg = Contact.create({
            "name": "Alice HK",
            "email": "alice.hk@example.com",
            "x_studio_sub_client": "BARRICK GOLD CORPORATION",
            "x_drip_country": "Hong Kong",
            "x_studio_app_registered": "Yes",
            "x_studio_app_unique_registered": "Yes",
            "x_studio_registration_date": fields.Date.today(),
            "list_ids": [(4, mlist.id)],
        })
        c_nonreg = Contact.create({
            "name": "Bob NonReg",
            "email": "bob.nonreg@example.com",
            "x_studio_sub_client": "ARAMCO",
            "x_drip_country": "Hong Kong",
            "x_studio_app_registered": "No",
            "x_studio_app_unique_registered": "No",
            "list_ids": [(4, mlist.id)],
        })
        c_uncl = Contact.create({
            "name": "Carol Uncl",
            "email": "carol.uncl@example.com",
            "x_drip_country": "Singapore",
            "x_studio_app_registered": "Not Selected",
            "list_ids": [(4, mlist.id)],
        })

        now = fields.Datetime.now()
        m_launch = Mailing.create({
            "subject": "Launch #1 - Welcome",
            "drip_report_category": "launch",
            "is_template": False,
            "state": "done",
            "sent_date": now - timedelta(days=2),
            "mailing_model_id": self.env.ref("mass_mailing.model_mailing_list").id,
            "contact_list_ids": [(4, mlist.id)],
        })
        m_family = Mailing.create({
            "subject": "You've been invited to join vHealth!",
            "drip_report_category": "family_invite",
            "is_template": False,
            "state": "done",
            "sent_date": now - timedelta(days=1),
            "mailing_model_id": self.env.ref("mass_mailing.model_mailing_list").id,
            "contact_list_ids": [(4, mlist.id)],
        })
        m_hk = Mailing.create({
            "subject": "Hong Kong Wellness Update",
            "drip_report_category": "targeted",
            "drip_audience_tag": "Hong Kong",
            "is_template": False,
            "state": "done",
            "sent_date": now - timedelta(days=1),
            "mailing_model_id": self.env.ref("mass_mailing.model_mailing_list").id,
            "contact_list_ids": [(4, mlist.id)],
        })

        t_reg = Trace.create({
            "mass_mailing_id": m_launch.id,
            "model": "mailing.contact",
            "res_id": c_reg.id,
            "email": c_reg.email,
            "trace_status": "open",
            "sent_datetime": now - timedelta(days=2),
            "open_datetime": now - timedelta(days=1, hours=2),
            "links_click_datetime": now - timedelta(days=1),
        })
        t_nonreg = Trace.create({
            "mass_mailing_id": m_launch.id,
            "model": "mailing.contact",
            "res_id": c_nonreg.id,
            "email": c_nonreg.email,
            "trace_status": "open",
            "sent_datetime": now - timedelta(days=2),
            "open_datetime": now - timedelta(days=1),
            "links_click_datetime": now - timedelta(days=1),
        })
        t_uncl_bot = Trace.create({
            "mass_mailing_id": m_launch.id,
            "model": "mailing.contact",
            "res_id": c_uncl.id,
            "email": c_uncl.email,
            "trace_status": "open",
            "sent_datetime": now - timedelta(days=2),
            "open_datetime": now - timedelta(hours=5),
            "links_click_datetime": now - timedelta(hours=5),
        })
        Trace.create({
            "mass_mailing_id": m_hk.id,
            "model": "mailing.contact",
            "res_id": c_reg.id,
            "email": c_reg.email,
            "trace_status": "open",
            "sent_datetime": now - timedelta(days=1),
            "open_datetime": now - timedelta(hours=3),
            "links_click_datetime": now - timedelta(hours=3),
        })
        Trace.create({
            "mass_mailing_id": m_hk.id,
            "model": "mailing.contact",
            "res_id": c_nonreg.id,
            "email": c_nonreg.email,
            "trace_status": "bounce",
            "sent_datetime": now - timedelta(days=1),
            "failure_type": "mail_bounce",
            "failure_reason": "550 5.1.1 User unknown",
        })
        Trace.create({
            "mass_mailing_id": m_family.id,
            "model": "mailing.contact",
            "res_id": c_uncl.id,
            "email": c_uncl.email,
            "trace_status": "bounce",
            "sent_datetime": now - timedelta(days=1),
            "failure_type": "mail_bounce",
            "failure_reason": "421 Mailbox temporarily full",
        })

        lt_cta = Tracker.create({"url": "https://vhealth.app.link/gotostore", "mass_mailing_id": m_launch.id})
        lt_sanctions = Tracker.create({"url": "https://www.treasury.gov/resource-center/sanctions", "mass_mailing_id": m_launch.id})

        # c_reg clicks CTA twice (1 hour apart -> human duplicate clicks, 1 unique clicker)
        c1 = Click.create({"link_id": lt_cta.id, "mailing_trace_id": t_reg.id, "mass_mailing_id": m_launch.id})
        c2 = Click.create({"link_id": lt_cta.id, "mailing_trace_id": t_reg.id, "mass_mailing_id": m_launch.id})
        # c_nonreg clicks CTA once + sanctions footer once
        c3 = Click.create({"link_id": lt_cta.id, "mailing_trace_id": t_nonreg.id, "mass_mailing_id": m_launch.id})
        c4 = Click.create({"link_id": lt_sanctions.id, "mailing_trace_id": t_nonreg.id, "mass_mailing_id": m_launch.id})
        # c_uncl triggers 2 clicks 1 second apart -> robot burst + bot-only open
        c5 = Click.create({"link_id": lt_cta.id, "mailing_trace_id": t_uncl_bot.id, "mass_mailing_id": m_launch.id})
        c6 = Click.create({"link_id": lt_sanctions.id, "mailing_trace_id": t_uncl_bot.id, "mass_mailing_id": m_launch.id})

        self.env.cr.execute("UPDATE link_tracker_click SET create_date = %s WHERE id = %s", (fields.Datetime.to_string(now - timedelta(days=1, hours=2)), c1.id))
        self.env.cr.execute("UPDATE link_tracker_click SET create_date = %s WHERE id = %s", (fields.Datetime.to_string(now - timedelta(days=1, hours=1)), c2.id))
        self.env.cr.execute("UPDATE link_tracker_click SET create_date = %s WHERE id = %s", (fields.Datetime.to_string(now - timedelta(days=1)), c3.id))
        self.env.cr.execute("UPDATE link_tracker_click SET create_date = %s WHERE id = %s", (fields.Datetime.to_string(now - timedelta(days=1) + timedelta(seconds=30)), c4.id))
        self.env.cr.execute("UPDATE link_tracker_click SET create_date = %s WHERE id = %s", (fields.Datetime.to_string(now - timedelta(hours=5)), c5.id))
        self.env.cr.execute("UPDATE link_tracker_click SET create_date = %s WHERE id = %s", (fields.Datetime.to_string(now - timedelta(hours=5) + timedelta(seconds=1)), c6.id))

        launch_data = Report.get_monthly_report_data("launch_emails", {"date_preset": "all_time", "exclude_robot_clicks": True, "exclude_non_cta": True})
        kpis = launch_data["kpis"]
        self.assertEqual(kpis["total_clicks"], 3)
        self.assertEqual(kpis["unique_click_traces"], 2)
        self.assertEqual(kpis["robot_clicks"], 2)
        self.assertEqual(kpis["non_cta_clicks"], 1)
        self.assertEqual(kpis["bot_only_opens"], 1)
        self.assertEqual(kpis["clicked_registered"], 1)
        self.assertEqual(kpis["clicked_non_registered"], 1)
        self.assertEqual(kpis["clicked_unclassified"], 0)
        self.assertEqual(kpis["clicked_registered"] + kpis["clicked_non_registered"] + kpis["clicked_unclassified"], kpis["unique_click_traces"])
        self.assertEqual(kpis["soft_bounced"], 1)

        # Report 2 filtered by Hong Kong targeted audience
        hk_data = Report.get_monthly_report_data("campaigns", {"date_preset": "all_time", "country": "Hong Kong"})
        self.assertEqual(hk_data["kpis"]["hard_bounced"], 1)
        self.assertEqual(hk_data["kpis"]["soft_bounced"], 0)
        self.assertTrue(any(r["sub_client"] == "BARRICK GOLD CORPORATION" for r in hk_data["sub_client_rows"]))

        # Verify Excel (.xlsx) exports for both Report 1 and Report 2
        for rtype in ("launch_emails", "campaigns"):
            xlsx_res = Report.export_monthly_xlsx(rtype, {"date_preset": "all_time"})
            self.assertTrue(xlsx_res["filename"].endswith(".xlsx"))
            raw = base64.b64decode(xlsx_res["content_b64"])
            with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
                wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
                self.assertIn("Result", wb_xml)
                self.assertIn("ClicksOUTPUT", wb_xml)
                self.assertIn("RobotClicksExcluded", wb_xml)

        wiz = Wizard.create({"report_type": "campaigns", "period_mode": "all_time", "country": "Hong Kong"})
        act = wiz.action_generate_xlsx()
        self.assertEqual(act["type"], "ir.actions.act_url")
        self.assertIn("/web/content/", act["url"])

    def test_static_group_baseline_history_and_campaigns_chart(self):
        Report = self.env["drip.reporting.dashboard"]
        Wizard = self.env["drip.monthly.report.wizard"]

        # Reject invalid counts where marketable > total_eligible
        with self.assertRaises(UserError):
            Report.save_static_group_baseline(100, 150, report_month="2026-09", note="invalid")

        # Save initial snapshot and then update twice: every save preserves a history row
        res1 = Report.save_static_group_baseline(34150, 6160, report_month="2026-09", note="Aetna initial roster")
        res2 = Report.save_static_group_baseline(35000, 7000, report_month="2026-09", note="Aetna revised roster")
        self.assertEqual(res2["active"]["total_eligible"], 35000)
        self.assertEqual(res2["active"]["marketable_members"], 7000)
        self.assertEqual(res2["active"]["no_email_or_duplicate"], 28000)
        self.assertAlmostEqual(res2["active"]["no_email_or_duplicate_pct"], 80.0, places=2)
        self.assertEqual(len(res2["history"]), 2)
        self.assertEqual([h["id"] for h in res2["history"]], [res2["created_id"], res1["created_id"]])

        # Reuse earlier snapshot -> appends a 3rd history record without deleting prior ones
        res3 = Report.restore_static_group_baseline(res1["created_id"], target_month="2026-09")
        self.assertEqual(res3["active"]["total_eligible"], 34150)
        self.assertEqual(res3["active"]["marketable_members"], 6160)
        self.assertEqual(res3["active"]["no_email_or_duplicate"], 27990)
        self.assertAlmostEqual(res3["active"]["no_email_or_duplicate_pct"], 81.96, places=2)
        self.assertEqual(len(res3["history"]), 3)

        # Dashboard and Report 2 Excel export expose baseline, history, and embedded pie chart
        dash = Report.get_dashboard_data({"date_preset": "month", "report_month": "2026-09", "report_scope": "campaigns_report"})
        elig = dash["eligibility_reconciliation"]
        self.assertEqual(elig["static_baseline"]["total_eligible"], 34150)
        self.assertEqual(len(elig["baseline_history"]), 3)

        xlsx_res = Report.export_monthly_xlsx("campaigns", {"date_preset": "month", "report_month": "2026-09"})
        raw = base64.b64decode(xlsx_res["content_b64"])
        with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
            names = zf.namelist()
            wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
            self.assertIn("GroupDataHistory", wb_xml)
            self.assertTrue(any(n.startswith("xl/charts/chart") for n in names))

        # Wizard with save_baseline_to_history=True logs a 4th snapshot
        wiz = Wizard.create({
            "report_type": "campaigns",
            "period_mode": "month",
            "report_month": "2026-09",
            "static_total_eligible": 36000,
            "static_marketable_members": 9000,
            "static_note": "Wizard update",
            "save_baseline_to_history": True,
        })
        wiz.action_generate_xlsx()
        hist_after = self.env["drip.reporting.group.baseline"].sudo().get_history_rows(limit=10)
        self.assertEqual(len(hist_after), 4)
        self.assertEqual(hist_after[0]["total_eligible"], 36000)

    def test_dynamic_subject_mapping_and_step_subject_override(self):
        Contact = self.env["mailing.contact"]
        MList = self.env["mailing.list"]
        Mailing = self.env["mailing.mailing"]
        Trace = self.env["mailing.trace"]
        Mapping = self.env["drip.reporting.subject.mapping"]
        Report = self.env["drip.reporting.dashboard"]
        Group = self.env["drip.action.group"]

        ml = MList.create({"name": "Launch Mapping List"})
        c = Contact.create({"name": "Launch Member", "email": "launch.map@example.com", "x_studio_vhealth_contact": True})

        # Historical sent mailing where template subject used internal name 'vHealth - Launch #2 (2025)'
        m_hist = Mailing.create({
            "subject": "vHealth - Launch #2 (2025)",
            "is_template": False,
            "state": "done",
            "sent_date": fields.Datetime.now(),
            "drip_report_category": "launch",
            "contact_list_ids": [(6, 0, [ml.id])],
        })
        Trace.create({
            "mass_mailing_id": m_hist.id,
            "model": "mailing.contact",
            "res_id": c.id,
            "email": c.email,
            "trace_status": "open",
            "sent_datetime": fields.Datetime.now(),
            "open_datetime": fields.Datetime.now(),
        })

        # Dynamic mapping maps internal pattern to customer-facing Email Subject
        Mapping.create({
            "match_type": "exact",
            "source_pattern": "vHealth - Launch #2 (2025)",
            "internal_email_name": "vHealth - Launch #2 (2025)",
            "display_subject": "Free vHealth cover for you and the family",
        })

        page = Report.get_campaigns_page({"date_preset": "all_time", "report_scope": "launch_report"}, search="vHealth - Launch #2")
        matched = [r for r in page["rows"] if r["id"] == m_hist.id]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]["internal_name"], "vHealth - Launch #2 (2025)")
        self.assertEqual(matched[0]["subject"], "Free vHealth cover for you and the family")

        # Direct mailing override takes precedence over rule mapping
        m_hist.write({"drip_display_subject": "Custom Direct Launch #2 Subject"})
        launch_data = Report.get_monthly_report_data("launch_emails", {"date_preset": "all_time"})
        row_override = next(r for r in launch_data["mailing_rows"] if r["id"] == m_hist.id)
        self.assertEqual(row_override["subject"], "Custom Direct Launch #2 Subject")

        # Step-level internal_email_name & email_subject_override exist on drip.action.group.step
        ag = Group.create({
            "name": "Dynamic Launch Group",
            "report_category": "launch",
            "step_ids": [(0, 0, {
                "sequence": 10,
                "action_type": "send_email",
                "template_subject_pattern": "vHealth - Launch #1 (2025)",
                "internal_email_name": "vHealth - Launch #1 (2025)",
                "email_subject_override": "We invite you to register with vHealth today",
            })],
        })
        self.assertEqual(ag.step_ids[0].internal_email_name, "vHealth - Launch #1 (2025)")
        self.assertEqual(ag.step_ids[0].email_subject_override, "We invite you to register with vHealth today")

        # Outgoing subject resolution applies Email Subject Mappings before sending
        m_template = Mailing.create({
            "subject": "vHealth - Launch #2 (2025)",
            "is_template": True,
        })
        eff_int, eff_subj = m_template._resolve_mapped_subject_and_internal()
        self.assertEqual(eff_int, "vHealth - Launch #2 (2025)")
        self.assertEqual(eff_subj, "Free vHealth cover for you and the family")

        # Schedule dispatch creates the sent mailing with mapped outgoing subject & preserved internal name
        sched = self.env["drip.action.group.schedule"].create({
            "name": "Launch Mapping Dispatch Test",
            "action_group_id": ag.id,
            "mailing_list_id": ml.id,
        })
        mailing_created = sched._create_and_send_mailing(1, m_template)
        if mailing_created:
            self.assertEqual(mailing_created.subject, "Free vHealth cover for you and the family")
            self.assertEqual(mailing_created.drip_internal_name, "vHealth - Launch #2 (2025)")

    def test_aws_ses_sns_webhook_signature_delivery_bounce_complaint(self):
        import json
        from datetime import datetime, timedelta, timezone
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
        from cryptography.x509.oid import NameOID
        from ..controllers.ses_sns import verify_sns_signature

        Contact = self.env["mailing.contact"]
        MList = self.env["mailing.list"]
        Mailing = self.env["mailing.mailing"]
        Trace = self.env["mailing.trace"]
        SesLog = self.env["drip.ses.event.log"]
        Report = self.env["drip.reporting.dashboard"]

        ml = MList.create({"name": "SES Webhook List"})
        c_deliv = Contact.create({"name": "SES Deliv", "email": "ses.deliv@example.com", "subscription_ids": [(0, 0, {"list_id": ml.id})]})
        c_hard = Contact.create({"name": "SES Hard", "email": "ses.hard@example.com", "subscription_ids": [(0, 0, {"list_id": ml.id})]})
        c_soft = Contact.create({"name": "SES Soft", "email": "ses.soft@example.com", "subscription_ids": [(0, 0, {"list_id": ml.id})]})
        c_comp = Contact.create({"name": "SES Comp", "email": "ses.comp@example.com", "subscription_ids": [(0, 0, {"list_id": ml.id})]})

        m = Mailing.create({"subject": "SES Tracking Campaign", "is_template": False, "state": "done", "sent_date": fields.Datetime.now(), "contact_list_ids": [(6, 0, [ml.id])]})
        t_deliv = Trace.create({"mass_mailing_id": m.id, "model": "mailing.contact", "res_id": c_deliv.id, "email": c_deliv.email, "trace_status": "pending"})
        t_hard = Trace.create({"mass_mailing_id": m.id, "model": "mailing.contact", "res_id": c_hard.id, "email": c_hard.email, "trace_status": "sent"})
        t_soft = Trace.create({"mass_mailing_id": m.id, "model": "mailing.contact", "res_id": c_soft.id, "email": c_soft.email, "trace_status": "sent"})
        t_comp = Trace.create({"mass_mailing_id": m.id, "model": "mailing.contact", "res_id": c_comp.id, "email": c_comp.email, "trace_status": "sent"})

        # 1. Verify real X.509 RSA signature verification (Version 2 / SHA-256)
        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now_utc = datetime.now(timezone.utc)
        subj = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "sns.eu-west-1.amazonaws.com")])
        cert = (
            x509.CertificateBuilder()
            .subject_name(subj)
            .issuer_name(subj)
            .public_key(priv.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now_utc - timedelta(days=1))
            .not_valid_after(now_utc + timedelta(days=30))
            .sign(priv, hashes.SHA256())
        )
        msg_body = json.dumps({
            "eventType": "Delivery",
            "mail": {
                "timestamp": "2026-12-08T10:00:00.000Z",
                "messageId": "ses-msg-deliv-1",
                "destination": [c_deliv.email],
                "headers": [{"name": "X-Odoo-Trace-ID", "value": str(t_deliv.id)}],
            },
            "delivery": {
                "timestamp": "2026-12-08T10:00:05.000Z",
                "recipients": [c_deliv.email],
                "smtpResponse": "250 2.0.0 OK",
            },
        })
        envelope = {
            "Type": "Notification",
            "MessageId": "sns-uuid-1",
            "TopicArn": "arn:aws:sns:eu-west-1:123456789012:ses-events",
            "Timestamp": "2026-12-08T10:00:06.000Z",
            "Message": msg_body,
            "SignatureVersion": "2",
            "SigningCertURL": "https://sns.eu-west-1.amazonaws.com/SimpleNotificationService-test.pem",
        }
        canonical = "".join(f"{k}\n{envelope[k]}\n" for k in ("Message", "MessageId", "Timestamp", "TopicArn", "Type"))
        envelope["Signature"] = base64.b64encode(
            priv.sign(canonical.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
        ).decode("ascii")
        self.assertTrue(verify_sns_signature(envelope, cert_fetcher=lambda _u: cert))

        # Process Delivery event + verify idempotent duplicate handling
        res_deliv = SesLog.process_sns_envelope(envelope)
        self.assertEqual(res_deliv["traces_updated"], 1)
        self.assertEqual(t_deliv.trace_status, "sent")
        self.assertEqual(t_deliv.ses_delivery_status, "delivered")
        res_dup = SesLog.process_sns_envelope(envelope)
        self.assertEqual(res_dup["events_logged"], 0)

        # 2. Permanent Hard Bounce -> marks hard_bounce + blacklists email
        SesLog.process_sns_envelope({
            "Type": "Notification",
            "MessageId": "sns-uuid-2",
            "TopicArn": envelope["TopicArn"],
            "Message": json.dumps({
                "eventType": "Bounce",
                "mail": {"messageId": "ses-msg-hard-1", "destination": [c_hard.email], "headers": [{"name": "X-Odoo-Trace-ID", "value": str(t_hard.id)}]},
                "bounce": {
                    "bounceType": "Permanent",
                    "bounceSubType": "NoEmail",
                    "timestamp": "2026-12-08T10:01:00.000Z",
                    "bouncedRecipients": [{"emailAddress": c_hard.email, "status": "5.1.1", "diagnosticCode": "smtp; 550 5.1.1 User unknown"}],
                },
            }),
        })
        self.assertEqual(t_hard.trace_status, "bounce")
        self.assertEqual(t_hard.ses_delivery_status, "hard_bounce")
        self.assertEqual(t_hard.ses_bounce_type, "Permanent")
        self.assertTrue(self.env["mail.blacklist"].sudo().search([("email", "=ilike", c_hard.email), ("active", "=", True)]))

        # 3. Transient Soft Bounce -> marks soft_bounce without blacklisting
        SesLog.process_sns_envelope({
            "Type": "Notification",
            "MessageId": "sns-uuid-3",
            "TopicArn": envelope["TopicArn"],
            "Message": json.dumps({
                "eventType": "Bounce",
                "mail": {"messageId": "ses-msg-soft-1", "destination": [c_soft.email], "headers": [{"name": "X-Odoo-Trace-ID", "value": str(t_soft.id)}]},
                "bounce": {
                    "bounceType": "Transient",
                    "bounceSubType": "MailboxFull",
                    "timestamp": "2026-12-08T10:02:00.000Z",
                    "bouncedRecipients": [{"emailAddress": c_soft.email, "status": "4.2.2", "diagnosticCode": "Mailbox full"}],
                },
            }),
        })
        self.assertEqual(t_soft.ses_delivery_status, "soft_bounce")
        self.assertFalse(self.env["mail.blacklist"].sudo().search([("email", "=ilike", c_soft.email), ("active", "=", True)]))

        # 4. Spam Complaint -> marks complaint + opts out subscription & blacklists
        SesLog.process_sns_envelope({
            "Type": "Notification",
            "MessageId": "sns-uuid-4",
            "TopicArn": envelope["TopicArn"],
            "Message": json.dumps({
                "eventType": "Complaint",
                "mail": {"messageId": "ses-msg-comp-1", "destination": [c_comp.email], "headers": [{"name": "X-Odoo-Trace-ID", "value": str(t_comp.id)}]},
                "complaint": {
                    "complaintFeedbackType": "abuse",
                    "timestamp": "2026-12-08T10:03:00.000Z",
                    "complainedRecipients": [{"emailAddress": c_comp.email}],
                },
            }),
        })
        self.assertEqual(t_comp.ses_delivery_status, "complaint")
        self.assertTrue(c_comp.subscription_ids.filtered(lambda s: s.list_id == ml).opt_out)

        # 5. Reporting KPIs accurately reflect SES delivery, hard/soft bounces, and complaints
        base_filters = {"date_preset": "all_time", "campaign_id": m.campaign_id.id if m.campaign_id else "", "mailing_list_id": ml.id}
        dash = Report.get_dashboard_data(base_filters)
        k = dash["kpis"]
        self.assertEqual(k["ses_confirmed_delivered"], 1)
        self.assertEqual(k["hard_bounced"], 1)
        self.assertEqual(k["soft_bounced"], 1)
        self.assertEqual(k["ses_complaints"], 1)

        reasons = {r["reason"]: r["count"] for r in dash["tables"]["failure_reasons"]}
        self.assertEqual(reasons.get("Hard Bounce"), 1)
        self.assertEqual(reasons.get("Soft Bounce"), 1)
        self.assertEqual(reasons.get("SES Spam Complaint"), 1)

        # Filter by ses_delivery_status & check recipients/CSV/SQL report view
        dash_hard = Report.get_dashboard_data({**base_filters, "ses_delivery_status": "hard_bounce"})
        self.assertEqual(dash_hard["kpis"]["total"], 1)
        self.assertEqual(dash_hard["kpis"]["hard_bounced"], 1)

        rec_page = Report.get_recipients_page({**base_filters, "ses_delivery_status": "hard_bounce"})
        self.assertEqual(rec_page["total"], 1)
        self.assertEqual(rec_page["rows"][0]["ses_delivery_status"], "hard_bounce")
        self.assertEqual(rec_page["rows"][0]["ses_bounce_type"], "Permanent")
        self.assertIn("550 5.1.1", rec_page["rows"][0]["failure_reason"])

        csv_camp = base64.b64decode(Report.export_report_csv(base_filters, section="campaigns")["content_b64"]).decode("utf-8-sig")
        self.assertIn("SES Confirmed", csv_camp)
        self.assertIn("SES Complaints", csv_camp)
        csv_rec = base64.b64decode(Report.export_report_csv(base_filters, section="recipients")["content_b64"]).decode("utf-8-sig")
        self.assertIn("SES Delivery Status", csv_rec)
        self.assertIn("hard_bounce", csv_rec)

        TraceReport = self.env["drip.mailing.trace.report"]
        rep_rows = TraceReport.search([("mailing_id", "=", m.id)])
        self.assertEqual(sum(rep_rows.mapped("ses_confirmed_count")), 1)
        self.assertEqual(sum(rep_rows.mapped("ses_complaint_count")), 1)
        self.assertIn("hard_bounce", rep_rows.mapped("ses_delivery_status"))

    def test_global_contact_import_sharpspring_csv_and_suppression(self):
        Contact = self.env["mailing.contact"]
        Product = self.env["drip.product.mapping"]
        Blacklist = self.env["mail.blacklist"]
        GlobalImp = self.env["drip.global.contact.import"]

        # Setup starter style code: '007' / 'prod-007' must match SharpSpring's 'aetna-prod-007'
        prod = Product.create({"name": "007", "product_value": "prod-007", "cohort_name": "TH,PC"})

        csv_body = (
            "SharpSpring ID,Lead Score (with decay),Unsubscribe Reason(s),First Name,Last Name,Email,Country,"
            "Number of Bounces,Hard Bounced Email Address,Is Unsubscribed,Client,App - Registered,"
            "App - UNIQUE Registered,DOB,Gender,Aetna Language,Aetna - Access Code,Registration Date,"
            "Aetna Status Live?,Location US or Canada?,Launch Date,Member Effective Date,Products,Cohort Group\n"
            "2000150823182338,21,,Oliver,Mitchell,oliver.ss@example.com,USA,0,0,0,Aetna,Yes,Yes,1963-07-20,Female,English,FSBP,2026-12-02,1,1,2026-12-03,2026-08-22,aetna-prod-007,\"TH,PC\"\n"
            "2000150740730882,6,Unsubscribed,Ethan,Thompson,unsub.ss@example.com,UK,0,0,1,,,,1983-11-02,Male,Spanish,163210351,,0,0,2026-11-18,2026-05-03,,TH\n"
            "2000150688389122,4,Invalid Email,Sophie,Bennett,bounce.ss@example.com,Hong Kong SAR,1,1,0,,,,,English,MAPLES2020,,0,0,2026-11-12,2026-11-24,,PC\n"
        )
        imp = GlobalImp.create({
            "name": "SharpSpring Full Global CSV Test",
            "import_file": base64.b64encode(csv_body.encode("utf-8")).decode("ascii"),
            "import_filename": "Leads2026_12_09.csv",
            "apply_list_rules": False,
        })
        imp.action_process_import()

        self.assertEqual(imp.import_status, "completed")
        self.assertEqual(imp.created_contacts, 3)
        self.assertEqual(imp.blacklisted_count, 2)
        self.assertEqual(imp.error_records, 0)

        oliver = Contact.search([("email", "=", "oliver.ss@example.com")], limit=1)
        self.assertTrue(oliver)
        self.assertEqual(oliver.first_name, "Oliver")
        self.assertEqual(oliver.country_id.code, "US")
        self.assertEqual(oliver.x_drip_country, "United States")
        self.assertEqual(oliver.x_studio_app_registered, "Yes")
        self.assertTrue(oliver.x_studio_aetna_status_live)
        self.assertIn(prod, oliver.x_studio_products_2)
        self.assertFalse(oliver.list_ids)
        self.assertFalse(Blacklist.search([("email", "=", "oliver.ss@example.com"), ("active", "=", True)]))

        unsub = Contact.search([("email", "=", "unsub.ss@example.com")], limit=1)
        self.assertEqual(unsub.x_studio_aetna_language, "Spanish")
        self.assertEqual(unsub.country_id.code, "GB")
        self.assertTrue(unsub.is_blacklisted)
        self.assertTrue(Blacklist.search([("email", "=", "unsub.ss@example.com"), ("active", "=", True)]))

        bounced = Contact.search([("email", "=", "bounce.ss@example.com")], limit=1)
        self.assertEqual(bounced.message_bounce, 1)
        self.assertEqual(bounced.country_id.code, "HK")
        self.assertTrue(bounced.is_blacklisted)

    def test_global_contact_import_cr_newlines_and_extra_columns(self):
        Contact = self.env["mailing.contact"]
        GlobalImp = self.env["drip.global.contact.import"]

        # Classic Mac CR-only line endings, quoted CR inside a field, and extra trailing column
        cr_csv = (
            "First Name,Last Name,Email,Country\r"
            "\"Alice\rAnn\",Smith,alice.cr@example.com,USA,extra_col\r"
            "Bob,Jones,bob.cr@example.com,UK\r"
        )
        imp = GlobalImp.create({
            "name": "CR Line Ending Test",
            "import_file": base64.b64encode(cr_csv.encode("utf-8")).decode("ascii"),
            "import_filename": "mac_export.csv",
        })
        imp.action_process_import()

        self.assertEqual(imp.import_status, "completed")
        self.assertEqual(imp.created_contacts, 2)
        self.assertEqual(imp.error_records, 0)
        alice = Contact.search([("email", "=", "alice.cr@example.com")], limit=1)
        self.assertTrue(alice)
        self.assertEqual(alice.country_id.code, "US")
        bob = Contact.search([("email", "=", "bob.cr@example.com")], limit=1)
        self.assertTrue(bob)
        self.assertEqual(bob.country_id.code, "GB")

    def test_global_contact_import_product_mapping_prefix_variants(self):
        Contact = self.env["mailing.contact"]
        Product = self.env["drip.product.mapping"]
        GlobalImp = self.env["drip.global.contact.import"]

        p002 = Product.create({"name": "002", "product_value": "prod-002", "cohort_name": "TH"})
        p007 = Product.create({"name": "Aetna 007", "product_value": "aetna-prod-007", "cohort_name": "PC"})

        csv_body = (
            "First Name,Last Name,Email,Country,Products,Cohort Group\n"
            "Liam,Carter,liam.carter@example.com,Colombia,aetna-prod-002,TH\n"
            "Nora,Grant,nora.grant@example.com,USA,prod-007,\n"
        )
        imp = GlobalImp.create({
            "name": "Product Prefix Variant Test",
            "import_file": base64.b64encode(csv_body.encode("utf-8")).decode("ascii"),
            "import_filename": "products_prefix.csv",
            "create_missing_products": True,
        })
        imp.action_process_import()

        self.assertEqual(imp.import_status, "completed")
        self.assertEqual(imp.created_contacts, 2)
        liam = Contact.search([("email", "=", "liam.carter@example.com")], limit=1)
        self.assertIn(p002, liam.x_studio_products_2)
        self.assertFalse(Product.search([("product_value", "=", "aetna-prod-002")]))

        nora = Contact.search([("email", "=", "nora.grant@example.com")], limit=1)
        self.assertIn(p007, nora.x_studio_products_2)
        self.assertEqual(nora.x_studio_cohort_group, "PC")

    def test_landing_pages_stop_register_and_family_invite(self):
        from ..models.mailing import _rewrite_sharpspring_landing_links

        Page = self.env["drip.landing.page"]
        Rule = self.env["drip.mailing.list.rule"]
        Contact = self.env["mailing.contact"]
        Product = self.env["drip.product.mapping"]
        Mailing = self.env["mailing.mailing"]

        Page._ensure_default_landing_pages_and_rules()
        self.assertTrue(Page.search([("slug", "=", "info")]))
        invite_page = Page.search([("slug", "=", "invite-family")], limit=1)
        stop_page = Page.search([("slug", "=", "stop-register")], limit=1)
        self.assertTrue(invite_page)
        self.assertTrue(stop_page)
        self.assertEqual(invite_page.privacy_policy_url, "https://vhealth-teladochealth.com/en/disclaimer")

        already_rule = Rule.search([("name", "=", "Members who are already registered (work/personal)")], limit=1)
        self.assertTrue(already_rule)
        self.assertIn("x_studio_are_you_registered_with_vhealth_by_aetna", already_rule.filter_domain)

        prod = Product.create({"name": "002", "product_value": "prod-002", "cohort_name": "TH"})
        primary = Contact.create({
            "name": "Liam Carter",
            "first_name": "Liam",
            "email": "liam.primary@example.com",
            "x_studio_first_name": "Liam",
            "x_studio_client": "Aetna",
            "x_studio_sub_client": "McDermott",
            "x_studio_aetna_access_code": "503540474",
            "x_studio_cohort_group": "TH",
            "x_studio_aetna_language": "Spanish",
            "x_studio_products_2": [(4, prod.id)],
        })

        # Signed token & legacy URL rewriting
        tok = primary._get_landing_token()
        self.assertTrue(primary._verify_landing_token(tok))
        self.assertFalse(primary._verify_landing_token("bad-token"))
        rewritten = _rewrite_sharpspring_landing_links(
            '<a href="https://info.vhealth-teladochealth.com/stop-register/">Stop</a>'
            '<a href="https://info.vhealth-teladochealth.com/invite?client=iseglobal">Invite</a>'
            '<a href="https://teladoc.skysize.io/vhealth/stop-register">OdooStop</a>'
            '<a href="https://teladoc.skysize.io/vhealth/stop-register/">OdooStopSlash</a>'
            '<a href="/stop-register/">RelStopSlash</a>',
            primary,
        )
        self.assertIn("/vhealth/stop-register", rewritten)
        self.assertIn("/vhealth/invite-family", rewritten)
        self.assertEqual(rewritten.count(f"cid={primary.id}"), 5)
        self.assertIn("client=iseglobal", rewritten)

        # Stop Register workflow updates all fields & lists
        stop_sub = stop_page._process_stop_register(primary, source_url=primary.get_stop_register_url())
        self.assertEqual(stop_sub.state, "done")
        self.assertEqual(primary.x_studio_app_registered, "Yes")
        self.assertEqual(primary.x_studio_app_unique_registered, "Yes")
        self.assertEqual(primary.x_studio_are_you_registered_with_vhealth_by_aetna, "Yes")
        self.assertTrue(primary.x_studio_not_registered_anymore)
        list_names = primary.list_ids.mapped("name")
        self.assertIn("Members who are already registered (work/personal)", list_names)
        self.assertIn("All REGISTERED members", list_names)

        # Family Invite submission requires explicit consent
        with self.assertRaises(ValidationError):
            invite_page._process_family_invite_submission({
                "primary_first_name": "Liam",
                "primary_email": "liam.primary@example.com",
                "dependent_first_name": "Maya",
                "dependent_email": "maya.dep@example.com",
                "consent": False,
            })

        # Valid Family Invite submission creates dependent, inherits access code/products, & creates family_invite mailing
        invite_tmpl = Mailing.create({
            "subject": "vHealth Worldwide - Family Invited",
            "is_template": True,
            "drip_report_category": "family_invite",
            "body_arch": "<p>Welcome <t t-out='object.x_studio_first_name'/></p>",
            "body_html": "<p>Welcome <t t-out='object.x_studio_first_name'/></p>",
        })
        invite_page.write({"family_invite_template_id": invite_tmpl.id})
        inv_sub = invite_page._process_family_invite_submission(
            {
                "primary_first_name": "Liam",
                "primary_email": "liam.primary@example.com",
                "dependent_first_name": "Maya",
                "dependent_email": "maya.dep@example.com",
                "dependent_phone": "+15551234567",
                "consent": True,
            },
            source_url="https://teladoc.skysize.io/vhealth/invite-family?client=iseglobal",
            client_param="iseglobal",
            primary_contact=primary,
        )
        self.assertEqual(inv_sub.state, "done")
        self.assertTrue(inv_sub.invite_mailing_id)
        self.assertEqual(inv_sub.invite_mailing_id.drip_report_category, "family_invite")

        dep = inv_sub.dependent_contact_id
        self.assertTrue(dep)
        self.assertEqual(dep.email, "maya.dep@example.com")
        self.assertEqual(dep.x_studio_primary_member_first_name, "Liam")
        self.assertTrue(dep.x_studio_is_dependent_from_invite_form)
        self.assertEqual(dep.x_studio_member_type, "Dependent")
        self.assertEqual(dep.x_studio_family_member_explicit_consent_1, "I Consent")
        self.assertEqual(dep.x_studio_aetna_access_code, "503540474")
        self.assertEqual(dep.x_studio_aetna_language, "Spanish")
        self.assertIn(prod, dep.x_studio_products_2)
        self.assertEqual(dep.x_studio_family_invite_form_url, "https://teladoc.skysize.io/vhealth/invite-family?client=iseglobal")
        self.assertEqual(primary.x_studio_dependent_email, "maya.dep@example.com")
        self.assertEqual(primary.x_studio_dependent_first_name, "Maya")

        # Tracked link click on an unsigned /vhealth/stop-register URL also triggers Stop Register via mailing.trace
        non_reg = Contact.create({
            "name": "Sam NonReg",
            "email": "sam.nonreg@example.com",
            "x_studio_client": "Aetna",
            "x_studio_app_registered": "No",
        })
        m_nonreg = Mailing.create({
            "subject": "Non Register Followup",
            "is_template": False,
            "state": "done",
            "mailing_model_id": self.env.ref("mass_mailing.model_mailing_list").id,
        })
        trace_sr = self.env["mailing.trace"].create({
            "mass_mailing_id": m_nonreg.id,
            "model": "mailing.contact",
            "res_id": non_reg.id,
            "email": non_reg.email,
            "trace_status": "sent",
        })
        tracker_sr = self.env["link.tracker"].create({"url": "https://teladoc.skysize.io/vhealth/stop-register"})
        self.env["link.tracker.click"].create({
            "link_id": tracker_sr.id,
            "mailing_trace_id": trace_sr.id,
            "ip": "127.0.0.1",
        })
        self.assertEqual(non_reg.x_studio_app_registered, "Yes")
        self.assertEqual(non_reg.x_studio_app_unique_registered, "Yes")
        self.assertEqual(non_reg.x_studio_are_you_registered_with_vhealth_by_aetna, "Yes")
        self.assertTrue(non_reg.x_studio_not_registered_anymore)
        self.assertIn("Members who are already registered (work/personal)", non_reg.list_ids.mapped("name"))
        self.assertIn("All REGISTERED members", non_reg.list_ids.mapped("name"))

    def test_contact_cohort_group_dropdown_and_custom_value(self):
        Contact = self.env["mailing.contact"]
        Product = self.env["drip.product.mapping"]

        Product.create({"name": "Gold Plan", "product_value": "gold-01", "cohort_name": "Gold"})
        options = dict(Contact._get_cohort_group_selection())
        for expected in ("TH", "MH", "PC", "TH + MH", "Gold", "__custom__"):
            self.assertIn(expected, options)

        c = Contact.create({"name": "Cohort Test", "email": "cohort.test@example.com"})
        self.assertFalse(c.x_drip_cohort_selection)

        # Selecting preset updates x_studio_cohort_group
        c.write({"x_drip_cohort_selection": "TH + MH"})
        self.assertEqual(c.x_studio_cohort_group, "TH + MH")

        # Writing arbitrary custom cohort keeps Char flexibility and surfaces __custom__ in UI
        c.write({"x_studio_cohort_group": "Enterprise Custom"})
        self.assertEqual(c.x_drip_cohort_selection, "__custom__")
        self.assertEqual(c.x_studio_cohort_group, "Enterprise Custom")

    def test_visual_workflows_all_seven_sharpspring_rules_and_actions(self):
        Workflow = self.env["drip.workflow"]
        ActionGroup = self.env["drip.action.group"]
        Schedule = self.env["drip.action.group.schedule"]
        Exclusion = self.env["drip.action.group.exclusion"]
        Contact = self.env["mailing.contact"]
        List = self.env["mailing.list"]
        Mailing = self.env["mailing.mailing"]
        Trace = self.env["mailing.trace"]

        Workflow._ensure_default_workflows()
        # Idempotent second call creates 0 duplicates
        self.assertEqual(Workflow._ensure_default_workflows(), 0)
        for code in (
            "wf_unengaged_launch_emails",
            "wf_aetna_status_live",
            "wf_unengaged_launch_opened",
            "wf_register_status_yes",
            "wf_unengaged_unregistered_opened_vhealth",
            "wf_not_talent_trust",
            "wf_aetna_stop_register",
        ):
            self.assertTrue(Workflow.search([("code", "=", code)]), f"Missing preset {code}")

        # 1 & 3: Unengaged Launch Emails -> check_for_engagement -> later opens email
        m_l1 = Mailing.create({
            "subject": "Welcome",
            "drip_internal_name": "vHealth - Launch #1 (2025)",
            "is_template": False,
            "state": "done",
            "mailing_model_id": self.env.ref("mass_mailing.model_mailing_list").id,
        })
        c_uneng = Contact.create({"name": "Uneng", "email": "uneng.launch@example.com"})
        c_opened = Contact.create({"name": "Opened", "email": "opened.launch@example.com"})
        Trace.create({"mass_mailing_id": m_l1.id, "model": "mailing.contact", "res_id": c_uneng.id, "email": c_uneng.email, "trace_status": "sent"})
        t_open = Trace.create({"mass_mailing_id": m_l1.id, "model": "mailing.contact", "res_id": c_opened.id, "email": c_opened.email, "trace_status": "sent"})
        t_open.set_opened()

        c_uneng.write({"x_studio_check_for_engagement": True})
        c_opened.write({"x_studio_check_for_engagement": True})
        self.assertIn("Has not opened any launch email", c_uneng.list_ids.mapped("name"))
        self.assertNotIn("Has not opened any launch email", c_opened.list_ids.mapped("name"))

        # Now c_uneng opens an email -> Workflow #3 removes from "Has not opened any launch email"
        t_reeng = Trace.create({"mass_mailing_id": m_l1.id, "model": "mailing.contact", "res_id": c_uneng.id, "email": c_uneng.email, "trace_status": "sent"})
        t_reeng.set_opened()
        self.assertNotIn("Has not opened any launch email", c_uneng.list_ids.mapped("name"))

        # 2: Aetna Status Live -> All Live Contacts [SEND TO ALL]
        c_live = Contact.create({"name": "Live", "email": "live.member@example.com"})
        c_live.write({"x_studio_aetna_status_live": True})
        self.assertIn("All Live Contacts [SEND TO ALL]", c_live.list_ids.mapped("name"))

        # 5: Unengaged Unregistered opened ANY vHealth email
        uneng_unreg_list = List.search([("name", "=ilike", "UN-ENGAGED UN-registered")], limit=1)
        c_u5 = Contact.create({
            "name": "U5",
            "email": "u5@example.com",
            "list_ids": [(4, uneng_unreg_list.id)],
        })
        t_vhealth = Trace.create({"mass_mailing_id": m_l1.id, "model": "mailing.contact", "res_id": c_u5.id, "email": c_u5.email, "trace_status": "sent"})
        t_vhealth.set_opened()
        self.assertNotIn("UN-ENGAGED UN-registered", c_u5.list_ids.mapped("name"))
        self.assertIn("ENGAGED UN-registered", c_u5.list_ids.mapped("name"))

        # 6: NOT Talent Trust
        c_tt = Contact.create({"name": "TT", "email": "tt@example.com", "x_studio_sub_client": "Talent Trust"})
        self.assertFalse(c_tt.x_studio_is_group_talent_trust)
        c_nott = Contact.create({"name": "NonTT", "email": "nott@example.com", "x_studio_sub_client": "McDermott"})
        self.assertEqual(c_nott.x_studio_is_group_talent_trust, "NOT TT")

        # 7 -> 4 Cascade: Stop Register link click -> marks registered -> removes lists, excludes from Action Group, preserves existing Cohort
        launch_ag = ActionGroup.create({
            "name": "NEW GROUP LAUNCH EMAILS",
            "exclude_registered": False,
        })
        src_list = List.create({"name": "Test Launch Cohort"})
        sched = Schedule.create({"mailing_list_id": src_list.id, "action_group_id": launch_ag.id})
        engaged_unreg_list = List.search([("name", "=ilike", "ENGAGED UN-registered")], limit=1)

        c_sr = Contact.create({
            "name": "StopReg Cascade",
            "email": "stopreg.cascade@example.com",
            "x_studio_cohort_group": "PC",
            "list_ids": [(6, 0, [src_list.id, engaged_unreg_list.id])],
        })
        c_sr_empty_cohort = Contact.create({
            "name": "Reg Empty Cohort",
            "email": "reg.empty@example.com",
        })
        c_sr_empty_cohort.write({"x_studio_app_registered": "Yes"})
        self.assertEqual(c_sr_empty_cohort.x_studio_cohort_group, "TH")

        t_sr = Trace.create({"mass_mailing_id": m_l1.id, "model": "mailing.contact", "res_id": c_sr.id, "email": c_sr.email, "trace_status": "sent"})
        tracker = self.env["link.tracker"].create({"url": "https://info.vhealth-teladochealth.com/stop-register/"})
        self.env["link.tracker.click"].create({"link_id": tracker.id, "mailing_trace_id": t_sr.id, "ip": "127.0.0.1"})

        self.assertEqual(c_sr.x_studio_app_registered, "Yes")
        self.assertIn("All REGISTERED members", c_sr.list_ids.mapped("name"))
        self.assertIn("All Live Contacts [SEND TO ALL]", c_sr.list_ids.mapped("name"))
        self.assertNotIn("ENGAGED UN-registered", c_sr.list_ids.mapped("name"))
        self.assertEqual(c_sr.x_studio_cohort_group, "PC")
        self.assertTrue(Exclusion.search([("action_group_id", "=", launch_ag.id), ("contact_id", "=", c_sr.id)]))
        self.assertNotIn(c_sr.id, sched._get_target_contacts().ids)

        # Reusable Action Group + Direct Google Sheet Push + Webhook POST
        gs_conn = self.env["drip.gsheet.connection"].create({
            "name": "WF GSheet",
            "auth_type": "webhook",
            "webhook_url": "https://script.google.com/macros/s/test/exec",
        })
        reusable_ag = ActionGroup.create({
            "name": "Notify External Sheet AG",
            "usage_scope": "workflow",
            "step_ids": [
                (0, 0, {
                    "sequence": 10,
                    "action_type": "gsheet_push",
                    "gsheet_connection_id": gs_conn.id,
                    "gsheet_worksheet_name": "Re-engaged",
                    "gsheet_field_map": "Email=email\nGroup=x_studio_sub_client",
                }),
                (0, 0, {
                    "sequence": 20,
                    "action_type": "webhook_post",
                    "webhook_url": "https://hooks.example.com/test",
                }),
            ],
        })
        wf_ext = Workflow.create({
            "name": "Test External Sync WF",
            "action_group_id": reusable_ag.id,
            "trigger_ids": [
                (0, 0, {
                    "trigger_type": "field_change",
                    "field_name": "x_studio_sub_group",
                    "change_operator": "is_set",
                    "also_on_create": False,
                }),
            ],
        })
        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        with patch("odoo.addons.pipeline_email_marketing.models.action_group.requests.post", return_value=mock_resp) as post_mock:
            c_sr.write({"x_studio_sub_group": "Group A"})
            self.assertEqual(post_mock.call_count, 2)
        self.assertTrue(self.env["drip.workflow.log"].search([("workflow_id", "=", wf_ext.id), ("contact_id", "=", c_sr.id), ("status", "=", "executed")]))

    def test_stop_register_keeps_lists_even_with_strict_dynamic_rules_and_sync_after(self):
        Page = self.env["drip.landing.page"]
        Workflow = self.env["drip.workflow"]
        Rule = self.env["drip.mailing.list.rule"]
        List = self.env["mailing.list"]
        Contact = self.env["mailing.contact"]

        Page._ensure_default_landing_pages_and_rules()
        stop_page = Page.search([("slug", "=", "stop-register")], limit=1)
        wf_stop = Workflow.search([("code", "=", "wf_aetna_stop_register")], limit=1)
        self.assertTrue(wf_stop)
        self.assertFalse(wf_stop.sync_list_rules_after)

        # Simulate existing DB where strict dynamic list rules have sync_removals_on_import=True
        # and wf_aetna_stop_register still has sync_list_rules_after=True
        reg_list = List.search([("name", "=ilike", "All REGISTERED members")], limit=1)
        Rule.create({
            "name": "All Registered Members (Strict)",
            "mailing_list_id": reg_list.id,
            "require_active_member": True,
            "filter_domain": "[('x_studio_location_us_or_canada', '=', True), '|', ('x_studio_app_unique_registered', '=', 'Yes'), ('x_studio_app_registered', '=', 'Yes')]",
            "auto_assign_on_import": True,
            "sync_removals_on_import": True,
        })
        already_rule = Rule.search([("name", "=", "Members who are already registered (work/personal)")], limit=1)
        already_rule.write({"sync_removals_on_import": True})
        wf_stop.write({"sync_list_rules_after": True})

        # Contact missing x_studio_client='Aetna', x_studio_vhealth_contact=True, and x_studio_location_us_or_canada=True
        contact = Contact.create({
            "name": "Any Email Contact",
            "email": "any.email.stop@example.com",
            "x_studio_vhealth_contact": False,
            "x_studio_location_us_or_canada": False,
        })
        stop_page._process_stop_register(contact, source_url=contact.get_stop_register_url())

        self.assertEqual(contact.x_studio_app_registered, "Yes")
        self.assertEqual(contact.x_studio_app_unique_registered, "Yes")
        self.assertEqual(contact.x_studio_are_you_registered_with_vhealth_by_aetna, "Yes")
        self.assertTrue(contact.x_studio_not_registered_anymore)
        list_names = contact.list_ids.mapped("name")
        self.assertIn("Members who are already registered (work/personal)", list_names)
        self.assertIn("All REGISTERED members", list_names)
