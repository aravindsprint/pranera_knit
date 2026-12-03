"""
pranera_knit/patches/v1_30/add_outward_request_batch.py

Outward Request — a third source next to Work Order and Purchase Order:

  * Outward Request.batch (Link Batch, "Batch") right after Purchase Order.
    Items are that batch's free stock in the From building, one row per
    warehouse (api/outward_request.py → _items_from_batch), and a Roll Pick
    Assignment raised from it is a "From Batch" pick restricted to that
    batch (same as the Create Pick Order page's "From Batch").
  * "batch" is added to the DocType's search_fields.

Exactly one of work_order / purchase_order / batch is set on a request
(outward_request_events.validate_outward_request).
"""
import frappe

FIELD = {
    "fieldname": "batch", "label": "Batch", "fieldtype": "Link", "options": "Batch",
    "in_standard_filter": 1,
    "description": "Items are this batch's free stock in the From building's warehouses; "
                   "the Roll Pick Assignment is a 'From Batch' pick of this batch only",
}
AFTER = "purchase_order"


def execute():
    if not frappe.db.exists("DocType", "Outward Request"):
        return
    doc = frappe.get_doc("DocType", "Outward Request")
    changed = False

    if not any(f.fieldname == FIELD["fieldname"] for f in doc.fields):
        fields = list(doc.fields)
        pos = next((i + 1 for i, f in enumerate(fields) if f.fieldname == AFTER), len(fields))
        doc.fields = []
        for f in fields[:pos]:
            doc.append("fields", f)
        doc.append("fields", FIELD)
        for f in fields[pos:]:
            doc.append("fields", f)
        for i, f in enumerate(doc.fields, start=1):
            f.idx = i
        changed = True

    search = [s.strip() for s in (doc.search_fields or "").split(",") if s.strip()]
    if "batch" not in search:
        doc.search_fields = ",".join(search + ["batch"])
        changed = True

    if changed:
        doc.save(ignore_permissions=True)

    if frappe.db.has_column("Outward Request", "batch"):
        frappe.db.add_index("Outward Request", ["batch"])
