"""
pranera_knit/patches/v1_35/add_sample_bit_issue.py

Sample Bit Issue: a small piece cut from a roll (shade / GSM / lab sample)
is posted as a Material Issue for that roll's item, batch and warehouse,
recording who issued it and to whom. Logic: api/sample_bit_issue.py.

Creates:
  "Sample Bit Issue"  one record per bit, linked to its Stock Entry. A
                      separate DocType because `tabStock Entry` is at the
                      MariaDB row-size limit and can't take more fields.
  Knit App Pages "sample-bit-issue" and "sample-bit-report" (via the v1_10
  seeding).
"""
import frappe

from pranera_knit.patches.v1_10.add_knit_app_page_access import execute as seed_pages

MODULE = "Knit Module"
DOCTYPE = "Sample Bit Issue"
# Records are only written by the app, so everyone else just reads them.
READ_ROLES = ("Stock User", "Stock Manager", "Stock  - User", "Stock - Manager", "Textiles - Stock User")

FIELDS = [
    {"fieldname": "roll", "label": "Roll", "fieldtype": "Link", "options": "Roll", "reqd": 1,
     "in_list_view": 1, "in_standard_filter": 1, "search_index": 1},
    {"fieldname": "item_code", "label": "Item", "fieldtype": "Link", "options": "Item", "reqd": 1,
     "in_list_view": 1, "in_standard_filter": 1},
    {"fieldname": "item_name", "label": "Item Name", "fieldtype": "Data"},
    {"fieldname": "batch", "label": "Batch", "fieldtype": "Link", "options": "Batch", "reqd": 1,
     "in_standard_filter": 1},
    {"fieldname": "warehouse", "label": "Warehouse", "fieldtype": "Link", "options": "Warehouse", "reqd": 1,
     "in_standard_filter": 1},
    {"fieldname": "work_order", "label": "Work Order", "fieldtype": "Link", "options": "Work Order"},
    {"fieldname": "column_break_1", "fieldtype": "Column Break"},
    {"fieldname": "issued_on", "label": "Issued On", "fieldtype": "Datetime", "reqd": 1, "search_index": 1},
    {"fieldname": "qty", "label": "Qty", "fieldtype": "Float", "precision": "3", "reqd": 1, "in_list_view": 1},
    {"fieldname": "uom", "label": "UOM", "fieldtype": "Link", "options": "UOM"},
    {"fieldname": "weight", "label": "Weight (Kgs)", "fieldtype": "Float", "precision": "3"},
    {"fieldname": "stock_entry", "label": "Stock Entry", "fieldtype": "Link", "options": "Stock Entry",
     "search_index": 1},
    {"fieldname": "status", "label": "Status", "fieldtype": "Select", "options": "Issued\nCancelled",
     "default": "Issued", "in_list_view": 1, "in_standard_filter": 1},
    {"fieldname": "section_people", "fieldtype": "Section Break", "label": "Issued By / To"},
    {"fieldname": "issued_by", "label": "Issued By", "fieldtype": "Link", "options": "Employee", "reqd": 1,
     "in_standard_filter": 1},
    {"fieldname": "issued_by_name", "label": "Issued By Name", "fieldtype": "Data"},
    {"fieldname": "column_break_2", "fieldtype": "Column Break"},
    {"fieldname": "issued_to_type", "label": "Issued To Type", "fieldtype": "Select",
     "options": "Employee\nCustomer\nSupplier\nOther", "reqd": 1},
    {"fieldname": "issued_to", "label": "Issued To", "fieldtype": "Dynamic Link", "options": "issued_to_type"},
    {"fieldname": "issued_to_name", "label": "Issued To Name", "fieldtype": "Data", "reqd": 1, "in_list_view": 1},
    {"fieldname": "section_more", "fieldtype": "Section Break"},
    {"fieldname": "remarks", "label": "Remarks", "fieldtype": "Small Text"},
    {"fieldname": "column_break_3", "fieldtype": "Column Break"},
    {"fieldname": "roll_qty_before", "label": "Roll Qty Before", "fieldtype": "Float", "precision": "3"},
    {"fieldname": "roll_qty_after", "label": "Roll Qty After", "fieldtype": "Float", "precision": "3"},
    {"fieldname": "processed_roll", "label": "Roll Was Already Processed", "fieldtype": "Check",
     "description": "The bit came off the roll's current weight, not its knitted weight."},
    {"fieldname": "request_id", "label": "Request ID", "fieldtype": "Data", "unique": 1, "hidden": 1,
     "no_copy": 1},
]


def execute():
    if not frappe.db.exists("DocType", DOCTYPE):
        perms = [{"role": "System Manager", "read": 1, "report": 1, "export": 1}]
        perms += [{"role": r, "read": 1, "report": 1, "export": 1}
                  for r in READ_ROLES if frappe.db.exists("Role", r)]
        fields = [dict(f, read_only=0 if f["fieldtype"].endswith("Break") else 1) for f in FIELDS]
        frappe.get_doc({
            "doctype": "DocType", "name": DOCTYPE, "module": MODULE, "custom": 1,
            "autoname": "SBI/.YY./.#####", "naming_rule": "Expression (old style)",
            "sort_field": "creation", "sort_order": "DESC", "title_field": "roll",
            "fields": fields, "permissions": perms,
        }).insert(ignore_permissions=True)

    seed_pages()
