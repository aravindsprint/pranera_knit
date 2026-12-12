"""Job Card transfer check: the Job Card's own items and quantities.

ERPNext v15.125.0 added JobCard.has_short_transferred_material(), called from
validate_transfer_qty() on Submit and on Start (add_time_log). It requires
every Work Order Item of the operation to be transferred to WIP in its full
Work Order share (Work Order required_qty x For Quantity / Work Order qty).
Up to v15.124 ERPNext only compared transferred_qty with for_quantity.

That breaks two Pranera cases (the site went from <= v15.124 to v15.128.0
on 8 Dec 2026):

1. Work Order items that are not on the Job Card. STENTER Work Orders carry
   finishing chemicals (e.g. CHEM00411 Silicone Softener, CHEM00296
   Kopthione) that are never transferred through the Job Card, e.g.
   PO-JOB23985 / WO/26/13345.
2. Job Card quantities that differ from the Work Order. Collar / cuff rows
   come from the BOM ratio (451.14 kg x 4 = 1804.56 collars on
   WO/26/12346), while the Job Card carries the real lot in whole pieces
   (1760 collars, 3520 cuffs on PO-JOB23885). The lot is fully
   transferred, but ERPNext compares it with the Work Order's 1804.56.

So the Job Card is taken as the source of truth: an item is short when the
Job Card row's transferred_qty is below that row's own required_qty. Work
Order items not on the Job Card are not checked (pre-v15.125 behaviour).
Header transferred_qty < for_quantity is still checked by ERPNext's
validate_transfer_qty() itself.

Applied on import. hooks.py loads this module from before_request and
before_job (Start goes through a whitelisted call, not a doc_event) and from
a Job Card on_submit doc_event (bench console / execute), so the method is in
place before ERPNext's check runs.
"""

import frappe
from frappe.utils import cint, flt

from erpnext.manufacturing.doctype.job_card.job_card import JobCard

_current = getattr(JobCard, "has_short_transferred_material", None)
# On a module reload the class already holds our version: keep ERPNext's.
_original = getattr(_current, "_pranera_original", _current)


def _has_short_transferred_material(self):
    # Read from the database, as ERPNext's method does: Material Transfer
    # entries update Job Card Item.transferred_qty there, and the form being
    # submitted may predate them.
    rows = frappe.get_all(
        "Job Card Item",
        filters={"parent": self.name, "parenttype": "Job Card"},
        fields=["required_qty", "transferred_qty"],
    )
    # Compare at the precision stock actually moves at. Job Card Item
    # transferred_qty shows 4 decimals here (Property Setter) and dye-chart
    # required_qty carries up to 7 (4.223488), but Stock Entry Detail qty is
    # 3 decimals, so a full transfer is 4.223 and never reaches 4.2235
    # (PO-JOB24085). Never compare finer than the stock entry can record.
    precision = min(
        cint(self.precision("transferred_qty", "items")) or 9,
        cint(frappe.get_precision("Stock Entry Detail", "qty")) or 9,
    )
    for row in rows:
        if flt(row.transferred_qty, precision) < flt(row.required_qty, precision):
            return True
    return False


_has_short_transferred_material._pranera_original = _original


def _apply():
    # ERPNext before v15.125 has no such method: nothing to patch.
    if _original is None:
        return
    JobCard.has_short_transferred_material = _has_short_transferred_material


_apply()


def load(*args, **kwargs):
    """before_request / before_job / Job Card on_submit hook. No work of its
    own: importing this module installs the method above."""
    return None
