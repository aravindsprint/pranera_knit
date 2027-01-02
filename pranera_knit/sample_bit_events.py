"""
pranera_knit/sample_bit_events.py

Keeps the roll and the "Sample Bit Issue" record in step with the Material
Issue behind them (posted by api/sample_bit_issue.py).

Taking a bit lowers the roll's own weight / pcs by what was issued, so the
rolls of a batch still add up to its stock and a later pick of that roll
doesn't ask for more than is there:

  greige roll            Roll.roll_weight (and total_qty for Pcs rolls)
  already processed roll Roll.current_weight, through a "Cut" row in its
                         Process History — pranera_process recomputes the
                         current_* fields from the last history row, and the
                         knitted weight (roll_weight) must stay as it is

Cancelling the Stock Entry (app or Desk) puts it back. That is refused once
the roll has gone through another step, because that step was booked with the
reduced weight.
"""
import frappe
from frappe import _
from frappe.utils import flt

DOCTYPE = "Sample Bit Issue"
ISSUED, CANCELLED = "Issued", "Cancelled"


def is_processed(roll):
    return bool(roll.get("current_item") or roll.get("current_batch"))


def take_from_roll(roll, qty, weight, is_pcs, stock_entry):
    """Lower the roll by a bit that was just issued. `roll` is a dict of the
    roll's current values, read under a row lock."""
    if is_processed(roll):
        _add_cut_history(roll, weight, stock_entry)
        if is_pcs:
            frappe.db.set_value("Roll", roll.name, "total_qty", int(flt(roll.total_qty) - qty))
        return
    values = {"roll_weight": max(0.0, flt(flt(roll.roll_weight) - weight, 3))}
    if is_pcs:
        values["total_qty"] = int(flt(roll.total_qty) - qty)
    frappe.db.set_value("Roll", roll.name, values)


def _add_cut_history(roll, weight, stock_entry):
    from pranera_process.roll_tracking import add_history, recompute_current, save_roll

    doc = frappe.get_doc("Roll", roll.name)
    before = flt(doc.current_weight)
    after = flt(before - weight, 3)
    add_history(
        doc, custom_event="Cut", operation=doc.current_process,
        source_item=doc.current_item, target_item=doc.current_item,
        source_batch=doc.current_batch, target_batch=doc.current_batch,
        source_warehouse=doc.current_warehouse, target_warehouse=doc.current_warehouse,
        qty=after, custom_weight_before=before, custom_weight_after=after,
        custom_process_loss=0, custom_work_order=doc.current_work_order,
        custom_job_card=doc.current_job_card, custom_roll_status=doc.current_status,
        document_type="Stock Entry", document_name=stock_entry,
        remarks=_("Sample bit {0} kg issued").format(weight),
    )
    recompute_current(doc)
    save_roll(doc)


# ── Stock Entry hooks ─────────────────────────────────────────────────────

def _issue_for(stock_entry_doc):
    if stock_entry_doc.purpose != "Material Issue" or not frappe.db.table_exists(DOCTYPE):
        return None
    return frappe.db.get_value(
        DOCTYPE, {"stock_entry": stock_entry_doc.name, "status": ISSUED},
        ["name", "roll", "qty", "weight", "uom", "processed_roll"], as_dict=True)


def on_stock_entry_before_cancel(doc, method=None):
    bit = _issue_for(doc)
    if not bit:
        return
    if bit.processed_roll:
        last = frappe.get_all(
            "Roll Tracking Entries", filters={"parent": bit.roll, "parenttype": "Roll"},
            fields=["document_name"], order_by="idx desc", limit=1)
        moved_on = not last or last[0].document_name != doc.name
    else:
        meta = frappe.get_meta("Roll")
        fields = [f for f in ("current_item", "current_batch") if meta.has_field(f)]
        moved_on = bool(fields) and is_processed(
            frappe.db.get_value("Roll", bit.roll, fields, as_dict=True) or {})
    if moved_on:
        frappe.throw(
            _("Roll {0} has moved on since this sample bit was issued. Cancel the roll's later entries first.")
            .format(bit.roll), title=_("Roll has moved on"))


def on_stock_entry_cancel(doc, method=None):
    bit = _issue_for(doc)
    if not bit:
        return
    is_pcs = (bit.uom or "").strip().lower() == "pcs"
    roll = frappe.db.get_value("Roll", bit.roll, ["roll_weight", "total_qty"], as_dict=True, for_update=True)
    values = {"total_qty": int(flt(roll.total_qty) + flt(bit.qty))} if is_pcs else {}
    if bit.processed_roll:
        from pranera_process.roll_tracking import remove_history_for
        remove_history_for(bit.roll, doc.name)
    else:
        values["roll_weight"] = flt(flt(roll.roll_weight) + flt(bit.weight), 3)
    if values:
        frappe.db.set_value("Roll", bit.roll, values)
    frappe.db.set_value(DOCTYPE, bit.name, "status", CANCELLED)


# ── Production reports ────────────────────────────────────────────────────

def bits_taken(group_by, names):
    """{name: {weight, pcs}} taken as sample bits from greige rolls, per
    "roll" or "job_card". Reports of what was KNITTED add this back to
    Roll.roll_weight / total_qty."""
    column = {"roll": "r.name", "job_card": "r.job_card"}[group_by]
    if not names or not frappe.db.table_exists(DOCTYPE):
        return {}
    rows = frappe.db.sql(
        f"""
        SELECT {column} AS name, SUM(s.weight) AS weight,
               SUM(IF(LOWER(s.uom) = 'pcs', s.qty, 0)) AS pcs
        FROM `tabSample Bit Issue` s
        JOIN `tabRoll` r ON r.name = s.roll
        WHERE s.status = %(issued)s AND s.processed_roll = 0 AND {column} IN %(names)s
        GROUP BY {column}
        """,
        {"issued": ISSUED, "names": tuple(names)}, as_dict=True)
    return {d.name: d for d in rows}
