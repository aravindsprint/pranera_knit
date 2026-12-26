"""
pranera_knit/patches/v1_34/outward_daily_limit_per_building.py

The Outward Request daily Kgs limit is now checked per From building and
includes that building's undelivered Kgs from earlier dates (rules in
pranera_knit/outward_request_approval.py).

  * Child DocType "Outward Request Building Limit" — building, daily_kgs_limit
  * New settings table "Building Limits", seeded with NAP 15,000 and
    JV_WAREHOUSE 5,000 (only while the table is empty).
  * "Daily Kgs Limit" stays as the limit for buildings not in the table.
"""
import frappe

from pranera_knit.patches.v1_5.add_outward_request import _ensure_doctype
from pranera_knit.patches.v1_21.outward_request_deadline_and_daily_limit import _place_after, _plain

SETTINGS = "Outward Request Settings"
BUILDING_LIMIT = "Outward Request Building Limit"
DEFAULT_BUILDING_LIMITS = (("NAP", 15000), ("JV_WAREHOUSE", 5000))

BUILDING_LIMIT_FIELDS = [
    {"fieldname": "building", "label": "From Building", "fieldtype": "Link", "options": "Building",
     "reqd": 1, "in_list_view": 1, "columns": 5},
    {"fieldname": "daily_kgs_limit", "label": "Daily Kgs Limit", "fieldtype": "Float",
     "in_list_view": 1, "columns": 5, "description": "0 = no limit"},
]

SETTINGS_FIELDS = [
    {"fieldname": "building_limits", "label": "Building Limits", "fieldtype": "Table",
     "options": BUILDING_LIMIT, "insert_after": "daily_kgs_limit",
     "description": "Daily Kgs limit of each From building. Fabric, collar and cuff together: the "
                    "building's Outward Requests for the same date, plus what it still has to "
                    "deliver from earlier dates. A request that goes over it needs approval. "
                    "Collar / cuff in Pcs count as Pcs × avg weight per piece (Work Order BOM, "
                    "else the defaults below)."},
]

DAILY_LIMIT_LABEL = "Daily Kgs Limit (other buildings)"
DAILY_LIMIT_DESCRIPTION = (
    "Used for each From building that isn't listed in Building Limits. 0 = no limit."
)


def execute():
    if not frappe.db.exists("DocType", SETTINGS):
        return
    _ensure_doctype(BUILDING_LIMIT, BUILDING_LIMIT_FIELDS, {"istable": 1, "editable_grid": 1})
    _ensure_doctype(SETTINGS, _plain(SETTINGS_FIELDS), {})
    _place_after(SETTINGS, SETTINGS_FIELDS)

    doc = frappe.get_doc("DocType", SETTINGS)
    for f in doc.fields:
        if f.fieldname == "daily_kgs_limit":
            f.label = DAILY_LIMIT_LABEL
            f.description = DAILY_LIMIT_DESCRIPTION
    doc.save(ignore_permissions=True)
    frappe.clear_cache(doctype=SETTINGS)

    settings = frappe.get_single(SETTINGS)
    if not settings.get("building_limits"):
        for building, limit in DEFAULT_BUILDING_LIMITS:
            if frappe.db.exists("Building", building):
                settings.append("building_limits", {"building": building, "daily_kgs_limit": limit})
        settings.save(ignore_permissions=True)
    frappe.clear_cache(doctype=SETTINGS)
