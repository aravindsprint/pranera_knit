"""
pranera_knit/needle_capacity.py

Spare needle / sinker stock each knitting machine should keep.

For every row of a Machine Needle Setup (one needle track or the sinkers):

  spare_target = ceil(capacity × spare % / 100)
  required_qty = max(spare_target − current_stock, 0)

current_stock is what the floor counted for that machine (it is not the
ERP store balance — the same needle sits in one store for many machines).
The page sets these on save; the validate hook keeps them right when the
setup is edited in Desk too.
"""
import math

from frappe.utils import cint, flt

DEFAULT_SPARE_PERCENT = 10


def spare_target(capacity, spare_percent):
    return int(math.ceil(cint(capacity) * flt(spare_percent) / 100 - 1e-9))


def required_qty(capacity, spare_percent, current_stock):
    return max(spare_target(capacity, spare_percent) - int(math.floor(flt(current_stock))), 0)


def compute(doc, method=None):
    """doc_events validate for Machine Needle Setup."""
    if doc.spare_percent in (None, ""):
        doc.spare_percent = DEFAULT_SPARE_PERCENT
    total = 0
    for row in doc.get("items") or []:
        if row.section == "Sinker":
            row.track = 0
        row.spare_target = spare_target(row.capacity, doc.spare_percent)
        row.required_qty = required_qty(row.capacity, doc.spare_percent, row.current_stock)
        total += row.required_qty
    doc.total_required = total
