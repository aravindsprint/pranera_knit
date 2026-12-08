"""
pranera_knit/api/needle_capacity.py

Whitelisted methods behind the knit-app "Needle / Sinker Capacity" page.

Each knitting machine has one Machine Needle Setup: a row per needle track
(Cylinder / Dial, track 1–4) or for its sinkers, with the capacity of that
track and the spare stock. Flat knitting machines (FK..) use "Bed" rows
instead: track 1 = Low bed (front), 2 = High bed (back), needles only. Both
kinds keep the spare stock counted for the machine. The spare stock it should
keep is spare % × capacity; what's short is "required"
(pranera_knit/needle_capacity.py).

  * Managers (spares_issue.MANAGER_ROLES) set up the rows, capacity and
    spare %.
  * Everyone who can open the page can update the counted stock.

The page also totals each needle / sinker across machines and sets the
required qty against the spare store's ERP balance, so the store can see
what to buy.
"""
import json

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

from pranera_knit import needle_capacity as calc
from pranera_knit.api.spares_issue import (
    MANAGER_ROLES, SOURCE_WAREHOUSE, SPARE_ITEM_PATTERNS, SPARE_ITEM_PREFIXES, _kind,
    _machine_rows, _spare_condition,
)
from pranera_knit.page_access import denied_pages

PAGE_KEY = "needle-capacity"
DOCTYPE = "Machine Needle Setup"
CHILD = "Machine Needle Setup Item"
SECTIONS = ("Cylinder", "Dial", "Sinker", "Bed")
CIRCULAR_SECTIONS = ("Cylinder", "Dial", "Sinker")
# Flat knitting machines (FK..) have two needle beds and no sinkers. A "Bed"
# row's track is the bed: 1 = Low bed (front), 2 = High bed (back).
FLAT_SECTIONS = ("Bed",)
BEDS = {1: "Low bed (front)", 2: "High bed (back)"}


def _is_flat(workstation):
    return (workstation or "").upper().startswith("FK")
ROW_FIELDS = ["name", "parent", "idx", "section", "track", "item_code", "capacity",
              "current_stock"]


def _check_page_access():
    if PAGE_KEY in denied_pages():
        frappe.throw(_("You do not have access to the Needle / Sinker Capacity page."),
                     frappe.PermissionError)


def _is_manager():
    return bool(MANAGER_ROLES & set(frappe.get_roles()))


def _spare_items():
    cond = " OR ".join("name LIKE %s" for _p in SPARE_ITEM_PATTERNS)
    return frappe.db.sql(
        f"""SELECT name AS item_code, item_name, stock_uom FROM `tabItem`
            WHERE disabled = 0 AND ({cond}) ORDER BY name""",
        SPARE_ITEM_PATTERNS, as_dict=True,
    )


def _store_stock():
    rows = frappe.db.sql(
        f"""SELECT item_code, actual_qty FROM `tabBin`
            WHERE warehouse = %s AND {_spare_condition('')}""",
        (SOURCE_WAREHOUSE, *SPARE_ITEM_PATTERNS), as_dict=True,
    )
    return {r.item_code: flt(r.actual_qty) for r in rows}


def _full_names(users):
    users = [u for u in set(users) if u]
    if not users:
        return {}
    return dict(frappe.get_all("User", filters={"name": ["in", users]},
                               fields=["name", "full_name"], as_list=True))


def _row_out(r, spare_percent, names):
    target = calc.spare_target(r.capacity, spare_percent)
    stock = flt(r.current_stock)
    return {
        "name": r.name, "section": r.section, "track": cint(r.track),
        "item_code": r.item_code, "item_name": names.get(r.item_code, r.item_code),
        "kind": _kind(r.item_code or ""), "capacity": cint(r.capacity),
        "current_stock": stock, "spare_target": target,
        "required_qty": calc.required_qty(r.capacity, spare_percent, stock),
    }


def _sort_key(row):
    return (SECTIONS.index(row["section"]) if row["section"] in SECTIONS else 9,
            row["track"], row["item_code"])


def _machines(only=None):
    machines = _machine_rows()
    if only:
        machines = [m for m in machines if m["workstation"] == only]
    setups = {s.name: s for s in frappe.get_all(
        DOCTYPE, fields=["name", "spare_percent", "counted_on", "counted_by", "remarks", "modified"],
        filters={"name": ["in", [m["workstation"] for m in machines] or [""]]},
        limit_page_length=0)}
    rows = frappe.get_all(CHILD, filters={"parenttype": DOCTYPE, "parent": ["in", list(setups) or [""]]},
                          fields=ROW_FIELDS, order_by="idx asc", limit_page_length=0)
    item_names = dict(frappe.get_all("Item", filters={"name": ["in", list({r.item_code for r in rows}) or [""]]},
                                     fields=["name", "item_name"], as_list=True))
    users = _full_names([s.counted_by for s in setups.values()])
    by_parent = {}
    for r in rows:
        by_parent.setdefault(r.parent, []).append(r)

    out = []
    for m in machines:
        s = setups.get(m["workstation"])
        pct = flt(s.spare_percent) if s and s.spare_percent not in (None, "") else calc.DEFAULT_SPARE_PERCENT
        items = sorted((_row_out(r, pct, item_names) for r in by_parent.get(m["workstation"], [])),
                       key=_sort_key)
        needles = [i for i in items if i["kind"] == "Needle"]
        sinkers = [i for i in items if i["kind"] == "Sinker"]
        out.append({
            "workstation": m["workstation"],
            "workstation_type": m.get("workstation_type"),
            "is_flat": _is_flat(m["workstation"]),
            "is_setup": bool(s),
            "spare_percent": pct,
            "counted_on": str(s.counted_on) if s and s.counted_on else None,
            "counted_by": s.counted_by if s else None,
            "counted_by_name": users.get(s.counted_by, s.counted_by) if s else None,
            "remarks": s.remarks if s else None,
            "modified": str(s.modified) if s else None,
            "items": items,
            "needle_capacity": sum(i["capacity"] for i in needles),
            "sinker_capacity": sum(i["capacity"] for i in sinkers),
            "total_required": sum(i["required_qty"] for i in items),
            "short_rows": sum(1 for i in items if i["required_qty"] > 0),
        })
    return out


def _item_summary(machines, store):
    summary = {}
    names = {}
    for m in machines:
        for i in m["items"]:
            s = summary.setdefault(i["item_code"], {
                "item_code": i["item_code"], "item_name": i["item_name"], "kind": i["kind"],
                "machines": [], "capacity": 0, "spare_target": 0, "machine_stock": 0.0,
                "required_qty": 0,
            })
            if m["workstation"] not in s["machines"]:
                s["machines"].append(m["workstation"])
            s["capacity"] += i["capacity"]
            s["spare_target"] += i["spare_target"]
            s["machine_stock"] += i["current_stock"]
            s["required_qty"] += i["required_qty"]
            names[i["item_code"]] = i["item_name"]
    out = []
    for code, s in summary.items():
        s["store_stock"] = store.get(code, 0.0)
        s["to_buy"] = max(int(s["required_qty"] - max(s["store_stock"], 0)), 0)
        out.append(s)
    out.sort(key=lambda s: (-s["to_buy"], -s["required_qty"], s["item_code"]))
    return out


# ── page data ─────────────────────────────────────────────────────────────

@frappe.whitelist()
def get_overview():
    """Every knitting machine with its needle / sinker rows, the per-item
    totals against the spare store, and what this user may edit."""
    _check_page_access()
    machines = _machines()
    store = _store_stock()
    return {
        "machines": machines,
        "items": _item_summary(machines, store),
        "store_warehouse": SOURCE_WAREHOUSE,
        "can_edit_setup": _is_manager(),
        "default_spare_percent": calc.DEFAULT_SPARE_PERCENT,
        "today": nowdate(),
    }


@frappe.whitelist()
def get_spare_items():
    """Needle / sinker items for the setup picker."""
    _check_page_access()
    out = _spare_items()
    for r in out:
        r["kind"] = _kind(r.item_code)
    return out


@frappe.whitelist()
def save_machine(workstation, items=None, spare_percent=None, counted_on=None, remarks=None):
    """Managers: replace the machine's rows, spare % and remarks.
    Everyone else: only the counted stock of rows that are already set up."""
    _check_page_access()
    if not frappe.db.exists("Workstation", workstation):
        frappe.throw(_("Machine {0} not found").format(workstation))
    items = json.loads(items) if isinstance(items, str) else (items or [])
    manager = _is_manager()
    exists = frappe.db.exists(DOCTYPE, workstation)

    if not exists and not manager:
        frappe.throw(_("{0} has no needle / sinker setup yet. Ask a manager to set it up first.")
                     .format(workstation))

    doc = frappe.get_doc(DOCTYPE, workstation) if exists else frappe.get_doc(
        {"doctype": DOCTYPE, "workstation": workstation})
    before = {r.name: flt(r.current_stock) for r in doc.get("items") or []}
    stock_changed = False

    if manager:
        rows = []
        flat = _is_flat(workstation)
        for n, it in enumerate(items, start=1):
            code = (it.get("item_code") or "").strip()
            section = it.get("section") or ("Bed" if flat else "Cylinder")
            if not code.startswith(SPARE_ITEM_PREFIXES):
                frappe.throw(_("Row {0}: {1} is not a knitting needle / sinker item").format(n, code or "—"))
            if flat:
                if section not in FLAT_SECTIONS:
                    frappe.throw(_("Row {0}: {1} is a flat knitting machine — use Bed").format(n, workstation))
                if _kind(code) == "Sinker":
                    frappe.throw(_("Row {0}: flat knitting machines take needles, not sinkers").format(n))
                track = cint(it.get("track"))
                if track not in BEDS:
                    frappe.throw(_("Row {0}: pick Low bed (front) or High bed (back)").format(n))
            else:
                if section not in CIRCULAR_SECTIONS:
                    frappe.throw(_("Row {0}: section must be Cylinder, Dial or Sinker").format(n))
                if _kind(code) == "Sinker" and section != "Sinker":
                    section = "Sinker"
                if _kind(code) == "Needle" and section == "Sinker":
                    frappe.throw(_("Row {0}: {1} is a needle — pick Cylinder or Dial").format(n, code))
                track = 0 if section == "Sinker" else cint(it.get("track"))
                if section != "Sinker" and not 1 <= track <= 4:
                    frappe.throw(_("Row {0}: track must be 1 to 4").format(n))
            capacity = cint(it.get("capacity"))
            if capacity <= 0:
                frappe.throw(_("Row {0}: capacity must be more than 0").format(n))
            stock = max(flt(it.get("current_stock")), 0)
            if it.get("name") in before and abs(before[it["name"]] - stock) > 1e-6:
                stock_changed = True
            elif it.get("name") not in before and stock:
                stock_changed = True
            rows.append({"section": section, "track": track, "item_code": code,
                         "capacity": capacity, "current_stock": stock})
        doc.set("items", rows)
        if spare_percent not in (None, ""):
            pct = flt(spare_percent)
            if pct < 0 or pct > 100:
                frappe.throw(_("Spare % must be between 0 and 100"))
            doc.spare_percent = pct
        if remarks is not None:
            doc.remarks = remarks
    else:
        given = {it.get("name"): it for it in items if it.get("name")}
        for row in doc.items:
            if row.name in given:
                stock = max(flt(given[row.name].get("current_stock")), 0)
                if abs(flt(row.current_stock) - stock) > 1e-6:
                    row.current_stock = stock
                    stock_changed = True

    if stock_changed or (counted_on and not doc.counted_on):
        doc.counted_on = getdate(counted_on) if counted_on else getdate(nowdate())
        doc.counted_by = frappe.session.user

    calc.compute(doc)
    doc.save(ignore_permissions=True) if exists else doc.insert(ignore_permissions=True)
    return _machines(only=workstation)[0]
