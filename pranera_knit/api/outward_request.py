"""
pranera_knit/api/outward_request.py
Whitelisted methods behind the knit-app "Outward Request" page.

Item fetching (get_outward_request_items):

  Purchase Order → every SUBMITTED, non-return Subcontracting Receipt that
  has a row against this PO (Subcontracting Receipt Item.purchase_order),
  then each receipt's "Raw Materials Supplied" table (Subcontracting
  Receipt Supplied Item):
      item_code ← rm_item_code
      stock_uom ← stock_uom
      qty       ← consumed_qty (required_qty if consumed is empty)
      batch     ← batch_no — but on this site batch_no is normally blank
                  and the real batch lives in the row's Serial and Batch
                  Bundle, so the bundle's entries are used whenever one is
                  set (one output row per bundle batch, qty = |entry qty|).
  A PO can have several receipts, and one receipt repeats the same raw
  material once per finished item, so rows are merged on
  (item_code, batch, stock_uom) — in first-seen order.

  If the PO has no submitted Subcontracting Receipt yet (e.g. the PO itself
  is still a Draft), items come from the BOM of each PO row's finished
  good instead — the "Raw Materials" table (BOM Item, parentfield items):
      BOM       ← active Subcontracting BOM for the fg_item (its
                  finished_good_bom), else the PO row's bom, else the
                  fg_item's default active BOM
      item_code ← item_code,  stock_uom ← stock_uom
      qty       ← stock_qty / BOM quantity × PO row fg_item_qty
      batch     ← blank (picked by the user)
  Draft and submitted POs are both accepted; cancelled ones are refused.

  Work Order → its "Required Items" table (Work Order Item):
      item_code, stock_uom, qty ← required_qty. Work Order Item has no
      batch, so batch is left blank for the user to fill if needed.
      Only ONE Outward Request per Work Order: fetching a Work Order that
      already has one returns `existing_request` (and no items), and the
      save is refused (outward_request_events.validate_one_request_per_work_order).

  Batch → the batch's own stock in the From building (_items_from_batch):
      one row per warehouse holding it, qty ← that warehouse's FREE qty
      (stock − what other open requests reserve there), batch + warehouse
      pre-filled, item_code / stock_uom from the Batch. Every row must stay
      that batch (outward_request_events._validate_batch_rows); qty can be
      lowered or a warehouse row removed to send only part of it. The Roll
      Pick Assignment raised from it is a "From Batch" pick of that batch.

From / warehouse / reservations:

  Each request has a From building (from_building, defaults to
  DEFAULT_FROM_BUILDING) next to To, and each row a warehouse next to its
  batch. The batch dropdown (search_batch_stock) lists one option per
  (batch, warehouse) with stock, limited to the From building's warehouses,
  showing:
      stock_qty      Stock Ledger balance of that batch in that warehouse
      reserved_qty   qty other, not-yet-Completed Outward Requests hold on
                     the same batch + warehouse (reservations[] says which
                     request / Work Order / PO)
      available_qty  stock_qty − reserved_qty
  A request stops reserving once Completed (its Stock Entry has moved the
  stock). Rows saved without a warehouse (older requests) are reported per
  batch as unallocated_qty.

Status tracking for saved requests lives in outward_request_events.py.
"""
import frappe
from frappe import _
from frappe.utils import flt

from pranera_knit import outward_request_approval as approval
from pranera_knit import outward_request_progress as progress_mod
from pranera_knit.outward_request_events import (
    existing_request_for_work_order, is_allowed_warehouse, work_order_required_qty,
)
from pranera_knit.vehicle_gate_entry_events import vehicles_for_outward_requests

# From building pre-filled on every new request from this page.
DEFAULT_FROM_BUILDING = "NAP"

QTY_EPSILON = 0.001
BATCH_OPTION_LIMIT = 60

LIST_FIELDS = [
    "name", "date", "from_building", "to_building", "work_order", "purchase_order", "batch",
    "created_by", "created_on", "status", "request_status", "modified",
    "same_day_approval",
]


# ── Fetch items ───────────────────────────────────────────────────────────

@frappe.whitelist()
def get_outward_request_items(work_order=None, purchase_order=None, from_building=None, name=None,
                              batch=None):
    if sum(1 for v in (work_order, purchase_order, batch) if v) != 1:
        frappe.throw(_("Pass exactly one of Work Order, Purchase Order or Batch"))

    if batch:
        # Rows already carry batch + warehouse + stock info.
        return _items_from_batch(batch, from_building, exclude_request=name)
    if work_order:
        existing = existing_request_for_work_order(work_order, exclude=name)
        if existing:
            return {"source": "Work Order", "receipts": [], "items": [],
                    "existing_request": existing}
        res = _items_from_work_order(work_order)
        res["required_qty_by_item"] = work_order_required_qty(work_order)
    else:
        res = _items_from_purchase_order(purchase_order)

    _fill_single_warehouse(res["items"], from_building)
    _attach_stock_info(res["items"], exclude_request=name)
    return res


def _items_from_purchase_order(purchase_order):
    po_status = frappe.db.get_value("Purchase Order", purchase_order, "docstatus")
    if po_status is None:
        frappe.throw(_("Purchase Order {0} not found").format(purchase_order))
    if po_status == 2:
        frappe.throw(_("Purchase Order {0} is cancelled").format(purchase_order))

    receipt_names = frappe.get_all(
        "Subcontracting Receipt Item",
        filters={"purchase_order": purchase_order, "docstatus": 1},
        pluck="parent", distinct=True,
    )
    receipts = frappe.get_all(
        "Subcontracting Receipt",
        filters={"name": ["in", receipt_names or [""]], "docstatus": 1, "is_return": 0},
        pluck="name", order_by="posting_date asc, creation asc",
    )
    if not receipts:
        return _items_from_po_bom(purchase_order)

    supplied = frappe.get_all(
        "Subcontracting Receipt Supplied Item",
        filters={"parenttype": "Subcontracting Receipt", "parent": ["in", receipts]},
        fields=["parent", "idx", "rm_item_code", "batch_no", "serial_and_batch_bundle",
                "consumed_qty", "required_qty", "stock_uom"],
    )
    order = {name: i for i, name in enumerate(receipts)}
    supplied.sort(key=lambda r: (order[r.parent], r.idx))

    bundle_names = [r.serial_and_batch_bundle for r in supplied if r.serial_and_batch_bundle]
    bundle_entries = {}
    if bundle_names:
        for e in frappe.get_all(
            "Serial and Batch Entry",
            filters={"parent": ["in", bundle_names]},
            fields=["parent", "batch_no", "qty"], order_by="idx asc",
        ):
            if e.batch_no:
                bundle_entries.setdefault(e.parent, []).append(e)

    merged = {}
    for r in supplied:
        entries = bundle_entries.get(r.serial_and_batch_bundle)
        if entries:
            parts = [(e.batch_no, abs(flt(e.qty))) for e in entries]
        else:
            parts = [(r.batch_no or "", flt(r.consumed_qty) or flt(r.required_qty))]
        for batch, qty in parts:
            _merge(merged, r.rm_item_code, batch, r.stock_uom, qty)

    return {"source": "Purchase Order", "receipts": receipts, "items": _rows(merged)}


def _subcontract_bom(fg_item, row_bom=None):
    """BOM whose Raw Materials feed `fg_item`: the active Subcontracting
    BOM's finished_good_bom, else the PO row's bom, else the item's
    default active BOM."""
    bom = frappe.db.get_value(
        "Subcontracting BOM", {"finished_good": fg_item, "is_active": 1}, "finished_good_bom"
    )
    if bom:
        return bom
    if row_bom:
        return row_bom
    return (
        frappe.db.get_value("BOM", {"item": fg_item, "is_active": 1, "is_default": 1, "docstatus": 1}, "name")
        or frappe.db.get_value("BOM", {"item": fg_item, "is_active": 1, "docstatus": 1}, "name",
                               order_by="creation desc")
    )


def _items_from_po_bom(purchase_order):
    """No submitted Subcontracting Receipt yet: raw materials from the BOM
    of each PO row's finished good, scaled to the row's fg_item_qty."""
    po_rows = frappe.get_all(
        "Purchase Order Item",
        filters={"parenttype": "Purchase Order", "parent": purchase_order},
        fields=["item_code", "fg_item", "fg_item_qty", "qty", "bom"],
        order_by="idx asc",
    )
    merged, boms, missing = {}, [], []
    for row in po_rows:
        fg_item = row.fg_item
        if not fg_item:
            continue
        bom = _subcontract_bom(fg_item, row.bom)
        if not bom:
            missing.append(fg_item)
            continue
        if bom not in boms:
            boms.append(bom)
        bom_qty = flt(frappe.db.get_value("BOM", bom, "quantity")) or 1
        fg_qty = flt(row.fg_item_qty) or flt(row.qty)
        for bi in frappe.get_all(
            "BOM Item",
            filters={"parenttype": "BOM", "parent": bom, "parentfield": "items"},
            fields=["item_code", "stock_qty", "qty", "stock_uom"],
            order_by="idx asc",
        ):
            per_unit = flt(bi.stock_qty) or flt(bi.qty)
            _merge(merged, bi.item_code, "", bi.stock_uom, per_unit / bom_qty * fg_qty)

    if not boms:
        if missing:
            frappe.throw(_("No active BOM found for finished good(s) {0} on Purchase Order {1}")
                         .format(", ".join(missing), purchase_order))
        frappe.throw(_("Purchase Order {0} has no Subcontracting Receipt and no finished good "
                       "to take a BOM from").format(purchase_order))

    return {"source": "Purchase Order", "receipts": boms, "boms": boms, "items": _rows(merged)}


def _items_from_work_order(work_order):
    wo = frappe.db.get_value("Work Order", work_order, ["name", "docstatus"], as_dict=True)
    if not wo:
        frappe.throw(_("Work Order {0} not found").format(work_order))
    if wo.docstatus == 2:
        frappe.throw(_("Work Order {0} is cancelled").format(work_order))

    required = frappe.get_all(
        "Work Order Item",
        filters={"parenttype": "Work Order", "parent": work_order},
        fields=["item_code", "stock_uom", "required_qty"],
        order_by="idx asc",
    )
    if not required:
        frappe.throw(_("Work Order {0} has no Required Items").format(work_order))

    merged = {}
    for r in required:
        _merge(merged, r.item_code, "", r.stock_uom, flt(r.required_qty))
    return {"source": "Work Order", "receipts": [], "items": _rows(merged)}


def _items_from_batch(batch, from_building=None, exclude_request=None):
    """One row per warehouse of the From building holding this batch, qty =
    its free qty there (stock − other open requests' reservations). Fully
    reserved warehouses are left out."""
    b = frappe.db.get_value("Batch", batch, ["name", "item", "stock_uom", "disabled"], as_dict=True)
    if not b:
        frappe.throw(_("Batch {0} not found").format(batch))
    if b.disabled:
        frappe.throw(_("Batch {0} is disabled").format(batch))
    stock_uom = b.stock_uom or frappe.db.get_value("Item", b.item, "stock_uom") or ""

    balances = [
        x for x in _batch_balances([batch], from_building=from_building)
        if is_allowed_warehouse(x.warehouse, from_building)
    ]
    reservations = _reservations([batch], exclude_request).get(batch, [])
    rows = []
    for x in sorted(balances, key=lambda x: -x.qty):
        info = _stock_info(batch, x.warehouse, x.qty, reservations)
        if info["available_qty"] <= QTY_EPSILON:
            continue
        rows.append({
            "item_code": b.item, "batch": batch, "warehouse": x.warehouse,
            "building": x.building, "stock_uom": stock_uom,
            "qty": info["available_qty"], "stock_info": info,
        })
    if not rows:
        where = _("in {0}'s warehouses").format(from_building) if from_building else _("in NAP warehouses")
        if balances:
            frappe.throw(_("Batch {0}'s stock {1} is already fully reserved by other Outward Requests")
                         .format(batch, where))
        frappe.throw(_("Batch {0} has no stock {1}").format(batch, where))
    return {"source": "Batch", "receipts": [], "items": rows}


def _merge(merged, item_code, batch, stock_uom, qty):
    key = (item_code, batch or "", stock_uom or "")
    if key in merged:
        merged[key]["qty"] += qty
    else:
        merged[key] = {"item_code": item_code, "batch": batch or "", "warehouse": "", "stock_uom": stock_uom or "", "qty": qty}


def _rows(merged):
    rows = []
    for r in merged.values():
        r["qty"] = round(r["qty"], 3)
        if r["qty"] > 0:
            rows.append(r)
    return rows


# ── Stock + reservations ──────────────────────────────────────────────────

def _fill_single_warehouse(rows, from_building):
    """PO rows arrive with a batch but no warehouse. When that batch has
    stock in exactly one warehouse (of the From building, if set), fill it
    in; otherwise the user picks one from the dropdown."""
    batched = [r for r in rows if r.get("batch") and not r.get("warehouse")]
    if not batched:
        return
    balances = _batch_balances([r["batch"] for r in batched], from_building=from_building)
    by_batch = {}
    for b in balances:
        if is_allowed_warehouse(b.warehouse, from_building):
            by_batch.setdefault(b.batch, []).append(b.warehouse)
    for r in batched:
        whs = by_batch.get(r["batch"], [])
        if len(whs) == 1:
            r["warehouse"] = whs[0]


def _batch_balances(batches, from_building=None):
    """Positive Stock Ledger balances per (batch, warehouse) for these
    batches — the batch read from each entry's Serial and Batch Bundle, or
    the legacy batch_no column (same numbers as the Stock page). Driven by
    batch (indexed on both tables), which is ~70x faster than scanning a
    high-volume item's whole ledger."""
    batches = tuple({b for b in batches or [] if b})
    if not batches:
        return []
    rows = frappe.db.sql(
        """
        SELECT batch, warehouse, SUM(qty) AS qty FROM (
            SELECT sbe.batch_no AS batch, sle.warehouse, sbe.qty
            FROM `tabSerial and Batch Entry` sbe
            JOIN `tabStock Ledger Entry` sle
              ON sle.serial_and_batch_bundle = sbe.parent AND sle.is_cancelled = 0
            WHERE sbe.batch_no IN %(batches)s
            UNION ALL
            SELECT sle.batch_no, sle.warehouse, sle.actual_qty
            FROM `tabStock Ledger Entry` sle
            WHERE sle.batch_no IN %(batches)s AND sle.is_cancelled = 0
              AND IFNULL(sle.serial_and_batch_bundle, '') = ''
        ) x
        GROUP BY batch, warehouse
        HAVING qty > %(eps)s
        """,
        {"batches": batches, "eps": QTY_EPSILON}, as_dict=True,
    )
    if not rows:
        return []
    buildings = dict(frappe.get_all(
        "Warehouse", filters={"name": ["in", list({r.warehouse for r in rows})]},
        fields=["name", "building"], as_list=True,
    ))
    out = []
    for r in rows:
        r.building = buildings.get(r.warehouse) or ""
        if from_building and r.building != from_building:
            continue
        r.qty = round(flt(r.qty), 3)
        out.append(r)
    return out


def _reservations(batches, exclude_request=None):
    """Outward Request rows on these batches whose request isn't Completed
    yet (and isn't the one being edited), keyed by batch."""
    if not batches:
        return {}
    rows = frappe.db.sql(
        f"""
        SELECT i.batch, IFNULL(i.warehouse, '') AS warehouse,
               i.qty, i.stock_uom, o.name AS outward_request, o.work_order,
               o.purchase_order, o.batch AS request_batch, o.request_status,
               o.to_building, o.date
        FROM `tabOutward Request Item` i
        JOIN `tabOutward Request` o ON o.name = i.parent
        WHERE i.parenttype = 'Outward Request'
          AND i.batch IN %(batches)s
          AND IFNULL(o.request_status, 'Pending') != 'Completed'
          AND o.name != %(exclude)s
        ORDER BY o.creation ASC
        """,
        {"batches": tuple(set(batches)), "exclude": exclude_request or ""},
        as_dict=True,
    )
    by_batch = {}
    for r in rows:
        r.qty = round(flt(r.qty), 3)
        by_batch.setdefault(r.batch, []).append(r)
    return by_batch


def _stock_info(batch, warehouse, stock_qty, reservations):
    """Numbers shown for one (batch, warehouse): reservations on the same
    warehouse are subtracted; ones with no warehouse are reported apart."""
    mine = [r for r in reservations if r.warehouse == warehouse]
    unallocated = [r for r in reservations if not r.warehouse]
    reserved = round(sum(r.qty for r in mine), 3)
    return {
        "stock_qty": round(flt(stock_qty), 3),
        "reserved_qty": reserved,
        "available_qty": round(flt(stock_qty) - reserved, 3),
        "unallocated_qty": round(sum(r.qty for r in unallocated), 3),
        "reservations": [_reservation_dict(r) for r in mine],
        "unallocated_reservations": [_reservation_dict(r) for r in unallocated],
    }


def _reservation_dict(r):
    return {
        "outward_request": r.outward_request, "work_order": r.work_order or "",
        "purchase_order": r.purchase_order or "", "request_batch": r.request_batch or "",
        "qty": r.qty,
        "request_status": r.request_status or "Pending", "to_building": r.to_building or "",
        "date": r.date,
    }


def _attach_stock_info(rows, exclude_request=None):
    """rows[i]["stock_info"] for every row that has a batch + warehouse."""
    keyed = [r for r in rows if r.get("batch") and r.get("warehouse")]
    if not keyed:
        return rows
    batches = [r["batch"] for r in keyed]
    stock = {(b.batch, b.warehouse): b.qty for b in _batch_balances(batches)}
    reservations = _reservations(batches, exclude_request)
    buildings = dict(frappe.get_all(
        "Warehouse", filters={"name": ["in", list({r["warehouse"] for r in keyed})]},
        fields=["name", "building"], as_list=True,
    ))
    for r in keyed:
        r["building"] = buildings.get(r["warehouse"]) or ""
        r["stock_info"] = _stock_info(
            r["batch"], r["warehouse"], stock.get((r["batch"], r["warehouse"]), 0),
            reservations.get(r["batch"], []),
        )
    return rows


# ── Create / update / read ────────────────────────────────────────────────

@frappe.whitelist()
def save_outward_request(date=None, to_building=None, work_order=None, purchase_order=None,
                         items=None, name=None, from_building=None, batch=None):
    """Create (no name) or update (name, only while Pending) a request.
    validate_outward_request in outward_request_events.py enforces the
    rules either way, so this stays a thin wrapper."""
    items = frappe.parse_json(items) if isinstance(items, str) else (items or [])
    for i, r in enumerate(items, start=1):
        if r.get("batch") and not r.get("warehouse"):
            frappe.throw(_("Row {0}: pick the batch from the list so its warehouse is set too")
                         .format(i))

    doc = frappe.get_doc("Outward Request", name) if name else frappe.new_doc("Outward Request")
    # No date given: tomorrow before the cut-off time, the day after from it onwards.
    doc.date = date or (doc.date if name else approval.default_request_date())
    doc.from_building = from_building or doc.get("from_building") or DEFAULT_FROM_BUILDING
    doc.to_building = to_building
    doc.work_order = work_order or None
    doc.purchase_order = purchase_order or None
    doc.batch = batch or None
    doc.set("items", [])
    for r in items:
        doc.append("items", {
            "item_code": r.get("item_code"),
            "batch": r.get("batch") or None,
            "warehouse": r.get("warehouse") or None,
            "qty": flt(r.get("qty")),
            "stock_uom": r.get("stock_uom") or None,
        })
    doc.save()
    frappe.db.commit()
    return get_outward_request(doc.name)


@frappe.whitelist()
def get_outward_request(name):
    doc = frappe.get_doc("Outward Request", name)
    doc.check_permission("read")
    out = doc.as_dict()
    out["items"] = _attach_stock_info([
        {"item_code": r.item_code, "batch": r.batch or "", "warehouse": r.get("warehouse") or "",
         "qty": r.qty, "stock_uom": r.stock_uom or ""}
        for r in doc.items
    ], exclude_request=name)
    out["created_by_name"] = frappe.utils.get_fullname(doc.created_by) if doc.created_by else ""
    out["roll_pick_assignments"] = frappe.get_all(
        "Roll Pick Assignment",
        filters={"outward_request": name, "docstatus": ["<", 2]},
        fields=["name", "status", "assigned_to", "docstatus"],
        order_by="creation asc",
    )
    out["vehicle_gate_entries"] = vehicles_for_outward_requests([name]).get(name, [])
    out["approved_by_name"] = frappe.utils.get_fullname(doc.approved_by) if doc.get("approved_by") else ""
    out["can_approve"] = doc.get("same_day_approval") == approval.PENDING and approval.is_approver()
    out["progress"] = progress_mod.progress([name]).get(name) or {"by_uom": [], "lines": []}
    names = {ln["item_code"] for ln in out["progress"]["lines"] if ln.get("item_code")}
    item_names = dict(frappe.get_all("Item", filters={"name": ["in", list(names) or [""]]},
                                     fields=["name", "item_name"], as_list=True))
    for ln in out["progress"]["lines"]:
        ln["item_name"] = (item_names.get(ln["item_code"]) or "").strip()
    out["age_days"] = progress_mod.age_days(doc.date, doc.request_status)
    out["required_qty_by_item"] = work_order_required_qty(doc.work_order) if doc.work_order else {}
    return out


@frappe.whitelist()
def get_outward_request_config():
    """Date rules for the form, from the server clock (not the phone's):
    today, the default date for a new request, the deadline time (on the
    day before the request date), and whether the user is an approver. The
    daily Kgs limit depends on the From building: see get_day_kgs."""
    settings = approval.get_settings()
    now = frappe.utils.now_datetime()
    return {
        "now": now,
        "today": now.date(),
        "default_date": approval.default_request_date(now, settings),
        "cutoff_time": settings.cutoff.strftime("%H:%M"),
        "cutoff_label": approval.fmt_cutoff(settings),
        "after_cutoff": approval.is_after_cutoff(now, settings),
        "require_approval": settings.require_approval,
        "default_from_building": DEFAULT_FROM_BUILDING,
        "is_approver": approval.is_approver(settings=settings),
        "approvers": [
            {"user": u, "full_name": frappe.utils.get_fullname(u)} for u in settings.approvers
        ],
    }


@frappe.whitelist()
def get_day_kgs(date, name=None, from_building=None):
    """Counted Kgs of the From building's other requests against the daily
    limit for `date` (for the form's hint): booked = day (requested for that
    date) + pending (still to deliver from earlier dates)."""
    from_building = from_building or DEFAULT_FROM_BUILDING
    limit = approval.daily_limit(from_building)
    if not date:
        return {"booked": 0, "day": 0, "pending": 0, "limit": limit}
    b = approval.kgs_booked(date, exclude=name, from_building=from_building)
    return {"booked": b.total, "day": b.day, "pending": b.pending, "limit": limit}


@frappe.whitelist()
def get_kgs_factors(item_codes, work_order=None):
    """{item_code: Kg per piece} for the collar / cuff Pcs items in
    item_codes — the form multiplies those rows by it for the daily-limit
    hint, matching what the server counts (approval.counted_kgs)."""
    if isinstance(item_codes, str):
        item_codes = frappe.parse_json(item_codes)
    return approval.kgs_factors(item_codes or [], work_order or None)


@frappe.whitelist()
def approve_same_day(name, remarks=None):
    approval.decide(name, approve=True, remarks=remarks)
    return get_outward_request(name)


@frappe.whitelist()
def reject_same_day(name, remarks=None):
    approval.decide(name, approve=False, remarks=remarks)
    return get_outward_request(name)


LIST_VIEWS = ("total", "pending", "completed")


def _base_filters(from_building=None, to_building=None):
    filters = []
    if from_building:
        filters.append(["from_building", "=", from_building])
    if to_building:
        filters.append(["to_building", "=", to_building])
    return filters


def _txt_or_filters(txt):
    if not txt:
        return None
    like = f"%{txt}%"
    return [[f, "like", like] for f in
            ("name", "to_building", "from_building", "work_order", "purchase_order", "batch")]


def _list_filters(from_building=None, to_building=None, view=None, stage=None, overdue=None,
                  same_day_approval=None, request_status=None):
    """view: total (everything) | pending (not completed, not rejected) |
    completed; stage / overdue / same_day_approval narrow it further."""
    filters = _base_filters(from_building, to_building)
    if view == "pending" or frappe.utils.cint(overdue):
        filters.append(["request_status", "!=", "Completed"])
        filters.append(["same_day_approval", "!=", "Rejected"])
    elif view == "completed":
        filters.append(["request_status", "=", "Completed"])
    if request_status:
        filters.append(["request_status", "=", request_status])
    if same_day_approval:
        filters.append(["same_day_approval", "=", same_day_approval])
    if stage in progress_mod.STAGES:
        values = [v for v in progress_mod.STAGES[stage][1] if v]
        filters.append(["status", "in", values] if values else ["status", "is", "not set"])
    if frappe.utils.cint(overdue):
        filters.append(["date", "<=", progress_mod.overdue_before()])
    return filters


@frappe.whitelist()
def list_outward_requests(request_status=None, txt=None, limit=50, same_day_approval=None,
                          stage=None, overdue=None, from_building=None, to_building=None,
                          view=None):
    """from_building / to_building: exact building; view: total | pending |
    completed; stage: not_assigned | assigned | picked | completed (Outward
    Request status); overdue=1: not completed and dated over 2 days ago.
    Each row carries its requested / picked / sent / pending quantities."""
    rows = frappe.get_list(
        "Outward Request",
        filters=_list_filters(from_building, to_building, view, stage, overdue,
                              same_day_approval, request_status),
        or_filters=_txt_or_filters(txt),
        fields=LIST_FIELDS, order_by="creation desc", limit_page_length=int(limit or 50),
    )
    names = {r.created_by for r in rows if r.created_by}
    full_names = {
        u.name: u.full_name
        for u in frappe.get_all("User", filters={"name": ["in", list(names) or [""]]},
                                fields=["name", "full_name"])
    }
    vehicles = vehicles_for_outward_requests([r.name for r in rows])
    qty = progress_mod.progress([r.name for r in rows])
    for r in rows:
        r["created_by_name"] = full_names.get(r.created_by, r.created_by)
        r["vehicle_nos"] = [v.vehicle_no for v in vehicles.get(r.name, [])]
        r["progress"] = (qty.get(r.name) or {}).get("by_uom", [])
        r["age_days"] = progress_mod.age_days(r.date, r.request_status)
    return rows


@frappe.whitelist()
def get_outward_summary(from_building=None, to_building=None, view=None, stage=None,
                        overdue=None, same_day_approval=None, txt=None):
    """Quantity cards and chip counts for the list, under the same filters.

    Chip counts use From / To / search only, so each chip shows what it would
    list. The quantity cards cover every request the list's full filter
    matches (not just the first page): requested qty for Total, pending
    (requested − sent) for Pending, sent qty for Completed."""
    view = view if view in LIST_VIEWS else "pending"
    or_filters = _txt_or_filters(txt)
    base = frappe.get_list(
        "Outward Request", filters=_base_filters(from_building, to_building),
        or_filters=or_filters, fields=["name", "date", "status", "request_status", "same_day_approval"],
        limit_page_length=0,
    )
    matching = frappe.get_list(
        "Outward Request",
        filters=_list_filters(from_building, to_building, view, stage, overdue, same_day_approval),
        or_filters=or_filters, pluck="name", limit_page_length=0,
    )
    s = progress_mod.summary_for(base, matching, view)
    s["view"] = view
    return s


# ── Lookups for the form ──────────────────────────────────────────────────

@frappe.whitelist()
def get_buildings():
    return frappe.get_all(
        "Building", filters={"disabled": 0},
        fields=["name", "building_name", "building_code", "city"],
        order_by="building_name asc", limit_page_length=0,
    )


@frappe.whitelist()
def search_work_orders(txt=None):
    """Submitted Work Orders, each with the Outward Request it already has
    (if any) so the page can say so before fetching."""
    filters = {"docstatus": 1}
    if txt:
        filters["name"] = ["like", f"%{txt}%"]
    rows = frappe.get_all(
        "Work Order", filters=filters,
        fields=["name", "production_item", "status"], limit=30, order_by="modified desc",
    )
    if rows:
        taken = {}
        for r in frappe.get_all(
            "Outward Request",
            filters={"work_order": ["in", [w.name for w in rows]]},
            fields=["name", "work_order"], order_by="creation asc",
        ):
            taken.setdefault(r.work_order, r.name)
        for w in rows:
            w["outward_request"] = taken.get(w.name, "")
    return rows




@frappe.whitelist()
def search_purchase_orders(txt=None):
    """Only subcontracted POs — those are the only ones that can have a
    Subcontracting Receipt to fetch Raw Materials Supplied from."""
    filters = {"docstatus": 1, "is_subcontracted": 1}
    if txt:
        filters["name"] = ["like", f"%{txt}%"]
    return frappe.get_all(
        "Purchase Order", filters=filters,
        fields=["name", "supplier_name", "status"],
        limit=30, order_by="modified desc",
    )


@frappe.whitelist()
def search_batches_for_outward(txt=None, from_building=None):
    """Source picker for a "Batch" request: enabled batches with stock
    (Batch.batch_qty, ERPNext's running total), each with its item and the
    qty sitting in the From building's warehouses — batches with none there
    are left out, since the request couldn't take anything from them."""
    frappe.has_permission("Batch", "read", throw=True)
    conditions, values = ["b.disabled = 0", "b.batch_qty > %(eps)s"], {"eps": QTY_EPSILON}
    if txt:
        conditions.append("(b.name LIKE %(txt)s OR b.item LIKE %(txt)s)")
        values["txt"] = f"%{txt}%"
    rows = frappe.db.sql(
        f"""SELECT b.name, b.item, i.item_name, b.batch_qty, b.stock_uom
        FROM `tabBatch` b LEFT JOIN `tabItem` i ON i.name = b.item
        WHERE {" AND ".join(conditions)}
        ORDER BY b.creation DESC LIMIT 100""",
        values, as_dict=True,
    )
    if not rows:
        return []
    here = {}
    for x in _batch_balances([r.name for r in rows], from_building=from_building):
        if is_allowed_warehouse(x.warehouse, from_building):
            here[x.batch] = round(here.get(x.batch, 0.0) + x.qty, 3)
    out = []
    for r in rows:
        if here.get(r.name, 0) <= QTY_EPSILON:
            continue
        r["qty_in_building"] = here[r.name]
        out.append(r)
    return out[:30]


# ── Roll Pick Assignment from a request ───────────────────────────────────
#
# Work Order request → "To Work Order". When rows carry batches, those
#   become batch_items (same as a PO request below): per-UOM ±3% targets,
#   so Pcs collars/cuffs are picked and checked too, and scans are limited
#   to those batches; rows without a batch are reported as `excluded`.
#   Only when NO row has a batch is it a free scan: pick_qty
#   = total Kgs on the request (editable). Scans are limited to the
#   request's item codes (see _record_scan in pick_order.py) instead of the
#   usual "batches this WO manufactured" rule, since a request moves the
#   WO's REQUIRED items. Free-scan picks are checked in a single Kgs bucket
#   (get_pick_qty_targets_by_uom), so non-Kgs rows don't count toward it.
#
# Purchase Order request → "To Subcontracting Order", linked to the PO's
#   Subcontracting Order (target warehouse defaults to its job-worker
#   warehouse). Rows WITH a batch become batch_items — per-UOM ±3% targets
#   and scans restricted to those batches. Rows without a batch (labels,
#   buttons, cartons…) aren't rolls and can't be scanned, so they're left
#   out and reported back as `excluded`.
#
# Batch request → "From Batch": the request's rows (all that batch, one
#   per warehouse) become batch_items — per-UOM ±3% target, scans limited
#   to that batch. Target Warehouse is picked on the form.

def _assignment_plan(doc):
    plan = {"outward_request": doc.name, "excluded": [], "batch_items": [], "uom_totals": {}}
    for r in doc.items:
        uom = r.stock_uom or "Kgs"
        plan["uom_totals"][uom] = round(plan["uom_totals"].get(uom, 0.0) + flt(r.qty), 3)

    # Rows WITH a batch become planned batches — one per (batch, warehouse),
    # qty summed; the warehouse goes onto the Assignment's batch_items row as
    # its planning hint, and when every row sits in one warehouse that's the
    # default Source Warehouse. Rows without a batch can't be roll-picked and
    # are reported as excluded.
    merged = {}
    excluded = []
    for r in doc.items:
        if not r.batch:
            excluded.append({"item_code": r.item_code, "qty": flt(r.qty), "stock_uom": r.stock_uom})
            continue
        key = (r.batch, r.get("warehouse") or "")
        if key in merged:
            merged[key]["qty"] += flt(r.qty)
        else:
            merged[key] = {"batch": r.batch, "warehouse": r.get("warehouse") or "",
                           "item_code": r.item_code, "qty": flt(r.qty), "stock_uom": r.stock_uom}
    row_warehouses = {b["warehouse"] for b in merged.values()}
    single_wh = next(iter(row_warehouses)) if len(row_warehouses) == 1 else None

    if doc.get("batch"):
        # Batch request → "From Batch", exactly like the Create Pick Order
        # page's From Batch: batch_items are mandatory (one per warehouse
        # row), scans are limited to this batch, ±3% per UOM. There's no
        # linked order to default a Target Warehouse from — it's chosen on
        # the form.
        plan.update({
            "pick_type": "From Batch",
            "document_name": doc.batch,
            "project": _batch_project(doc.batch),
            "batch_items": list(merged.values()),
            "pick_qty": round(sum(b["qty"] for b in merged.values()), 3),
            "excluded": excluded,
            "subcontracting_orders": [],
            "default_source_warehouse": single_wh,
            "default_target_warehouse": None,
            "non_kgs": {},
        })
        return plan

    if doc.work_order:
        wo = frappe.db.get_value("Work Order", doc.work_order,
                                 ["project", "wip_warehouse", "source_warehouse"], as_dict=True) or {}
        plan.update({
            "pick_type": "To Work Order",
            "document_name": doc.work_order,
            "project": wo.get("project"),
            "default_source_warehouse": single_wh or wo.get("source_warehouse"),
            "default_target_warehouse": wo.get("wip_warehouse"),
            "subcontracting_orders": [],
        })
        if merged:
            # Batched rows (Kgs fabric AND Pcs collars/cuffs) become the
            # Assignment's Batch Items: each UOM gets its own ±3% target and
            # scans are restricted to these batches.
            plan.update({
                "batch_items": list(merged.values()),
                "pick_qty": round(sum(b["qty"] for b in merged.values()), 3),
                "excluded": excluded,
                "non_kgs": {},
            })
        else:
            # No batches at all: free scan against a single kg target.
            plan.update({
                "pick_qty": plan["uom_totals"].get("Kgs", 0.0),
                "non_kgs": {u: q for u, q in plan["uom_totals"].items() if u != "Kgs"},
            })
        return plan

    sco = frappe.get_all(
        "Subcontracting Order",
        filters={"purchase_order": doc.purchase_order, "docstatus": 1},
        fields=["name", "supplier_warehouse", "status"],
        order_by="creation desc",
    )
    plan["excluded"] = excluded
    plan.update({
        "pick_type": "To Subcontracting Order",
        "document_name": doc.purchase_order,
        "project": frappe.db.get_value("Purchase Order", doc.purchase_order, "project"),
        "batch_items": list(merged.values()),
        "pick_qty": round(sum(b["qty"] for b in merged.values()), 3),
        "subcontracting_orders": sco,
        "default_source_warehouse": single_wh,
        "default_target_warehouse": sco[0].supplier_warehouse if sco else None,
        "non_kgs": {},
    })
    return plan


@frappe.whitelist()
def get_pick_assignment_defaults(name):
    doc = frappe.get_doc("Outward Request", name)
    doc.check_permission("read")
    approval.assert_cleared(doc)
    return _assignment_plan(doc)


@frappe.whitelist()
def create_roll_pick_assignment(name, source_warehouse, target_warehouse, assigned_to,
                                subcontracting_order=None, pick_qty=None, remarks=None,
                                roll_source=None):
    """Creates + submits a Roll Pick Assignment for this request via the
    existing pick_order.create_pick_order (same validations, same status
    flow). Batch rows and pick type come from the saved request, not the
    caller — only warehouses, assignee, the WO free-scan target and the
    PO's Subcontracting Order are chosen on the form."""
    from pranera_knit.api.pick_order import create_pick_order

    doc = frappe.get_doc("Outward Request", name)
    doc.check_permission("write")
    if doc.request_status != "Pending":
        frappe.throw(_("Outward Request {0} is already {1}").format(name, doc.request_status))
    approval.assert_cleared(doc)

    plan = _assignment_plan(doc)
    if not source_warehouse or not target_warehouse:
        frappe.throw(_("Source and Target Warehouse are required"))

    args = dict(
        pick_type=plan["pick_type"],
        source_warehouse=source_warehouse,
        target_warehouse=target_warehouse,
        assigned_to=assigned_to,
        project=plan.get("project"),
        remarks=remarks or _("Outward Request {0} · {1}").format(
            name, " → ".join(b for b in (doc.get("from_building"), doc.to_building) if b)),
        roll_source=roll_source,
        outward_request=name,
    )

    if plan["pick_type"] == "From Batch":
        if not plan["batch_items"]:
            frappe.throw(_("This request has no batch rows to roll-pick"))
        args.update(batch_items=_batch_rows(plan))
    elif plan["pick_type"] == "To Work Order" and plan["batch_items"]:
        args.update(
            document_name=plan["document_name"],
            batch_items=_batch_rows(plan),
        )
    elif plan["pick_type"] == "To Work Order":
        target = flt(pick_qty) or plan["pick_qty"]
        if target <= 0:
            frappe.throw(_("Enter the Pick Qty (kg) — this request has no Kgs items to default from"))
        args.update(document_name=plan["document_name"], pick_qty=target)
    else:
        valid = {s.name for s in plan["subcontracting_orders"]}
        if not valid:
            frappe.throw(_("No submitted Subcontracting Order found for Purchase Order {0}")
                         .format(doc.purchase_order))
        subcontracting_order = subcontracting_order or plan["subcontracting_orders"][0].name
        if subcontracting_order not in valid:
            frappe.throw(_("Subcontracting Order {0} is not linked to Purchase Order {1}")
                         .format(subcontracting_order, doc.purchase_order))
        if not plan["batch_items"]:
            frappe.throw(_("None of this request's items has a batch, so there is nothing to roll-pick"))
        args.update(
            purchase_order=doc.purchase_order,
            subcontracting_order=subcontracting_order,
            batch_items=_batch_rows(plan),
        )

    result = create_pick_order(**args)
    return {"name": result.get("name"), "outward_request": get_outward_request(name)}


def _batch_project(batch):
    """Project for a From Batch pick: Batch.custom_project when set, else
    the "<project>/…" or "<project>-<n>/…" prefix of the batch name when
    that's a real Project (see search_batches). None if neither."""
    if frappe.get_meta("Batch").has_field("custom_project"):
        project = frappe.db.get_value("Batch", batch, "custom_project")
        if project:
            return project
    head = (batch or "").split("/", 1)[0]
    for candidate in (head, head.rsplit("-", 1)[0]):
        if candidate and frappe.db.exists("Project", candidate):
            return candidate
    return None


def _batch_rows(plan):
    return [{"batch": b["batch"], "qty": b["qty"], "warehouse": b["warehouse"] or None}
            for b in plan["batch_items"]]


def _source_projects(work_order=None, purchase_order=None):
    """Projects of the Outward Request's source document: the Work Order's
    project, or every project on the Purchase Order's item rows (the PO
    header's project is normally blank on this site) plus the header's."""
    if work_order:
        project = frappe.db.get_value("Work Order", work_order, "project")
        return [project] if project else []
    if purchase_order:
        projects = set(frappe.get_all(
            "Purchase Order Item",
            filters={"parent": purchase_order, "parenttype": "Purchase Order",
                     "project": ["is", "set"]},
            pluck="project", distinct=True,
        ))
        header = frappe.db.get_value("Purchase Order", purchase_order, "project")
        if header:
            projects.add(header)
        return sorted(projects)
    return []


def _like_prefix(value):
    """Escape LIKE wildcards in a literal prefix."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@frappe.whitelist()
def search_batches(item_code, txt=None, work_order=None, purchase_order=None):
    """Batch dropdown on an Outward Request item row: enabled batches of
    this item only, in-stock first (batch_qty is ERPNext's maintained total
    across warehouses), then newest.

    When a Work Order / Purchase Order is given, only batches of its
    project(s) are listed. Batch.custom_project is not filled on this site,
    so a batch belongs to a project when its name starts with the project
    code — "<project>/..." (e.g. 26PTIN1740/PO-18939/K4554-ML,
    26PTIN1742/WO/26/12816) or a split/repack "<project>-<n>/..." — or when
    custom_project is set to it. A source document with no project leaves
    the list unfiltered."""
    if not item_code:
        return []
    frappe.has_permission("Batch", "read", throw=True)
    # Plain SQL: Frappe v15's get_all rejects expressions such as
    # "(batch_qty > 0) desc" in order_by ("Illegal SQL Query"), which made
    # the dropdown come back empty.
    conditions, values = ["item = %(item)s", "disabled = 0"], {"item": item_code}
    if txt:
        conditions.append("name like %(txt)s")
        values["txt"] = f"%{txt}%"

    projects = _source_projects(work_order, purchase_order)
    if projects:
        project_conds = ["custom_project in %(projects)s"]
        values["projects"] = tuple(projects)
        for i, project in enumerate(projects):
            values[f"p{i}_slash"] = _like_prefix(project) + "/%"
            values[f"p{i}_dash"] = _like_prefix(project) + "-%"
            project_conds.append(f"name like %(p{i}_slash)s")
            project_conds.append(f"name like %(p{i}_dash)s")
        conditions.append("(" + " or ".join(project_conds) + ")")

    return frappe.db.sql(
        f"""select name, batch_qty, stock_uom, expiry_date
        from `tabBatch`
        where {" and ".join(conditions)}
        order by (batch_qty > 0) desc, creation desc
        limit 30""",
        values, as_dict=True,
    )


@frappe.whitelist()
def search_batch_stock(item_code, txt=None, work_order=None, purchase_order=None,
                       from_building=None, exclude_request=None, batch=None):
    """Batch dropdown on an item row: one option per (batch, warehouse)
    holding stock of this item — only enabled batches of the source
    document's project(s), only warehouses of the From building (NAP% when no From is set) — with the
    stock / reserved / available numbers described at the top. On a Batch
    request (batch=…) only that batch's warehouses are listed."""
    if not item_code:
        return []
    frappe.has_permission("Batch", "read", throw=True)

    has_project_field = frappe.get_meta("Batch").has_field("custom_project")
    conditions, values = ["item = %(item)s", "disabled = 0"], {"item": item_code}
    if batch:
        conditions.append("name = %(batch)s")
        values["batch"] = batch
    projects = [] if batch else _source_projects(work_order, purchase_order)
    if projects:
        # Batch.custom_project isn't filled on this site, so a batch belongs
        # to a project when its name starts with "<project>/" or
        # "<project>-<n>/" (split / repack) — see pranera_knit search_batches.
        project_conds = []
        if has_project_field:
            project_conds.append("custom_project IN %(projects)s")
            values["projects"] = tuple(projects)
        for i, project in enumerate(projects):
            values[f"p{i}_slash"] = _like_prefix(project) + "/%"
            values[f"p{i}_dash"] = _like_prefix(project) + "-%"
            project_conds += [f"name LIKE %(p{i}_slash)s", f"name LIKE %(p{i}_dash)s"]
        conditions.append("(" + " OR ".join(project_conds) + ")")
    batch_meta = {
        b.name: b for b in frappe.db.sql(
            f"""SELECT name, stock_uom FROM `tabBatch`
            WHERE {" AND ".join(conditions)}
            ORDER BY creation DESC LIMIT 1000""",
            values, as_dict=True,
        )
    }
    if not batch_meta:
        return []

    needle = (txt or "").strip().lower()
    candidates = [
        b for b in _batch_balances(list(batch_meta), from_building=from_building)
        if is_allowed_warehouse(b.warehouse, from_building)
        and (not needle or needle in b.batch.lower() or needle in b.warehouse.lower())
    ]
    reservations = _reservations([b.batch for b in candidates], exclude_request)
    options = []
    for b in candidates:
        info = _stock_info(b.batch, b.warehouse, b.qty, reservations.get(b.batch, []))
        options.append({
            "batch": b.batch, "warehouse": b.warehouse, "building": b.building,
            "stock_uom": batch_meta[b.batch].stock_uom or "", **info,
        })
    # Free stock first (most free on top), fully reserved ones last.
    options.sort(key=lambda o: (o["available_qty"] <= QTY_EPSILON, -o["available_qty"], o["batch"]))
    return options[:BATCH_OPTION_LIMIT]
