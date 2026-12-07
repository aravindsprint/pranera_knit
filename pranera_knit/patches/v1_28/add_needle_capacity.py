"""
pranera_knit/patches/v1_28/add_needle_capacity.py

Needle / sinker capacity per machine, and the spare stock it should keep.
Logic: pranera_knit/needle_capacity.py, api/needle_capacity.py.

Creates:
  "Machine Needle Setup Item"  child: one row per needle track / sinker of a
                               machine — section (Cylinder / Dial / Sinker),
                               track, item, capacity (needles in that track),
                               current stock counted on the floor, and the
                               worked-out spare target and required qty.
  "Machine Needle Setup"       one per knitting Workstation (named by it):
                               spare % (default 10), counted on / by, rows.
  Knit App Page "needle-capacity" (via the v1_10 seeding).
"""
import frappe

from pranera_knit.patches.v1_10.add_knit_app_page_access import execute as seed_pages

MODULE = "Knit Module"
CHILD = "Machine Needle Setup Item"
PARENT = "Machine Needle Setup"
EDIT_ROLES = ("Manufacturing Manager", "Stock Manager")
READ_ROLES = ("Manufacturing User", "Stock User")

CHILD_FIELDS = [
    {"fieldname": "section", "label": "Section", "fieldtype": "Select",
     "options": "Cylinder\nDial\nSinker\nBed", "default": "Cylinder", "reqd": 1, "in_list_view": 1,
     "columns": 1},
    {"fieldname": "track", "label": "Track", "fieldtype": "Int", "in_list_view": 1, "columns": 1,
     "description": "1–4 for needles; leave 0 for sinkers"},
    {"fieldname": "item_code", "label": "Needle / Sinker", "fieldtype": "Link", "options": "Item",
     "reqd": 1, "in_list_view": 1, "columns": 3},
    {"fieldname": "item_name", "label": "Item Name", "fieldtype": "Data", "read_only": 1,
     "fetch_from": "item_code.item_name"},
    {"fieldname": "capacity", "label": "Capacity", "fieldtype": "Int", "reqd": 1, "in_list_view": 1,
     "columns": 1, "description": "Needles / sinkers this track holds"},
    {"fieldname": "current_stock", "label": "Current Stock", "fieldtype": "Float", "in_list_view": 1,
     "columns": 1, "description": "Spare stock counted for this machine"},
    {"fieldname": "spare_target", "label": "Spare Target", "fieldtype": "Int", "read_only": 1,
     "in_list_view": 1, "columns": 1},
    {"fieldname": "required_qty", "label": "Required", "fieldtype": "Int", "read_only": 1,
     "in_list_view": 1, "columns": 1},
]

PARENT_FIELDS = [
    {"fieldname": "workstation", "label": "Machine", "fieldtype": "Link", "options": "Workstation",
     "reqd": 1, "unique": 1, "in_list_view": 1, "in_standard_filter": 1},
    {"fieldname": "spare_percent", "label": "Spare %", "fieldtype": "Percent", "default": "10",
     "reqd": 1, "in_list_view": 1,
     "description": "Spare stock to keep, as a % of each track's capacity"},
    {"fieldname": "column_break_1", "fieldtype": "Column Break"},
    {"fieldname": "counted_on", "label": "Stock Counted On", "fieldtype": "Date", "in_list_view": 1},
    {"fieldname": "counted_by", "label": "Counted By", "fieldtype": "Link", "options": "User",
     "read_only": 1},
    {"fieldname": "total_required", "label": "Total Required", "fieldtype": "Int", "read_only": 1,
     "in_list_view": 1},
    {"fieldname": "section_items", "fieldtype": "Section Break", "label": "Needles and Sinkers"},
    {"fieldname": "items", "label": "Items", "fieldtype": "Table", "options": CHILD},
    {"fieldname": "remarks", "label": "Remarks", "fieldtype": "Small Text"},
]


def _sync_fields(doctype, fields):
    doc = frappe.get_doc("DocType", doctype)
    existing = {f.fieldname for f in doc.fields}
    added = False
    for f in fields:
        if f["fieldname"] not in existing:
            doc.append("fields", f)
            added = True
    if added:
        doc.save(ignore_permissions=True)


def execute():
    if not frappe.db.exists("DocType", CHILD):
        frappe.get_doc({
            "doctype": "DocType", "name": CHILD, "module": MODULE, "custom": 1,
            "istable": 1, "editable_grid": 1, "fields": CHILD_FIELDS,
        }).insert(ignore_permissions=True)
    else:
        _sync_fields(CHILD, CHILD_FIELDS)

    if not frappe.db.exists("DocType", PARENT):
        perms = [{"role": "System Manager", "read": 1, "write": 1, "create": 1, "delete": 1,
                  "report": 1, "export": 1}]
        perms += [{"role": r, "read": 1, "write": 1, "create": 1, "report": 1, "export": 1}
                  for r in EDIT_ROLES if frappe.db.exists("Role", r)]
        perms += [{"role": r, "read": 1, "report": 1}
                  for r in READ_ROLES if frappe.db.exists("Role", r)]
        frappe.get_doc({
            "doctype": "DocType", "name": PARENT, "module": MODULE, "custom": 1,
            "autoname": "field:workstation", "naming_rule": "By fieldname",
            "track_changes": 1, "sort_field": "workstation", "sort_order": "ASC",
            "fields": PARENT_FIELDS, "permissions": perms,
        }).insert(ignore_permissions=True)
    else:
        _sync_fields(PARENT, PARENT_FIELDS)

    seed_pages()
