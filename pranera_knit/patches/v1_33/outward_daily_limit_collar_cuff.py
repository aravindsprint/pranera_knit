"""
pranera_knit/patches/v1_33/outward_daily_limit_collar_cuff.py

Outward Request daily Kgs limit now counts collar and cuff
(rules in pranera_knit/outward_request_approval.py):

  * New settings "Collar Avg Weight" (default 0.034) and "Cuff Avg Weight"
    (default 0.013), Kg per piece. Collar / cuff Pcs rows count as
    Pcs × avg weight — taken from the request's Work Order BOM where set,
    else these defaults.
  * "Daily Kgs Limit" description updated (collar / cuff are counted now).
"""
import frappe

from pranera_knit.patches.v1_5.add_outward_request import _ensure_doctype
from pranera_knit.patches.v1_21.outward_request_deadline_and_daily_limit import _place_after, _plain

SETTINGS = "Outward Request Settings"

SETTINGS_FIELDS = [
    {"fieldname": "collar_avg_weight", "label": "Collar Avg Weight", "fieldtype": "Float",
     "precision": "3", "default": "0.034", "insert_after": "daily_kgs_limit",
     "description": "Kg per piece, to count collar Pcs towards the daily Kgs limit when the "
                    "Work Order's BOM has no Collar Avg Weight."},
    {"fieldname": "cuff_avg_weight", "label": "Cuff Avg Weight", "fieldtype": "Float",
     "precision": "3", "default": "0.013", "insert_after": "collar_avg_weight",
     "description": "Kg per piece, to count cuff Pcs towards the daily Kgs limit when the "
                    "Work Order's BOM has no Cuff Avg Weight."},
]

DAILY_LIMIT_DESCRIPTION = (
    "Fabric Kgs on all Outward Requests for the same date together. A request that goes over it "
    "needs approval. Collar / cuff in Pcs count as Pcs × avg weight per piece (Work Order BOM, "
    "else the defaults below). 0 = no limit."
)


def execute():
    if not frappe.db.exists("DocType", SETTINGS):
        return
    _ensure_doctype(SETTINGS, _plain(SETTINGS_FIELDS), {})
    _place_after(SETTINGS, SETTINGS_FIELDS)

    doc = frappe.get_doc("DocType", SETTINGS)
    for f in doc.fields:
        if f.fieldname == "daily_kgs_limit" and f.description != DAILY_LIMIT_DESCRIPTION:
            f.description = DAILY_LIMIT_DESCRIPTION
            doc.save(ignore_permissions=True)
            break

    settings = frappe.get_single(SETTINGS)
    changed = False
    for f in SETTINGS_FIELDS:
        if not settings.get(f["fieldname"]):
            settings.set(f["fieldname"], float(f["default"]))
            changed = True
    if changed:
        settings.save(ignore_permissions=True)
    frappe.clear_cache(doctype=SETTINGS)
