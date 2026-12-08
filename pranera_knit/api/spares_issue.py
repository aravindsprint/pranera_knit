"""
pranera_knit/api/spares_issue.py
Whitelisted methods behind the knit-app "Needle / Sinker Issue" page.

Issuing needles or sinkers to a knitting machine is booked in ERPNext as an
Asset Repair against the machine's Asset, with "Stock Consumed During
Repair" ticked. Submitting that Asset Repair makes ERPNext create and
submit a Material Issue (Stock Entry.asset_repair = the repair) from the
spare store, so the store stock drops and every needle change stays on
the machine's repair history.

Accounting (ERPNext v15 asset_repair.py): with Capitalize Repair Cost OFF
the Asset itself is NOT saved — no change to its value or depreciation
schedule and no GL entry from the repair. Only the Material Issue posts.
We always leave Capitalize Repair Cost off: needles and sinkers are
running consumables, not improvements to the machine.

Machine -> Asset: each knitting Workstation (SJ.., IL.., FK..) carries the
Asset it stands for in the custom field Workstation.custom_asset. The page
lets a user link an asset the first time a machine is used; changing an
existing link needs MANAGER_ROLES.

Permissions: the Asset Repair is inserted / submitted with
ignore_permissions (access is controlled by the "spares-issue" Knit App
Page), but ERPNext inserts the Material Issue inside the repair's
before_submit as the logged-in user, so that user needs Stock Entry
create + submit (e.g. Stock User). We check that first and fail with a
readable message instead of a half-way PermissionError.

Batch-tracked needles: no Serial and Batch Bundle is set on the consumed
rows; Stock Settings "auto create serial and batch bundle for outward"
(FIFO) picks the batches when the Material Issue is submitted.

RECEIVER ACKNOWLEDGEMENT
------------------------
An issue is not posted until the person receiving the needles / sinkers
confirms it on their own login:

  1. issue_spares   The storekeeper picks a Receiver (an ERP user). The Asset
                    Repair is saved as a DRAFT with custom_ack_status
                    "Pending" -- no stock moves yet. The receiver gets a push.
  2. acknowledge_issue
                    Only that receiver can acknowledge. Stock is re-checked,
                    the repair is marked Completed and submitted, and ERPNext
                    posts the Material Issue (MI/<yy>/) at that moment.
     reject_issue   The receiver rejects with a reason; nothing is posted.
     withdraw_issue The storekeeper withdraws a still-pending issue.

The submit on acknowledgement runs as the storekeeper who raised the issue
(frappe.set_user, restored in `finally`): ERPNext inserts the Material
Issue as the session user, receivers are operators who normally don't have
Stock Entry create + submit, and it is the store that issues the stock.
The receiver and the time of acknowledgement are recorded on the repair
(custom_receiver, custom_acknowledged_on).

OIL ISSUE
---------
The Oil Issue page (api/oil_issue.py) uses this same flow for knitting / cone
oil from the same store: every function here takes a KIND config (NEEDLE or
OIL) and the whitelisted methods of each module pass their own. Asset
Repair.custom_issue_type ("Needle / Sinker" / "Oil") keeps each page's
pending and recent lists to its own issues. Oil quantities may be decimals
(Litre / Kgs); needle / sinker quantities stay whole pieces.
"""
import json
import re

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, now_datetime

from pranera_knit.page_access import denied_pages

PAGE_KEY = "spares-issue"
SOURCE_WAREHOUSE = "NAP_E1/FF/SPARE STORE  - PSS"
COMPANY = "Pranera Services and Solutions Pvt. Ltd.,"
COST_CENTER = "Knitting Unit - PSS"
SPARE_ITEM_PREFIXES = ("SPARES/KNIT MAC NEEDLE/", "SPARES/KNIT MAC SINKER/")
SPARE_ITEM_PATTERNS = tuple(p + "%" for p in SPARE_ITEM_PREFIXES)
MACHINE_RE = re.compile(r"^(SJ|IL|FK)\d", re.IGNORECASE)
MACHINE_ASSET_CATEGORIES = (
    "PLANT & MACHINERY/CIRCULAR KNITTING MACHINE",
    "PLANT & MACHINERY/FLAT BED KNITTING MACHINE",
)
MANAGER_ROLES = {"System Manager", "Manufacturing Manager", "Stock Manager"}
ACK_PENDING, ACK_DONE, ACK_REJECTED, ACK_WITHDRAWN = "Pending", "Acknowledged", "Rejected", "Withdrawn"
ACK_FIELDS = ("custom_receiver", "custom_ack_status", "custom_acknowledged_on", "custom_ack_remarks")
SKIP_RECEIVERS = {"Administrator", "Guest"}
REASONS = [
    "Needle breakage",
    "Sinker breakage",
    "Needle and sinker breakage",
    "Track / design change",
    "Preventive replacement",
    "Other",
]
ISSUE_TYPE_FIELD = "custom_issue_type"


# ── what each page issues ─────────────────────────────────────────────────
# item_sql: condition on `tabItem` aliased `i` selecting the page's items.

NEEDLE = frappe._dict(
    issue_type="Needle / Sinker",
    page_key=PAGE_KEY,
    path="/knit-app/spares-issue",
    title="Needle / Sinker Issue",
    what="needles / sinkers",
    what_one="Needle / sinker",
    what_cap="Needles / sinkers",
    tag="spares-ack",
    reasons=REASONS,
    default_reason="Needle / sinker replacement",
    whole_qty=True,
    item_sql="(i.name LIKE %s OR i.name LIKE %s)",
    item_args=SPARE_ITEM_PATTERNS,
    item_error="{0} is not a knitting needle / sinker item",
)

# Knitting / cone oils kept in the spare store: an item whose name, code or
# item group has the word OIL (CHEM00063 TIXO STAINLESS CO 22 (KNITTING OIL),
# CHEM00214 PAN OIL-SPECIAL-KNT-22, CHEM00268 SPRITAN 70 in CHEM/CONE OIL...).
# "(^|[^A-Z])OIL" skips COIL / FOIL / BOIL.
OIL = frappe._dict(
    issue_type="Oil",
    page_key="oil-issue",
    path="/knit-app/oil-issue",
    title="Oil Issue",
    what="oil",
    what_one="Oil",
    what_cap="Oil",
    tag="oil-ack",
    reasons=[
        "Daily oiling",
        "Oil top-up",
        "Oil change",
        "Leak / spill",
        "Other",
    ],
    default_reason="Oil issue",
    whole_qty=False,
    item_sql="(UPPER(i.item_name) REGEXP %s OR UPPER(i.name) REGEXP %s OR UPPER(i.item_group) REGEXP %s)",
    item_args=("(^|[^A-Z])OIL", "(^|[^A-Z])OIL", "(^|[^A-Z])OIL"),
    item_error="{0} is not an oil item",
)

QTY_PRECISION = 3


# ── helpers ───────────────────────────────────────────────────────────────

def _check_page_access(kind=NEEDLE):
    if kind.page_key in denied_pages():
        frappe.throw(_("You do not have access to the {0} page.").format(kind.title),
                     frappe.PermissionError)


def _is_manager():
    return bool(MANAGER_ROLES & set(frappe.get_roles()))


def _spare_condition(alias=""):
    col = f"{alias}item_code" if alias else "item_code"
    return "(" + " OR ".join(f"{col} LIKE %s" for _p in SPARE_ITEM_PATTERNS) + ")"


def _kind(item_code):
    # Item codes look like "SPARES/KNIT MAC SINKER/002": "SINKER" follows a
    # space, not a slash, so match the word before the last "/" instead of
    # "/SINKER/" (which never matched and made every sinker a needle).
    return "Sinker" if _SINKER_RE.search(item_code or "") else "Needle"


_SINKER_RE = re.compile(r"\bSINKER\s*/", re.IGNORECASE)


def _item_kind(kind, item_code):
    return _kind(item_code) if kind is NEEDLE else "Oil"


def _has_custom_field(dt, fieldname):
    return bool(frappe.get_meta(dt).has_field(fieldname))


def _has_issue_type():
    return _has_custom_field("Asset Repair", ISSUE_TYPE_FIELD)


def _type_filter(kind):
    """Asset Repair filter for this page's issues. Issues from before the
    Issue Type field existed (blank) are needle / sinker issues."""
    if not _has_issue_type():
        return {} if kind is NEEDLE else {"name": ["is", "not set"]}
    if kind is NEEDLE:
        return {ISSUE_TYPE_FIELD: ["not in", [OIL.issue_type]]}
    return {ISSUE_TYPE_FIELD: kind.issue_type}


def _issue_type_of(row):
    return (row.get(ISSUE_TYPE_FIELD) or NEEDLE.issue_type) if row else None


def _machine_rows():
    fields = ["name", "warehouse", "workstation_type", "status"]
    has_asset = _has_custom_field("Workstation", "custom_asset")
    if has_asset:
        fields.append("custom_asset")
    rows = [w for w in frappe.get_all("Workstation", fields=fields, order_by="name asc", limit_page_length=0)
            if MACHINE_RE.match(w.name or "")]
    asset_names = {}
    asset_ids = [w.custom_asset for w in rows if has_asset and w.get("custom_asset")]
    if asset_ids:
        asset_names = dict(frappe.get_all("Asset", filters={"name": ["in", asset_ids]},
                                          fields=["name", "asset_name"], as_list=True))
    out = []
    for w in rows:
        asset = w.get("custom_asset") if has_asset else None
        out.append({
            "workstation": w.name,
            "warehouse": w.warehouse,
            "workstation_type": w.workstation_type,
            "status": w.status,
            "asset": asset,
            "asset_name": asset_names.get(asset) if asset else None,
        })
    return out


def _stock_rows(warehouse, kind=NEEDLE):
    return frappe.db.sql(
        f"""
        SELECT b.item_code, i.item_name, i.stock_uom, i.has_batch_no,
               b.actual_qty AS qty, b.valuation_rate
        FROM `tabBin` b
        JOIN `tabItem` i ON i.name = b.item_code
        WHERE b.warehouse = %s
          AND b.actual_qty > 0
          AND i.disabled = 0
          AND {kind.item_sql}
        ORDER BY b.item_code
        """,
        (warehouse, *kind.item_args),
        as_dict=True,
    )


def _valid_item_codes(kind, codes):
    if not codes:
        return set()
    return set(frappe.db.sql_list(
        f"SELECT i.name FROM `tabItem` i WHERE i.name IN %s AND {kind.item_sql}",
        (tuple(codes), *kind.item_args),
    ))


def _ack_ready():
    meta = frappe.get_meta("Asset Repair")
    if not all(meta.has_field(f) for f in ACK_FIELDS):
        frappe.throw(_("Acknowledgement fields on Asset Repair are missing — run bench migrate."))


def _full_name(user):
    return frappe.db.get_value("User", user, "full_name") or user


def _page_roles(kind=NEEDLE):
    """Roles required for the page (empty set = open to all)."""
    if not frappe.db.exists("DocType", "Knit App Page"):
        return set()
    return set(frappe.get_all("Knit App Page Role",
                              filters={"parenttype": "Knit App Page", "parent": kind.page_key},
                              pluck="role"))


def _receiver_candidates(txt=None, limit=20, kind=NEEDLE):
    """Enabled system users who can open this page (so they can acknowledge)."""
    filters = {"enabled": 1, "user_type": "System User", "name": ["not in", list(SKIP_RECEIVERS)]}
    or_filters = None
    if txt:
        or_filters = {"name": ["like", f"%{txt}%"], "full_name": ["like", f"%{txt}%"]}
    need = _page_roles(kind)
    if need:
        allowed = set(frappe.get_all("Has Role",
                                     filters={"parenttype": "User", "role": ["in", list(need | {"System Manager"})]},
                                     pluck="parent", distinct=True))
        if not allowed:
            return []
        filters["name"] = ["in", list(allowed - SKIP_RECEIVERS)]
    return frappe.get_all("User", filters=filters, or_filters=or_filters,
                          fields=["name", "full_name"], order_by="full_name asc",
                          limit_page_length=cint(limit) or 20)


def _validate_receiver(receiver, kind=NEEDLE):
    if not receiver:
        frappe.throw(_("Pick the receiver who will acknowledge this issue"))
    if receiver == frappe.session.user:
        frappe.throw(_("The receiver must be someone else — you can't acknowledge your own issue"))
    if receiver in SKIP_RECEIVERS or not frappe.db.get_value(
            "User", {"name": receiver, "enabled": 1, "user_type": "System User"}, "name"):
        frappe.throw(_("Receiver {0} is not an active ERP user").format(receiver))
    if kind.page_key in denied_pages(receiver):
        frappe.throw(_("{0} can't open the {1} page, so they can't acknowledge. "
                       "Pick someone else or ask the admin to give them access.")
                     .format(_full_name(receiver), kind.title))


def _check_stock(merged, warehouse, kind=NEEDLE):
    stock = {r.item_code: r for r in _stock_rows(warehouse, kind)}
    for code, qty in merged.items():
        available = flt(stock[code].qty) if code in stock else 0
        if qty > available:
            frappe.throw(_("{0}: only {1} in {2}, cannot issue {3}")
                         .format(code, frappe.format(available), warehouse, frappe.format(qty)))
    return stock


def _repair_items(names):
    out = {}
    for it in frappe.get_all("Asset Repair Consumed Item",
                             filters={"parent": ["in", names], "parenttype": "Asset Repair"},
                             fields=["parent", "item_code", "consumed_quantity", "warehouse", "valuation_rate"],
                             order_by="idx asc"):
        out.setdefault(it.parent, []).append({"item_code": it.item_code, "qty": flt(it.consumed_quantity),
                                              "warehouse": it.warehouse, "rate": flt(it.valuation_rate)})
    return out


def _uoms(codes):
    codes = list({c for c in codes if c})
    if not codes:
        return {}
    return dict(frappe.get_all("Item", filters={"name": ["in", codes]}, fields=["name", "stock_uom"], as_list=True))


def _add_uoms(item_lists):
    uoms = _uoms(it["item_code"] for items in item_lists for it in items)
    for items in item_lists:
        for it in items:
            it["uom"] = uoms.get(it["item_code"])


def _load_pending(asset_repair, statuses=(ACK_PENDING,), kind=NEEDLE):
    """Lock and return a draft issue of this page in one of `statuses`."""
    _ack_ready()
    fields = ["name", "docstatus", "owner", "stock_consumption", "custom_receiver", "custom_ack_status",
              "custom_workstation"]
    if _has_issue_type():
        fields.append(ISSUE_TYPE_FIELD)
    row = frappe.db.get_value("Asset Repair", asset_repair, fields, as_dict=True, for_update=True)
    if not row or not row.stock_consumption or not row.custom_ack_status \
            or (_has_issue_type() and _issue_type_of(row) != kind.issue_type):
        frappe.throw(_("{0} is not an issue from the {1} page").format(asset_repair, kind.title))
    if row.docstatus != 0 or row.custom_ack_status not in statuses:
        frappe.throw(_("{0} is already {1}").format(
            asset_repair, row.custom_ack_status if row.docstatus == 0 else _("posted")))
    return row


def _notify(users, title, body, workstation=None, ref=None, tag=None, kind=NEEDLE):
    try:
        from pranera_knit.push import send
        path = kind.path + (f"?machine={workstation}" if workstation else "")
        send(users, title, body, path, tag=tag, ref=ref)
    except Exception:
        frappe.log_error(title=f"{kind.title} push could not be queued")


def _short(code):
    return re.sub(r"^(SPARES/KNIT MAC |CHEM\d+/)", "", code or "")


def _fmt_qty(q):
    q = flt(q, QTY_PRECISION)
    return str(int(q)) if q == int(q) else f"{q:g}"


def _pending_rows(filters):
    fields = ["name", "asset", "asset_name", "custom_workstation", "description", "actions_performed",
              "owner", "creation", "custom_receiver", "custom_ack_status", "custom_ack_remarks",
              "total_repair_cost"]
    rows = frappe.get_all("Asset Repair", filters=filters, fields=fields,
                          order_by="creation desc", limit_page_length=50)
    items = _repair_items([r.name for r in rows]) if rows else {}
    names = {}
    for r in rows:
        for u in (r.owner, r.custom_receiver):
            if u and u not in names:
                names[u] = _full_name(u)
        r["workstation"] = r.custom_workstation
        r["items"] = items.get(r.name, [])
        r["issued_by"] = names.get(r.owner)
        r["receiver_name"] = names.get(r.custom_receiver)
        r["total_value"] = sum(i["qty"] * i["rate"] for i in r["items"])
    _add_uoms([r["items"] for r in rows])
    return rows


# ── shared implementation (KIND = NEEDLE or OIL) ──────────────────────────

def setup_for(kind):
    """Machines (with their linked asset), reasons and the source warehouse."""
    _check_page_access(kind)
    return {
        "source_warehouse": SOURCE_WAREHOUSE,
        "machines": _machine_rows(),
        "reasons": kind.reasons,
        "can_change_asset": _is_manager(),
        "user": frappe.session.user,
        "can_issue": bool(frappe.has_permission("Stock Entry", "create")
                          and frappe.has_permission("Stock Entry", "submit")),
        "issue_type": kind.issue_type,
        "whole_qty": kind.whole_qty,
    }


def stock_for(kind, warehouse=None):
    """The page's items in stock in the source warehouse."""
    _check_page_access(kind)
    warehouse = warehouse or SOURCE_WAREHOUSE
    rows = _stock_rows(warehouse, kind)
    for r in rows:
        r["kind"] = _item_kind(kind, r.item_code)
        r["qty"] = flt(r.qty)
        r["valuation_rate"] = flt(r.valuation_rate, 4)
    return {"warehouse": warehouse, "items": rows}


def search_assets_for(kind, txt=None):
    """Knitting machine assets, with the workstation each is already linked to."""
    _check_page_access(kind)
    filters = {"docstatus": 1, "asset_category": ["in", MACHINE_ASSET_CATEGORIES],
               "status": ["not in", ["Sold", "Scrapped"]]}
    or_filters = None
    if txt:
        or_filters = {"name": ["like", f"%{txt}%"], "asset_name": ["like", f"%{txt}%"]}
    assets = frappe.get_all(
        "Asset", filters=filters, or_filters=or_filters,
        fields=["name", "asset_name", "location", "asset_category"],
        order_by="name asc", limit_page_length=200,
    )
    linked = {}
    if _has_custom_field("Workstation", "custom_asset"):
        for w in frappe.get_all("Workstation", filters={"custom_asset": ["is", "set"]},
                                fields=["name", "custom_asset"]):
            linked[w.custom_asset] = w.name
    for a in assets:
        a["linked_workstation"] = linked.get(a.name)
    return assets


def link_asset_for(kind, workstation, asset):
    """Set Workstation.custom_asset. First link: anyone with page access;
    changing an existing link: MANAGER_ROLES only."""
    _check_page_access(kind)
    if not _has_custom_field("Workstation", "custom_asset"):
        frappe.throw(_("Custom field Workstation.custom_asset is missing — run bench migrate."))
    if not MACHINE_RE.match(workstation or "") or not frappe.db.exists("Workstation", workstation):
        frappe.throw(_("Workstation {0} not found").format(workstation))
    if not frappe.db.exists("Asset", {"name": asset, "docstatus": 1}):
        frappe.throw(_("Asset {0} not found or not submitted").format(asset))

    current = frappe.db.get_value("Workstation", workstation, "custom_asset")
    if current and current != asset and not _is_manager():
        frappe.throw(_("{0} is already linked to asset {1}. Ask a manager to change it.")
                     .format(workstation, current))
    other = frappe.db.get_value("Workstation", {"custom_asset": asset, "name": ["!=", workstation]}, "name")
    if other:
        frappe.throw(_("Asset {0} is already linked to {1}.").format(asset, other))

    frappe.db.set_value("Workstation", workstation, "custom_asset", asset)
    return {"workstation": workstation, "asset": asset,
            "asset_name": frappe.db.get_value("Asset", asset, "asset_name")}


def recent_for(kind, workstation=None, limit=15):
    """This page's recent posted issues, newest first."""
    _check_page_access(kind)
    has_ws = _has_custom_field("Asset Repair", "custom_workstation")
    filters = {"stock_consumption": 1, "docstatus": 1, **_type_filter(kind)}
    if workstation:
        if has_ws:
            filters["custom_workstation"] = workstation
        else:
            asset = frappe.db.get_value("Workstation", workstation, "custom_asset") \
                if _has_custom_field("Workstation", "custom_asset") else None
            if not asset:
                return {"issues": [], "frequent_items": []}
            filters["asset"] = asset
    fields = ["name", "asset", "asset_name", "completion_date", "description",
              "total_repair_cost", "owner"]
    if has_ws:
        fields.append("custom_workstation")
    has_ack = _has_custom_field("Asset Repair", "custom_receiver")
    if has_ack:
        fields += ["custom_receiver", "custom_acknowledged_on"]
    repairs = frappe.get_all("Asset Repair", filters=filters, fields=fields,
                             order_by="completion_date desc, creation desc",
                             limit_page_length=cint(limit) or 15)
    names = [r.name for r in repairs]
    items_by_repair, stock_entries = {}, {}
    if names:
        for it in frappe.get_all("Asset Repair Consumed Item",
                                 filters={"parent": ["in", names], "parenttype": "Asset Repair"},
                                 fields=["parent", "item_code", "consumed_quantity"],
                                 order_by="idx asc"):
            items_by_repair.setdefault(it.parent, []).append(
                {"item_code": it.item_code, "qty": flt(it.consumed_quantity)})
        for se in frappe.get_all("Stock Entry", filters={"asset_repair": ["in", names], "docstatus": 1},
                                 fields=["name", "asset_repair"]):
            stock_entries[se.asset_repair] = se.name
    user_names = {}
    for r in repairs:
        if r.owner not in user_names:
            user_names[r.owner] = frappe.db.get_value("User", r.owner, "full_name") or r.owner
        r["items"] = items_by_repair.get(r.name, [])
        r["stock_entry"] = stock_entries.get(r.name)
        r["issued_by"] = user_names[r.owner]
        r["workstation"] = r.get("custom_workstation")
        receiver = r.get("custom_receiver")
        if receiver and receiver not in user_names:
            user_names[receiver] = _full_name(receiver)
        r["received_by"] = user_names.get(receiver) if receiver else None
        r["acknowledged_on"] = r.get("custom_acknowledged_on")
    _add_uoms([r["items"] for r in repairs])

    frequent = []
    if workstation:
        counts = {}
        for r in repairs:
            for it in r["items"]:
                counts[it["item_code"]] = counts.get(it["item_code"], 0) + 1
        frequent = [k for k, _v in sorted(counts.items(), key=lambda kv: -kv[1])][:8]
    return {"issues": repairs, "frequent_items": frequent}


def receivers_for(kind, txt=None):
    """Users who can receive (and acknowledge) an issue: enabled system users
    with access to this page, minus the current user."""
    _check_page_access(kind)
    return [u for u in _receiver_candidates(txt, limit=500, kind=kind) if u.name != frappe.session.user]


def issue_for(kind, workstation, items, receiver=None, asset=None, reason=None, remarks=None,
              failure_date=None, warehouse=None):
    """Save a DRAFT Asset Repair (stock consumption) for the machine, waiting
    for `receiver` to acknowledge it. No stock moves until then.

    items: JSON list of {item_code, qty}
    Returns {asset_repair, status, receiver, receiver_name, total_value}.
    """
    _check_page_access(kind)
    _ack_ready()
    if not (frappe.has_permission("Stock Entry", "create") and frappe.has_permission("Stock Entry", "submit")):
        frappe.throw(_("You need permission to create and submit Stock Entries (e.g. the Stock User role) "
                       "to issue {0}. Please ask the ERP admin.").format(kind.what), frappe.PermissionError)
    if kind is not NEEDLE and not _has_issue_type():
        frappe.throw(_("Field Asset Repair.custom_issue_type is missing — run bench migrate."))
    _validate_receiver(receiver, kind)

    warehouse = warehouse or SOURCE_WAREHOUSE
    if not MACHINE_RE.match(workstation or "") or not frappe.db.exists("Workstation", workstation):
        frappe.throw(_("Select a knitting machine"))

    linked = frappe.db.get_value("Workstation", workstation, "custom_asset") \
        if _has_custom_field("Workstation", "custom_asset") else None
    asset = linked or asset
    if not asset:
        frappe.throw(_("{0} is not linked to an Asset yet. Link the machine's asset first.").format(workstation))
    if linked and asset != linked:
        frappe.throw(_("{0} is linked to asset {1}").format(workstation, linked))
    asset_doc = frappe.db.get_value("Asset", asset, ["name", "docstatus", "status", "cost_center", "company"],
                                    as_dict=True)
    if not asset_doc or asset_doc.docstatus != 1:
        frappe.throw(_("Asset {0} not found or not submitted").format(asset))
    if asset_doc.status in ("Sold", "Scrapped"):
        frappe.throw(_("Asset {0} is {1}").format(asset, asset_doc.status))

    if isinstance(items, str):
        items = json.loads(items)
    merged = {}
    for row in items or []:
        code = (row.get("item_code") or "").strip()
        qty = flt(row.get("qty"), QTY_PRECISION)
        if not code or qty <= 0:
            continue
        merged[code] = flt(merged.get(code, 0) + qty, QTY_PRECISION)
    if not merged:
        frappe.throw(_("Add at least one item with a quantity"))
    valid = _valid_item_codes(kind, merged.keys())
    for code in merged:
        if code not in valid:
            frappe.throw(_(kind.item_error).format(code))
    if kind.whole_qty:
        for code, qty in merged.items():
            if qty != int(qty):
                frappe.throw(_("{0}: quantity must be a whole number of pieces").format(code))
    stock = _check_stock(merged, warehouse, kind)

    when = get_datetime(failure_date) if failure_date else now_datetime()
    now = now_datetime()
    if when > now:
        when = now
    reason = reason if reason in kind.reasons else (reason or kind.default_reason)
    receiver_name = _full_name(receiver)
    lines = [f"{reason} on {workstation}"]
    if remarks:
        lines.append(remarks.strip())
    lines.append(f"Issued from Knit App by {_full_name(frappe.session.user)} to {receiver_name}")

    uoms = {c: stock[c].stock_uom for c in merged}
    summary = ", ".join(f"{c} × {_fmt_qty(q)}" + ("" if kind.whole_qty else f" {uoms.get(c) or ''}".rstrip())
                        for c, q in merged.items())
    repair = frappe.get_doc({
        "doctype": "Asset Repair",
        "asset": asset,
        "company": asset_doc.company or COMPANY,
        "failure_date": when,
        "repair_status": "Pending",
        "cost_center": COST_CENTER if frappe.db.exists("Cost Center", COST_CENTER) else asset_doc.cost_center,
        "stock_consumption": 1,
        "capitalize_repair_cost": 0,
        "description": "\n".join(lines),
        "actions_performed": ("Replaced: " if kind is NEEDLE else "Issued: ") + summary,
        "custom_receiver": receiver,
        "custom_ack_status": ACK_PENDING,
        "stock_items": [
            {"item_code": code, "warehouse": warehouse, "consumed_quantity": qty,
             "valuation_rate": flt(stock[code].valuation_rate)}
            for code, qty in merged.items()
        ],
    })
    if _has_custom_field("Asset Repair", "custom_workstation"):
        repair.custom_workstation = workstation
    if _has_issue_type():
        repair.set(ISSUE_TYPE_FIELD, kind.issue_type)
    repair.flags.ignore_permissions = True
    repair.insert()

    _notify([receiver], f"{kind.what_cap} to acknowledge",
            f"{_full_name(frappe.session.user)} issued "
            + ", ".join(f"{_short(c)} × {_fmt_qty(q)}" + ("" if kind.whole_qty else f" {uoms.get(c) or ''}".rstrip())
                        for c, q in merged.items())
            + f" for {workstation}. Open the app to acknowledge.",
            workstation=workstation, ref=("Asset Repair", repair.name), tag=f"{kind.tag}:{repair.name}", kind=kind)

    return {
        "asset_repair": repair.name,
        "status": ACK_PENDING,
        "receiver": receiver,
        "receiver_name": receiver_name,
        "total_value": flt(sum(flt(stock[c].valuation_rate) * q for c, q in merged.items()), 2),
        "asset": asset,
        "workstation": workstation,
    }


def pending_for(kind, workstation=None):
    """Draft issues waiting for acknowledgement: `for_me` (I'm the receiver),
    `sent_by_me` (I issued them; also the ones rejected back to me)."""
    _check_page_access(kind)
    if not _has_custom_field("Asset Repair", "custom_ack_status"):
        return {"for_me": [], "sent_by_me": []}
    me = frappe.session.user
    base = {"docstatus": 0, "stock_consumption": 1, **_type_filter(kind)}
    if workstation:
        base["custom_workstation"] = workstation
    for_me = _pending_rows({**base, "custom_ack_status": ACK_PENDING, "custom_receiver": me})
    sent = _pending_rows({**base, "custom_ack_status": ["in", [ACK_PENDING, ACK_REJECTED]], "owner": me})
    return {"for_me": for_me, "sent_by_me": sent}


def acknowledge_for(kind, asset_repair):
    """Receiver confirms they got the items: the repair is submitted and
    ERPNext posts the Material Issue now."""
    _check_page_access(kind)
    row = _load_pending(asset_repair, kind=kind)
    me = frappe.session.user
    if row.custom_receiver != me:
        frappe.throw(_("Only {0} can acknowledge {1}").format(_full_name(row.custom_receiver), asset_repair),
                     frappe.PermissionError)

    repair = frappe.get_doc("Asset Repair", asset_repair)
    merged = {}
    for it in repair.stock_items:
        merged[it.item_code] = merged.get(it.item_code, 0) + flt(it.consumed_quantity)
    warehouse = repair.stock_items[0].warehouse if repair.stock_items else SOURCE_WAREHOUSE
    _check_stock(merged, warehouse, kind)

    issuer = row.owner
    if not frappe.db.get_value("User", {"name": issuer, "enabled": 1}, "name"):
        frappe.throw(_("{0}, who raised this issue, is no longer an active user. Ask the store to raise it again.")
                     .format(issuer))

    now = now_datetime()
    repair.repair_status = "Completed"
    repair.completion_date = now
    repair.custom_ack_status = ACK_DONE
    repair.custom_acknowledged_on = now
    repair.description = (repair.description or "") + f"\nAcknowledged by {_full_name(me)} on {now:%d-%m-%Y %H:%M}"
    repair.flags.ignore_permissions = True

    # Post as the storekeeper who raised it (see module docstring).
    frappe.flags.knit_spares_issue = True
    frappe.set_user(issuer)
    try:
        if not (frappe.has_permission("Stock Entry", "create") and frappe.has_permission("Stock Entry", "submit")):
            frappe.throw(_("{0}, who raised this issue, no longer has permission to post Stock Entries. "
                           "Ask the ERP admin.").format(_full_name(issuer)))
        repair.submit()
    finally:
        frappe.set_user(me)
        frappe.flags.knit_spares_issue = False

    stock_entry = frappe.db.get_value("Stock Entry", {"asset_repair": repair.name, "docstatus": 1}, "name")
    _notify([issuer], f"{kind.what_cap} acknowledged",
            f"{_full_name(me)} acknowledged {repair.name} for {row.custom_workstation}"
            + (f" — {stock_entry} posted." if stock_entry else "."),
            workstation=row.custom_workstation, ref=("Asset Repair", repair.name),
            tag=f"{kind.tag}:{repair.name}", kind=kind)
    return {
        "asset_repair": repair.name,
        "status": ACK_DONE,
        "stock_entry": stock_entry,
        "total_value": flt(repair.total_repair_cost, 2),
        "workstation": row.custom_workstation,
    }


def reject_for(kind, asset_repair, remarks=None):
    """Receiver says they did not get these items. Nothing is posted."""
    _check_page_access(kind)
    row = _load_pending(asset_repair, kind=kind)
    me = frappe.session.user
    if row.custom_receiver != me:
        frappe.throw(_("Only {0} can reject {1}").format(_full_name(row.custom_receiver), asset_repair),
                     frappe.PermissionError)
    remarks = (remarks or "").strip()
    if not remarks:
        frappe.throw(_("Say why you are rejecting it"))
    frappe.db.set_value("Asset Repair", asset_repair, {
        "custom_ack_status": ACK_REJECTED,
        "custom_ack_remarks": remarks,
        "custom_acknowledged_on": now_datetime(),
    })
    _notify([row.owner], f"{kind.what_one} issue rejected",
            f"{_full_name(me)} rejected {asset_repair} for {row.custom_workstation}: {remarks}",
            workstation=row.custom_workstation, ref=("Asset Repair", asset_repair),
            tag=f"{kind.tag}:{asset_repair}", kind=kind)
    return {"asset_repair": asset_repair, "status": ACK_REJECTED}


def withdraw_for(kind, asset_repair):
    """The storekeeper takes back an issue that is still pending (or clears one
    the receiver rejected). Nothing is posted."""
    _check_page_access(kind)
    row = _load_pending(asset_repair, statuses=(ACK_PENDING, ACK_REJECTED), kind=kind)
    if row.owner != frappe.session.user and not _is_manager():
        frappe.throw(_("Only the person who raised {0} can withdraw it").format(asset_repair),
                     frappe.PermissionError)
    frappe.db.set_value("Asset Repair", asset_repair, {
        "custom_ack_status": ACK_WITHDRAWN,
        "custom_ack_remarks": f"Withdrawn by {_full_name(frappe.session.user)}",
    })
    if row.custom_ack_status == ACK_PENDING:
        _notify([row.custom_receiver], f"{kind.what_one} issue withdrawn",
                f"{asset_repair} for {row.custom_workstation} was withdrawn — no need to acknowledge it.",
                workstation=row.custom_workstation, ref=("Asset Repair", asset_repair),
                tag=f"{kind.tag}:{asset_repair}", kind=kind)
    return {"asset_repair": asset_repair, "status": ACK_WITHDRAWN}


# ── Needle / Sinker Issue page (whitelisted) ──────────────────────────────

@frappe.whitelist()
def get_setup():
    return setup_for(NEEDLE)


@frappe.whitelist()
def get_spare_stock(warehouse=None):
    return stock_for(NEEDLE, warehouse)


@frappe.whitelist()
def search_assets(txt=None):
    return search_assets_for(NEEDLE, txt)


@frappe.whitelist()
def link_asset(workstation, asset):
    return link_asset_for(NEEDLE, workstation, asset)


@frappe.whitelist()
def get_recent_issues(workstation=None, limit=15):
    return recent_for(NEEDLE, workstation, limit)


@frappe.whitelist()
def search_receivers(txt=None):
    return receivers_for(NEEDLE, txt)


@frappe.whitelist()
def issue_spares(workstation, items, receiver=None, asset=None, reason=None, remarks=None, failure_date=None,
                 warehouse=None):
    return issue_for(NEEDLE, workstation, items, receiver=receiver, asset=asset, reason=reason,
                     remarks=remarks, failure_date=failure_date, warehouse=warehouse)


@frappe.whitelist()
def get_pending_issues(workstation=None):
    return pending_for(NEEDLE, workstation)


@frappe.whitelist()
def acknowledge_issue(asset_repair):
    return acknowledge_for(NEEDLE, asset_repair)


@frappe.whitelist()
def reject_issue(asset_repair, remarks=None):
    return reject_for(NEEDLE, asset_repair, remarks)


@frappe.whitelist()
def withdraw_issue(asset_repair):
    return withdraw_for(NEEDLE, asset_repair)
