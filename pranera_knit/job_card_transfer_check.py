"""Job Card transfer check: only the items on the Job Card.

ERPNext v15.125.0 added JobCard.has_short_transferred_material(), called from
validate_transfer_qty() on Submit and on Start (add_time_log). It requires
every Work Order Item of the job card's operation to be transferred to WIP —
including items that are not on the Job Card at all.

Pranera's STENTER Work Orders carry finishing chemicals (e.g. CHEM00411
Silicone Softener, CHEM00296 Kopthione) under the STENTER operation, but the
Job Card lists only the fabric and the chemicals are never transferred
through it. Up to v15.124 ERPNext only compared transferred_qty with
for_quantity, so these job cards submitted fine (last: PO-JOB24028 on
8 Dec 2026). After the 8 Dec upgrade to v15.128.0 every such job card fails
with "Materials needs to be transferred to the work in progress warehouse
for the job card ..." (first seen on PO-JOB23985 / WO/26/13345).

This keeps ERPNext's per-item check for the items the Job Card does list and
skips Work Order items that are not on it — the pre-v15.125 behaviour for
those. The body below is ERPNext v15.128.0's method with that one filter
added; keep it in step if ERPNext changes the method.

Applied on import. hooks.py loads this module from before_request and
before_job (Start goes through a whitelisted call, not a doc_event) and from
a Job Card on_submit doc_event (bench console / execute), so the wrapper is
in place before ERPNext's check runs.
"""

import frappe
from frappe.utils import flt

from erpnext.manufacturing.doctype.job_card.job_card import JobCard

_current = getattr(JobCard, "has_short_transferred_material", None)
# On a module reload the class already holds our version: keep ERPNext's.
_original = getattr(_current, "_pranera_original", _current)


def _has_short_transferred_material(self):
    if not (self.work_order and flt(self.for_quantity)):
        return False

    wo_qty = flt(frappe.db.get_value("Work Order", self.work_order, "qty"))
    if not wo_qty:
        return False

    on_card = list({d.item_code for d in self.items if d.item_code})
    if not on_card:
        return False

    wo_items = frappe.get_all(
        "Work Order Item",
        filters={
            "parent": self.work_order,
            "parenttype": "Work Order",
            "operation": self.operation,
            # Pranera: only the items the Job Card lists (see module docstring).
            "item_code": ["in", on_card],
        },
        fields=["item_code", "required_qty"],
    )
    transferred = dict(
        frappe.get_all(
            "Job Card Item",
            filters={"parent": self.name, "parenttype": "Job Card"},
            fields=["item_code", "transferred_qty"],
            as_list=True,
        )
    )
    other_job_cards_qty = self.get_other_job_cards_qty()
    precision = self.precision("transferred_qty", "items")
    for row in wo_items:
        expected = self.get_required_qty(row, wo_qty, other_job_cards_qty)
        if flt(transferred.get(row.item_code), precision) < flt(expected, precision):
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
