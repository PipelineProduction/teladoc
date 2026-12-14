{
    "name": "Pipeline Email marketing",
    "summary": "Multi-Client Member Onboarding, Automated Drip Campaigns, Dynamic List Rules & Google Sheets Sync",
    "version": "20.0.1.0.18",
    "category": "Marketing/Email Marketing",
    "license": "LGPL-3",
    "author": "Pipeline Digital",
    "website": "https://pipelinedigital.co.uk/",
    "description": """
Pipeline Email marketing
========================

Configurable multi-client member lifecycle management, drip campaign automation, and Google Sheets synchronization for Odoo Email Marketing.

Key Features & Capabilities:
-----------------------------
* **Configurable Action Groups & Drip Engine**: Multi-step automated sequences (Send Email, Update Contact Field, Add/Remove from Mailing List) with custom exclusion domains and per-campaign minute testing overrides.
* **Dynamic Mailing List Rules**: Define reusable contact filter domains under Configuration and rebuild segmented mailing lists with one click while preserving opt-out subscriptions.
* **Google Sheet Connections (Push & Pull)**: Connect any Google Spreadsheet and worksheet tab directly from Configuration using a Google Service Account (API v4) or Apps Script Webhook, with field mapping and rule-based Pull targets (direct contact upsert or import batch).
* **Member Lifecycle Imports**: Generic Eligibility Import, Registration Import, Product/Cohort Mapping, and Member Removal workflows.
* **Gmail-Safe Email Delivery**: Hardened inline layout helpers preserving Odoo visual editor editability (`body_arch`) alongside Gmail-compatible output (`body_html`).
    """,
    "depends": ["mass_mailing", "mail", "web"],
    "data": [
        "security/security.xml",
        "security/ir.access.csv",
        "data/ir_cron.xml",
        "views/product_mapping_views.xml",
        "views/list_rule_views.xml",
        "views/gsheet_connection_views.xml",
        "views/import_views.xml",
        "views/member_removal_views.xml",
        "views/mailing_contact_views.xml",
        "views/mailing_views.xml",
        "views/action_group_views.xml",
        "views/visual_workflow_views.xml",
        "views/schedule_action_group_wizard_views.xml",
        "views/rebuild_mailing_lists_wizard_views.xml",
        "views/action_group_schedule_views.xml",
        "views/mailing_list_views.xml",
        "views/setup_wizard_views.xml",
        "views/reporting_views.xml",
        "views/landing_page_templates.xml",
        "views/landing_page_views.xml",
        "views/menus.xml",
        "data/upgrade_cleanup.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "pipeline_email_marketing/static/src/dashboard/dashboard.scss",
            "pipeline_email_marketing/static/src/dashboard/dashboard.js",
            "pipeline_email_marketing/static/src/dashboard/dashboard.xml",
        ],
    },
    "installable": True,
    "application": True,
}
