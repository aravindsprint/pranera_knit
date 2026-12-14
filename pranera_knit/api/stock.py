"""
pranera_knit/api/stock.py
Whitelisted methods behind the knit-app "Stock" page.

get_warehouse_stock(warehouse) → one row per (item_code, batch) with its
Stock Ledger balance: item_code, commercial_name, batch, qty, stock_uom,
plus roll_nos.

  qty is the Stock Ledger balance in that warehouse — the same number
  ERPNext's own stock reports use — reading the batch from each entry's
  Serial and Batch Bundle (or the legacy batch_no column on older
  entries). Only positive balances are shown, so the page total always
  equals the real stock.

  roll_nos lists the Roll records whose `warehouse` is this warehouse for
  that batch. It's for reference and search only: Roll.warehouse is
  updated just by pick scans, which don't check where a roll actually was
  (see pick_order.py), so these numbers can disagree with the ledger and
  are never summed into qty.

get_batch_stock(batch) → the same Stock Ledger balance, turned the other
way: one row per (item_code, warehouse) holding a positive balance of that
batch, with roll_nos and the time of the last ledger movement. Used by the
Stock page's "Batch-wise" tab, which polls it for live updates. Totals agree
with get_warehouse_stock for every warehouse it lists.

search_batches(txt) → Batch suggestions for the batch-wise search box.

resolve_scan(value) → what a scanned QR points to:
  * a warehouse label  — the full Warehouse name, or the name without the
    " - <company abbr>" suffix (bin/slot labels like "AA-001-001")
  * a roll sticker     — item#batch#roll_no (new) or item#batch#lot#roll_no
    (old QI stickers); returns the roll / batch to filter on and, when
    known, the warehouse the roll is recorded in
"""
import frappe
from frappe import _
from frappe.utils import flt

QTY_EPSILON = 0.001


@frappe.whitelist()
def get_warehouse_stock(warehouse):
    if not warehouse or not frappe.db.exists("Warehouse", warehouse):
        frappe.throw(_("Warehouse {0} not found").format(warehouse))
    frappe.has_permission("Warehouse", "read", warehouse, throw=True)

    balances = frappe.db.sql(
        """
        SELECT sle.item_code,
               COALESCE(sbe.batch_no, sle.batch_no, '') AS batch,
               SUM(COALESCE(sbe.qty, sle.actual_qty)) AS qty
        FROM `tabStock Ledger Entry` sle
        LEFT JOIN `tabSerial and Batch Entry` sbe
               ON sbe.parent = sle.serial_and_batch_bundle
        WHERE sle.warehouse = %(warehouse)s
          AND sle.is_cancelled = 0
        GROUP BY sle.item_code, batch
        HAVING qty > %(eps)s
        """,
        {"warehouse": warehouse, "eps": QTY_EPSILON},
        as_dict=True,
    )
    if not balances:
        return {"warehouse": warehouse, "rows": [], "ledger_totals": {}}

    item_codes = list({b.item_code for b in balances})
    items = {
        i.name: i
        for i in frappe.get_all(
            "Item", filters={"name": ["in", item_codes]},
            fields=["name", "item_name", "commercial_name", "stock_uom"],
        )
    }

    batches = [b.batch for b in balances if b.batch]
    rolls_by_key = {}
    if batches:
        for r in frappe.get_all(
            "Roll",
            filters={"batch": ["in", batches], "warehouse": warehouse, "docstatus": ["<", 2]},
            fields=["name", "item_code", "batch", "commercial_name"],
            order_by="name asc",
            limit_page_length=0,
        ):
            rolls_by_key.setdefault((r.item_code, r.batch), []).append(r)

    rows = []
    ledger_totals = {}
    for b in sorted(balances, key=lambda x: (x.item_code, x.batch)):
        item = items.get(b.item_code) or frappe._dict()
        uom = item.stock_uom or ""
        rolls = rolls_by_key.get((b.item_code, b.batch), [])
        rows.append({
            "item_code": b.item_code,
            "commercial_name": item.commercial_name or item.item_name
                               or next((r.commercial_name for r in rolls if r.commercial_name), ""),
            "batch": b.batch,
            "qty": round(flt(b.qty), 3),
            "stock_uom": uom,
            "roll_nos": [r.name for r in rolls],
        })
        ledger_totals[uom] = round(ledger_totals.get(uom, 0.0) + flt(b.qty), 3)

    return {"warehouse": warehouse, "rows": rows, "ledger_totals": ledger_totals}


@frappe.whitelist()
def get_batch_stock(batch):
    batch = (batch or "").strip()
    if not batch or not frappe.db.exists("Batch", batch):
        frappe.throw(_("Batch {0} not found").format(batch))
    frappe.has_permission("Batch", "read", batch, throw=True)

    # Two branches, never both for one ledger row: entries carrying a Serial
    # and Batch Bundle (v15+) take the batch from the bundle; legacy entries
    # with no bundle use the old batch_no column. Same balance rule as
    # get_warehouse_stock, but driven by the batch_no indexes so it stays fast
    # enough to poll.
    balances = frappe.db.sql(
        """
        SELECT t.item_code, t.warehouse,
               SUM(t.qty) AS qty,
               MAX(t.posting_datetime) AS last_movement
        FROM (
            SELECT sle.item_code, sle.warehouse, sbe.qty, sle.posting_datetime
            FROM `tabSerial and Batch Entry` sbe
            JOIN `tabStock Ledger Entry` sle
                 ON sle.serial_and_batch_bundle = sbe.parent
                AND sle.is_cancelled = 0
            WHERE sbe.batch_no = %(batch)s
            UNION ALL
            SELECT sle.item_code, sle.warehouse, sle.actual_qty, sle.posting_datetime
            FROM `tabStock Ledger Entry` sle
            WHERE sle.batch_no = %(batch)s
              AND sle.is_cancelled = 0
              AND IFNULL(sle.serial_and_batch_bundle, '') = ''
        ) t
        GROUP BY t.item_code, t.warehouse
        HAVING qty > %(eps)s
        """,
        {"batch": batch, "eps": QTY_EPSILON},
        as_dict=True,
    )

    info = frappe.db.get_value(
        "Batch", batch, ["item", "item_name", "batch_status", "stock_uom"], as_dict=True
    ) or frappe._dict()
    item_codes = list({b.item_code for b in balances} | ({info.item} if info.item else set()))
    items = {
        i.name: i
        for i in frappe.get_all(
            "Item", filters={"name": ["in", item_codes]},
            fields=["name", "item_name", "commercial_name", "stock_uom"],
        )
    } if item_codes else {}

    rolls_by_wh = {}
    for r in frappe.get_all(
        "Roll",
        filters={"batch": batch, "docstatus": ["<", 2]},
        fields=["name", "item_code", "warehouse"],
        order_by="name asc",
        limit_page_length=0,
    ):
        rolls_by_wh.setdefault((r.item_code, r.warehouse or ""), []).append(r.name)

    rows = []
    totals = {}
    for b in sorted(balances, key=lambda x: -flt(x.qty)):
        item = items.get(b.item_code) or frappe._dict()
        uom = item.stock_uom or ""
        rows.append({
            "warehouse": b.warehouse,
            "item_code": b.item_code,
            "qty": round(flt(b.qty), 3),
            "stock_uom": uom,
            "roll_nos": rolls_by_wh.get((b.item_code, b.warehouse), []),
            "last_movement": str(b.last_movement or ""),
        })
        totals[uom] = round(totals.get(uom, 0.0) + flt(b.qty), 3)

    main = items.get(info.item) or frappe._dict()
    return {
        "batch": batch,
        "item_code": info.item or "",
        "item_name": main.item_name or info.item_name or "",
        "commercial_name": main.commercial_name or main.item_name or info.item_name or "",
        "batch_status": info.batch_status or "",
        "stock_uom": main.stock_uom or info.stock_uom or "",
        "rows": rows,
        "totals": totals,
        "as_of": str(frappe.utils.now_datetime()),
    }


@frappe.whitelist()
def search_batches(txt="", limit=20):
    txt = (txt or "").strip()
    filters = {"disabled": 0}
    if txt:
        filters["name"] = ["like", f"%{txt}%"]
    fields = ["name", "item", "item_name", "batch_status"]
    rows = frappe.get_list(
        "Batch",
        filters=filters,
        fields=fields,
        order_by="modified desc",
        limit_page_length=min(int(limit or 20), 50),
    )
    # An exact match (typed or wedge-scanned in full) always comes first.
    if txt and not any(r.name == txt for r in rows):
        exact = frappe.get_list("Batch", filters={"name": txt}, fields=fields, limit_page_length=1)
        rows = exact + rows
    else:
        rows.sort(key=lambda r: r.name != txt)
    return rows


@frappe.whitelist()
def resolve_scan(value):
    value = (value or "").strip()
    if not value:
        frappe.throw(_("Empty scan"))

    if "#" in value:
        parts = [p.strip() for p in value.split("#")]
        if len(parts) >= 3:
            item_code, batch, roll_no = parts[0], parts[1], parts[-1]
            roll = frappe.db.get_value(
                "Roll", roll_no, ["name", "warehouse", "batch", "item_code"], as_dict=True
            ) if len(parts) == 3 else None
            return {
                "type": "roll",
                "roll_no": roll.name if roll else (roll_no if len(parts) == 3 else ""),
                "batch": (roll.batch if roll else batch) or "",
                "item_code": (roll.item_code if roll else item_code) or "",
                "warehouse": roll.warehouse if roll else None,
            }

    warehouse = _match_warehouse(value)
    if warehouse:
        return {"type": "warehouse", "warehouse": warehouse}

    if frappe.db.exists("Roll", value):
        roll = frappe.db.get_value("Roll", value, ["name", "warehouse", "batch", "item_code"], as_dict=True)
        return {"type": "roll", "roll_no": roll.name, "batch": roll.batch or "",
                "item_code": roll.item_code or "", "warehouse": roll.warehouse}

    if frappe.db.exists("Batch", value):
        return {"type": "batch", "batch": value, "warehouse": None}

    frappe.throw(_("'{0}' is not a warehouse, roll or batch").format(value))


def _match_warehouse(value):
    if frappe.db.exists("Warehouse", value):
        return value
    matches = frappe.get_all(
        "Warehouse",
        filters={"warehouse_name": value, "disabled": 0},
        pluck="name", limit=2,
    )
    if len(matches) == 1:
        return matches[0]
    matches = frappe.get_all(
        "Warehouse",
        filters={"name": ["like", f"{value} - %"], "disabled": 0},
        pluck="name", limit=2,
    )
    return matches[0] if len(matches) == 1 else None
