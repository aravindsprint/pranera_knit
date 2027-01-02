"""
pranera_knit/api/sample_bit_issue.py
Whitelisted methods behind the Knit App "Sample Bit Issue" page and the
"Sample Bit Report".

A bit cut from a roll is posted as a submitted Material Issue (MI/<yy>/) for
the roll's item + batch from the warehouse it was cut in. A "Sample Bit
Issue" record (patches/v1_35) holds the roll, who issued it and to whom, and
the roll's own weight drops by the same amount (sample_bit_events.py). All of
it happens in one transaction: either everything is saved or nothing.

What the roll is now: a roll that has been through a process (dyeing, ...)
carries its item / batch / weight in the current_* fields; before that they
are the roll's own fields.

Permissions: pages are controlled by the "sample-bit-issue" and
"sample-bit-report" Knit App Pages. The Stock Entry is inserted, submitted
and cancelled as the signed-in user, so normal Stock Entry rights apply.
"""
import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, getdate, now_datetime, nowdate, nowtime

from pranera_knit.api.loading_scan import parse_roll_no
from pranera_knit.api.stock import get_batch_stock
from pranera_knit.page_access import denied_pages
from pranera_knit.sample_bit_events import DOCTYPE, ISSUED, is_processed, take_from_roll

PAGE_KEY = "sample-bit-issue"
REPORT_KEY = "sample-bit-report"
TO_TYPES = ("Employee", "Customer", "Supplier", "Other")
TO_NAME_FIELD = {"Employee": "employee_name", "Customer": "customer_name", "Supplier": "supplier_name"}
QTY_EPSILON = 0.0005
MAX_REPORT_ROWS = 5000


# ── helpers ───────────────────────────────────────────────────────────────

def _check_page_access(key=PAGE_KEY):
    if key in denied_pages():
        frappe.throw(_("You do not have access to this page."), frappe.PermissionError)


def _can_issue():
    return bool(frappe.has_permission("Stock Entry", "create") and frappe.has_permission("Stock Entry", "submit"))


def _load_roll(value, for_update=False):
    """The roll as it is now, from a sticker QR or a typed roll number."""
    roll_no = parse_roll_no(value)
    if not roll_no:
        frappe.throw(_("Scan or type a roll number"))
    meta = frappe.get_meta("Roll")
    fields = ["name", "docstatus", "item_code", "item_name", "batch", "warehouse", "roll_weight", "total_qty",
              "work_order", "job_card", "color", "width"]
    fields += [f for f in ("current_item", "current_batch", "current_weight", "current_warehouse",
                           "current_status", "current_job_card", "current_work_order") if meta.has_field(f)]
    roll = frappe.db.get_value("Roll", roll_no, fields, as_dict=True, for_update=for_update)
    if not roll or roll.docstatus == 2:
        frappe.throw(_("Roll {0} not found").format(roll_no))

    roll.processed = is_processed(roll)
    if roll.processed:
        roll.now_item = roll.current_item or roll.item_code
        roll.now_batch = roll.current_batch or roll.batch
        roll.now_weight = flt(roll.current_weight, 3)
        roll.now_warehouse = roll.current_warehouse or roll.warehouse
    else:
        roll.now_item, roll.now_batch = roll.item_code, roll.batch
        roll.now_weight, roll.now_warehouse = flt(roll.roll_weight, 3), roll.warehouse

    item = frappe.db.get_value("Item", roll.now_item, ["item_name", "stock_uom", "has_batch_no"],
                               as_dict=True) if roll.now_item else None
    if not item:
        frappe.throw(_("Roll {0} has no item").format(roll.name))
    roll.now_item_name = item.item_name
    roll.uom = item.stock_uom
    roll.is_pcs = (item.stock_uom or "").strip().lower() == "pcs"
    roll.available = flt(roll.total_qty) if roll.is_pcs else roll.now_weight
    return roll


def _why_not(roll):
    """Reason a bit can't be issued from this roll, or ''."""
    if not roll.now_batch:
        return _("Roll {0} has no batch, so its stock can't be issued.").format(roll.name)
    if roll.get("current_status") == "In Process":
        return _("Roll {0} is in process on {1}. Issue the bit after that process is posted.").format(
            roll.name, roll.get("current_job_card") or roll.get("current_work_order") or _("a work order"))
    if not roll.processed and roll.job_card and \
            frappe.db.get_value("Job Card", roll.job_card, "docstatus") == 0:
        # Its weight still feeds that job card's Manufacture entry.
        return _("Roll {0} is not in stock yet: Job Card {1} is not submitted.").format(roll.name, roll.job_card)
    if roll.available <= 0:
        return _("Roll {0} has no weight recorded.").format(roll.name)
    return ""


def _warehouses(roll):
    """Where the roll's item + batch is in stock; the roll's own first."""
    if not roll.now_batch:
        return []
    rows = [{"warehouse": r["warehouse"], "qty": r["qty"]}
            for r in get_batch_stock(roll.now_batch)["rows"] if r["item_code"] == roll.now_item]
    rows.sort(key=lambda r: (r["warehouse"] != roll.now_warehouse, -r["qty"]))
    return rows


def _material_issue_series():
    """This year's MI/<yy>/ series; the newest MI/ one while this year's has
    not been added to Stock Entry yet."""
    options = [o.strip() for o in
               cstr(frappe.get_meta("Stock Entry").get_field("naming_series").options).split("\n") if o.strip()]
    this_year = f"MI/{nowdate()[2:4]}/"
    if this_year in options:
        return this_year
    return max((o for o in options if o.startswith("MI/")), default=None)


def _employee_name(employee):
    row = frappe.db.get_value("Employee", employee, ["employee_name", "status"], as_dict=True)
    if not row:
        frappe.throw(_("Employee {0} not found").format(employee))
    if row.status != "Active":
        frappe.throw(_("{0} is not an active employee").format(row.employee_name))
    return row.employee_name


def _resolve_receiver(to_type, to, to_name):
    if to_type not in TO_TYPES:
        frappe.throw(_("Pick who the sample bit is issued to"))
    if to_type == "Other":
        to_name = cstr(to_name).strip()
        if not to_name:
            frappe.throw(_("Type the name of the person taking the sample bit"))
        return None, to_name[:140]
    if not to:
        frappe.throw(_("Pick the {0} the sample bit is issued to").format(_(to_type)))
    if to_type == "Employee":
        return to, _employee_name(to)
    name = frappe.db.get_value(to_type, {"name": to, "disabled": 0}, TO_NAME_FIELD[to_type])
    if not name:
        frappe.throw(_("{0} {1} not found or disabled").format(_(to_type), to))
    return to, name


# ── Issue page ────────────────────────────────────────────────────────────

@frappe.whitelist()
def get_setup():
    _check_page_access()
    employees = frappe.get_all("Employee", filters={"status": "Active"},
                               fields=["name", "employee_name", "department"],
                               order_by="employee_name asc", limit_page_length=0)
    me = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name")
    return {"employees": employees, "my_employee": me, "can_issue": _can_issue()}


@frappe.whitelist()
def get_roll(value):
    """Item, batch, balance and stock locations of a scanned roll."""
    _check_page_access()
    roll = _load_roll(value)
    return {
        "roll": roll.name,
        "item_code": roll.now_item,
        "item_name": roll.now_item_name,
        "batch": roll.now_batch,
        "work_order": roll.work_order,
        "color": roll.color,
        "width": roll.width,
        "uom": roll.uom,
        "is_pcs": roll.is_pcs,
        "available": flt(roll.available, 3),
        "weight": roll.now_weight,
        "roll_warehouse": roll.now_warehouse,
        "warehouses": _warehouses(roll),
        "blocked": _why_not(roll),
    }


@frappe.whitelist()
def search_parties(party_type, txt=None):
    """Customers / suppliers for the Issued To box."""
    _check_page_access()
    if party_type not in ("Customer", "Supplier"):
        frappe.throw(_("Invalid type"))
    title = TO_NAME_FIELD[party_type]
    like = ["like", f"%{cstr(txt).strip()}%"]
    rows = frappe.get_all(party_type, filters={"disabled": 0}, or_filters={"name": like, title: like},
                          fields=["name", f"{title} as title"], order_by=f"{title} asc", limit_page_length=20)
    return [{"value": r.name, "label": r.title or r.name} for r in rows]


@frappe.whitelist(methods=["POST"])
def issue_bit(roll, warehouse, qty, issued_by, issued_to_type, issued_to=None, issued_to_name=None,
              remarks=None, request_id=None):
    """Post the Material Issue and the Sample Bit Issue, and lower the roll.

    request_id: sent by the page, the same for every retry of one issue, so a
    retry after a lost reply returns the first issue instead of posting twice.
    """
    _check_page_access()
    if not _can_issue():
        frappe.throw(_("You need permission to create and submit Stock Entries to issue sample bits. "
                       "Please ask the ERP admin."), frappe.PermissionError)

    # Locked until commit: two phones issuing from one roll go one by one.
    r = _load_roll(roll, for_update=True)
    request_id = cstr(request_id).strip()[:140] or None
    if request_id:
        done = frappe.db.get_value(DOCTYPE, {"request_id": request_id}, "name")
        if done:
            return _result(done)

    reason = _why_not(r)
    if reason:
        frappe.throw(reason)
    qty = flt(qty, 3)
    if qty <= 0:
        frappe.throw(_("Enter the quantity of the sample bit"))
    if r.is_pcs and qty != int(qty):
        frappe.throw(_("Quantity must be a whole number of pieces"))
    if qty >= r.available:
        frappe.throw(_("Roll {0} has {1} {2}. A sample bit must be less than the whole roll.").format(
            r.name, r.available, r.uom))
    in_stock = next((w["qty"] for w in _warehouses(r) if w["warehouse"] == warehouse), 0)
    if qty > in_stock + QTY_EPSILON:
        frappe.throw(_("Batch {0} has only {1} {2} in {3}").format(r.now_batch, in_stock, r.uom, warehouse))

    if not issued_by:
        frappe.throw(_("Pick who is issuing the sample bit"))
    issued_by_name = _employee_name(issued_by)
    issued_to, issued_to_name = _resolve_receiver(issued_to_type, issued_to, issued_to_name)
    remarks = cstr(remarks).strip()
    weight = flt(r.now_weight * qty / r.available, 3) if r.is_pcs else qty

    se = frappe.new_doc("Stock Entry")
    series = _material_issue_series()
    if series:
        se.naming_series = series
    se.stock_entry_type = "Material Issue"
    se.purpose = "Material Issue"
    se.company = frappe.db.get_value("Warehouse", warehouse, "company")
    # Both set explicitly: the batch bundle needs posting_time before
    # Stock Entry defaults it (see create_roll_picking_entry in api/knit.py).
    se.set_posting_time = 1
    se.posting_date = nowdate()
    se.posting_time = nowtime()
    se.from_warehouse = warehouse
    se.remarks = "\n".join(filter(None, [
        r.work_order,
        f"Sample bit from roll {r.name}, issued by {issued_by_name} to {issued_to_name}",
        remarks,
    ]))
    row = {
        "item_code": r.now_item, "s_warehouse": warehouse, "qty": qty, "transfer_qty": qty,
        "uom": r.uom, "stock_uom": r.uom, "conversion_factor": 1,
        "batch_no": r.now_batch, "use_serial_batch_fields": 1,
    }
    if frappe.get_meta("Stock Entry Detail").has_field("custom_roll_no"):
        row["custom_roll_no"] = r.name
    se.append("items", row)
    se.insert()
    se.submit()

    take_from_roll(r, qty, weight, r.is_pcs, se.name)
    bit = frappe.get_doc({
        "doctype": DOCTYPE, "roll": r.name, "item_code": r.now_item, "item_name": r.now_item_name,
        "batch": r.now_batch, "warehouse": warehouse,
        # exists(): an old roll can name a deleted Work Order
        "work_order": frappe.db.exists("Work Order", r.work_order) if r.work_order else None,
        "issued_on": now_datetime(), "qty": qty, "uom": r.uom, "weight": weight,
        "stock_entry": se.name, "status": ISSUED,
        "issued_by": issued_by, "issued_by_name": issued_by_name,
        "issued_to_type": issued_to_type, "issued_to": issued_to, "issued_to_name": issued_to_name,
        "remarks": remarks, "roll_qty_before": r.available, "roll_qty_after": flt(r.available - qty, 3),
        "processed_roll": cint(r.processed), "request_id": request_id,
    }).insert(ignore_permissions=True)
    return _result(bit.name)


def _result(name):
    return frappe.db.get_value(
        DOCTYPE, name, ["name", "stock_entry", "roll", "qty", "uom", "roll_qty_after", "issued_to_name", "status"],
        as_dict=True)


@frappe.whitelist()
def get_recent(limit=15):
    """Latest issues, for the list under the form."""
    _check_page_access()
    return {
        "can_cancel": bool(frappe.has_permission("Stock Entry", "cancel")),
        "issues": frappe.get_all(
            DOCTYPE, fields=["name", "roll", "item_code", "batch", "warehouse", "qty", "uom", "issued_on",
                             "issued_by_name", "issued_to_name", "stock_entry", "status"],
            order_by="creation desc", limit_page_length=min(cint(limit) or 15, 50)),
    }


@frappe.whitelist(methods=["POST"])
def cancel_bit(name):
    """Cancel the Material Issue; the Stock Entry hooks give the roll its
    weight back and mark the record Cancelled."""
    _check_page_access()
    row = frappe.db.get_value(DOCTYPE, name, ["stock_entry", "status"], as_dict=True)
    if not row:
        frappe.throw(_("{0} not found").format(name))
    if row.status != ISSUED:
        frappe.throw(_("{0} is already cancelled").format(name))
    frappe.get_doc("Stock Entry", row.stock_entry).cancel()
    return _result(name)


# ── Report ────────────────────────────────────────────────────────────────

@frappe.whitelist()
def get_report(from_date=None, to_date=None):
    """Every sample bit issued in the period (both dates included). Filtering
    by status, person or text is done on the page."""
    _check_page_access(REPORT_KEY)
    to_date = getdate(to_date or nowdate())
    from_date = getdate(from_date or to_date)
    if from_date > to_date:
        frappe.throw(_("From date is after To date"))
    rows = frappe.db.sql(
        """
        SELECT s.name, s.issued_on, s.roll, s.item_code, s.item_name, s.batch, s.warehouse, s.work_order,
               s.qty, s.uom, s.weight, s.issued_by, s.issued_by_name, s.issued_to_type, s.issued_to,
               s.issued_to_name, s.remarks, s.stock_entry, s.status, s.roll_qty_after,
               se.total_outgoing_value AS value
        FROM `tabSample Bit Issue` s
        LEFT JOIN `tabStock Entry` se ON se.name = s.stock_entry
        WHERE s.issued_on >= %(from)s AND s.issued_on < DATE_ADD(%(to)s, INTERVAL 1 DAY)
        ORDER BY s.issued_on DESC, s.name DESC
        LIMIT %(limit)s
        """,
        {"from": from_date, "to": to_date, "limit": MAX_REPORT_ROWS + 1}, as_dict=True)
    return {"from_date": str(from_date), "to_date": str(to_date), "rows": rows[:MAX_REPORT_ROWS],
            "truncated": len(rows) > MAX_REPORT_ROWS}
