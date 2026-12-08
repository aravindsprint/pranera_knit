"""
Oil Issue page (api/oil_issue.py).

* Asset Repair.custom_issue_type (fixture) tells the Needle / Sinker Issue and
  Oil Issue pages' records apart. Every spare issue raised before this patch
  came from the Needle / Sinker Issue page: mark those "Needle / Sinker".
* Seed the "Knit App Page" record for the new page (key "oil-issue").
"""
import frappe

from pranera_knit.patches.v1_10.add_knit_app_page_access import execute as seed_pages


def execute():
    # Patches run before fixtures sync: create the field here so the backfill
    # below can run in the same migrate (the fixture then matches it).
    if not frappe.get_meta("Asset Repair").has_field("custom_issue_type"):
        from frappe.custom.doctype.custom_field.custom_field import create_custom_field
        create_custom_field("Asset Repair", {
            "fieldname": "custom_issue_type", "label": "Issue Type", "fieldtype": "Select",
            "options": "\nNeedle / Sinker\nOil", "insert_after": "custom_workstation",
            "read_only": 1, "no_copy": 1, "in_list_view": 1, "in_standard_filter": 1,
            "module": "Knit Module",
            "description": "Knit App page this spare issue was raised from (Needle / Sinker Issue or Oil Issue).",
        })
        frappe.clear_cache(doctype="Asset Repair")
    if frappe.db.has_column("Asset Repair", "custom_issue_type"):
        frappe.db.sql(
            """
            UPDATE `tabAsset Repair`
            SET custom_issue_type = 'Needle / Sinker'
            WHERE IFNULL(custom_issue_type, '') = ''
              AND stock_consumption = 1
              AND IFNULL(custom_workstation, '') != ''
            """
        )
    seed_pages()
