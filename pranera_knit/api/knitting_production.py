"""
pranera_knit/api/knitting_production.py
Whitelisted method behind the knit-app "Knitting Production" report.

One row per knitting machine for a production date: kgs knitted in the day
and night shift, and needles broken in each shift.

SHIFTS (time windows, not the Roll.shift field)
-----------------------------------------------
A production date D runs from D 08:30 to D+1 08:30:

    Day shift    D 08:30  ->  D 20:30
    Night shift  D 20:30  ->  D+1 08:30

A roll counts in the shift its End Roll time (Roll.end_time) falls in. This
reproduces the hand-made daily sheet the floor used. Rolls with no end time
(entered on Create Rolls) count on their Roll.datetime date, in the shift
Roll.shift names. Otherwise Roll.shift (1 = day,
2 = night) is not used: rolls running across a shift change keep the shift
of the job card they started on, so near 08:30 / 20:30 it often names the
other shift (e.g. SJ04 on 07-Dec-2026: a "shift 1" roll ended 08:07 next
morning and belongs to that night).

PRODUCTION
----------
Sum of Roll.roll_weight (kgs) per machine; Roll.total_qty (pcs) as well for
flat (FK) machines, which knit collars / cuffs. The machine is the part of
Roll.knitting_machine_no before the first "/" (SJ01/2828/PL -> SJ01). Sample
bits cut from a roll since (Sample Bit Issue) lowered its weight; they were
knitted too, so they are added back.

NEEDLES BROKEN
--------------
Needles issued on the Needle / Sinker Issue page (/knit-app/spares-issue):
submitted Material Issues with Stock Entry.asset_repair set. The Asset Repair
carries the machine (custom_workstation) and when the needle broke
(failure_date), which decides the shift. Only "SPARES/KNIT MAC NEEDLE/" items
count; sinkers are returned separately. Issues booked as "Preventive
replacement" or "Track / design change" are not breakage and are left out.
An issue shows up once it has been acknowledged and posted.
"""
import re
from datetime import datetime, time, timedelta

import frappe
from frappe import _
from frappe.utils import flt, getdate, nowdate

from pranera_knit.page_access import denied_pages
from pranera_knit.sample_bit_events import bits_taken

PAGE_KEY = "knitting-production"
SHIFT_CHANGE = time(8, 30)
SHIFT_HOURS = 12
MACHINE_RE = re.compile(r"^(SJ|IL|FK)(\d+)", re.IGNORECASE)
GROUPS = [
    # (key, title, machine prefixes)
    ("circular", "Circular (SJ / IL)", ("SJ", "IL")),
    ("flat", "Flat (FK)", ("FK",)),
]
NEEDLE_PREFIX = "SPARES/KNIT MAC NEEDLE/"
SINKER_PREFIX = "SPARES/KNIT MAC SINKER/"
NOT_BREAKAGE = ("Preventive replacement", "Track / design change")


def _check_page_access():
    if PAGE_KEY in denied_pages():
        frappe.throw(_("You do not have access to the Knitting Production report."), frappe.PermissionError)


def _code(name):
    """SJ01/2828/PL -> SJ01, or None when it is not a knitting machine."""
    m = MACHINE_RE.match((name or "").strip())
    return f"{m.group(1).upper()}{m.group(2)}" if m else None


def _dia_gg(name):
    """SJ01/2828/PL -> 28/28; FK10/8014/PL/KH -> 80/14."""
    parts = (name or "").split("/")
    seg = parts[1] if len(parts) > 1 else ""
    return f"{seg[:2]}/{seg[2:]}" if len(seg) == 4 and seg.isdigit() else ""


def _sort_key(code):
    m = MACHINE_RE.match(code)
    order = {"SJ": 0, "IL": 1, "FK": 2}
    return (order.get(m.group(1).upper(), 9), int(m.group(2)))


def shift_windows(date):
    d = getdate(date)
    day_start = datetime.combine(d, SHIFT_CHANGE)
    night_start = day_start + timedelta(hours=SHIFT_HOURS)
    night_end = night_start + timedelta(hours=SHIFT_HOURS)
    return day_start, night_start, night_end


def _shift_of(when, night_start):
    return "day" if when < night_start else "night"


def _empty_row(code, workstation):
    return {
        "machine": code,
        "workstation": workstation,
        "dia_gg": _dia_gg(workstation),
        "day_kgs": 0.0, "night_kgs": 0.0,
        "day_pcs": 0, "night_pcs": 0,
        "day_rolls": 0, "night_rolls": 0,
        "day_needles": 0, "night_needles": 0,
        "day_sinkers": 0, "night_sinkers": 0,
    }


@frappe.whitelist()
def get_report(date=None):
    """Knitting production for one production date (see module docstring).

    Returns {date, windows, groups: [{key, title, rows, totals}], totals}.
    """
    _check_page_access()
    date = getdate(date or nowdate())
    day_start, night_start, night_end = shift_windows(date)

    # Machines: every SJ / IL / FK workstation, even when idle that day.
    rows = {}
    for w in frappe.get_all("Workstation", pluck="name", limit_page_length=0):
        code = _code(w)
        if code and code not in rows:
            rows[code] = _empty_row(code, w)

    # Production from Rolls, by End Roll time. Rolls without an end time
    # (entered on Create Rolls) fall back to their date and shift field.
    rolls = frappe.db.sql(
        """
        SELECT name, knitting_machine_no AS machine, end_time, shift, roll_weight, total_qty
        FROM `tabRoll`
        WHERE docstatus < 2
          AND IFNULL(knitting_machine_no, '') != ''
          AND (
                (end_time >= %s AND end_time < %s)
             OR (end_time IS NULL AND `datetime` = %s AND roll_weight > 0)
          )
        """,
        (day_start, night_end, date),
        as_dict=True,
    )
    bits = bits_taken("roll", [r.name for r in rolls])
    for r in rolls:
        code = _code(r.machine)
        if not code:
            continue
        row = rows.setdefault(code, _empty_row(code, r.machine))
        if r.end_time:
            s = _shift_of(r.end_time, night_start)
        else:
            s = "night" if str(r.shift or "").strip() == "2" else "day"
        bit = bits.get(r.name) or {}
        row[f"{s}_kgs"] += flt(r.roll_weight) + flt(bit.get("weight"))
        row[f"{s}_pcs"] += int(flt(r.total_qty) + flt(bit.get("pcs")))
        row[f"{s}_rolls"] += 1

    # Needles / sinkers broken, from the Needle / Sinker Issue Material Issues.
    for n in frappe.db.sql(
        """
        SELECT ar.custom_workstation AS machine, ar.description,
               COALESCE(ar.failure_date, TIMESTAMP(se.posting_date, se.posting_time)) AS broke_on,
               sed.item_code, sed.qty
        FROM `tabStock Entry` se
        JOIN `tabStock Entry Detail` sed ON sed.parent = se.name
        JOIN `tabAsset Repair` ar ON ar.name = se.asset_repair
        WHERE se.docstatus = 1
          AND IFNULL(se.asset_repair, '') != ''
          AND (sed.item_code LIKE %s OR sed.item_code LIKE %s)
          AND COALESCE(ar.failure_date, TIMESTAMP(se.posting_date, se.posting_time)) >= %s
          AND COALESCE(ar.failure_date, TIMESTAMP(se.posting_date, se.posting_time)) < %s
        """,
        (NEEDLE_PREFIX + "%", SINKER_PREFIX + "%", day_start, night_end),
        as_dict=True,
    ):
        if (n.description or "").startswith(NOT_BREAKAGE):
            continue
        code = _code(n.machine)
        if not code:
            continue
        row = rows.setdefault(code, _empty_row(code, n.machine))
        s = _shift_of(n.broke_on, night_start)
        kind = "needles" if (n.item_code or "").startswith(NEEDLE_PREFIX) else "sinkers"
        row[f"{s}_{kind}"] += int(flt(n.qty))

    groups = []
    for key, title, prefixes in GROUPS:
        g_rows = sorted((r for c, r in rows.items() if c.startswith(prefixes)), key=lambda r: _sort_key(r["machine"]))
        for r in g_rows:
            r["day_kgs"] = flt(r["day_kgs"], 2)
            r["night_kgs"] = flt(r["night_kgs"], 2)
            r["total_kgs"] = flt(r["day_kgs"] + r["night_kgs"], 2)
            r["total_pcs"] = r["day_pcs"] + r["night_pcs"]
        groups.append({"key": key, "title": title, "rows": g_rows, "totals": _totals(g_rows)})

    all_rows = [r for g in groups for r in g["rows"]]
    return {
        "date": str(date),
        "windows": {
            "day": [str(day_start), str(night_start)],
            "night": [str(night_start), str(night_end)],
        },
        "groups": groups,
        "totals": _totals(all_rows),
    }


def _totals(rows):
    keys = ("day_kgs", "night_kgs", "total_kgs", "day_pcs", "night_pcs", "total_pcs",
            "day_needles", "night_needles", "day_sinkers", "night_sinkers", "day_rolls", "night_rolls")
    out = {k: sum(r[k] for r in rows) for k in keys}
    for k in ("day_kgs", "night_kgs", "total_kgs"):
        out[k] = flt(out[k], 2)
    out["running"] = sum(1 for r in rows if r["day_rolls"] or r["night_rolls"])
    out["machines"] = len(rows)
    return out
