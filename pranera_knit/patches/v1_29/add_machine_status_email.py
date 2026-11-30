"""
pranera_knit/patches/v1_29/add_machine_status_email.py

"Machine Status Email Settings" (Single): who gets the twice-daily Machine
Status email (pranera_knit/machine_status_email.py) and which runs are on.
"""
import frappe

MODULE = "Knit Module"
DOCTYPE = "Machine Status Email Settings"

FIELDS = [
    {"fieldname": "enabled", "label": "Send the Machine Status email", "fieldtype": "Check", "default": "1"},
    {"fieldname": "recipients", "label": "Recipients", "fieldtype": "Small Text",
     "description": "Email IDs, one per line (or comma separated)"},
    {"fieldname": "column_break_1", "fieldtype": "Column Break"},
    {"fieldname": "send_morning", "label": "Send at 9:00 AM", "fieldtype": "Check", "default": "1"},
    {"fieldname": "send_evening", "label": "Send at 6:00 PM", "fieldtype": "Check", "default": "1"},
    {"fieldname": "last_sent_on", "label": "Last Sent On", "fieldtype": "Datetime", "read_only": 1},
]


def execute():
    if frappe.db.exists("DocType", DOCTYPE):
        doc = frappe.get_doc("DocType", DOCTYPE)
        existing = {f.fieldname for f in doc.fields}
        new = [f for f in FIELDS if f["fieldname"] not in existing]
        for f in new:
            doc.append("fields", f)
        if new:
            doc.save(ignore_permissions=True)
        return
    perms = [{"role": "System Manager", "read": 1, "write": 1, "create": 1}]
    perms += [{"role": r, "read": 1, "write": 1, "create": 1}
              for r in ("Knitting Supervisor", "Manufacturing Manager") if frappe.db.exists("Role", r)]
    frappe.get_doc({
        "doctype": "DocType", "name": DOCTYPE, "module": MODULE, "custom": 1,
        "issingle": 1, "track_changes": 1, "fields": FIELDS, "permissions": perms,
    }).insert(ignore_permissions=True)
    s = frappe.get_single(DOCTYPE)
    s.enabled, s.send_morning, s.send_evening = 1, 1, 1
    s.save(ignore_permissions=True)
