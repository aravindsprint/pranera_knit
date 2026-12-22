"""
pranera_knit/machine_status_email.py

Machine Status email: how many knitting machines are running / idle, and for
how many days each idle machine has been idle — the same data as the Knit App
"Machine Status" page (api/workstation_status.build_status).

Sent at 9:00 AM and 6:00 PM (hooks.py scheduler_events) to the recipients in
Desk → Machine Status Email Settings, and on demand from the page's "Email"
button (send_now). The email has one section for Fabric (SJ / IL machines)
and one for Collar & Cuff (FK machines), each with its own:

  * counts: total / running / idle with work queued / idle with no WO, and
    running machines with no roll for STALE_HOURS,
  * counts per machine type, when the section has more than one type,
  * running machines with their Work Order and progress,
  * idle machines, longest idle first, with days since their last roll.

A machine is listed once, as running or idle: with every machine repeated in a
full table the email passed Gmail's ~102 KB limit and was clipped. The full
table is in the Excel attachment, one sheet per section.

Days idle = today − date of the last roll knitted on the machine
(workstation_status.idle_days).
"""
import io

import frappe
from frappe import _
from frappe.utils import flt, format_datetime, get_datetime, get_url, now_datetime

from pranera_knit.api import workstation_status as ws

SETTINGS = "Machine Status Email Settings"
STATE_LABEL = {"running": "Running", "idle": "Idle · WO queued", "no_work_order": "Idle · No WO"}
TYPE_ORDER = ("Single Jersey", "Interlock", "Flat Knit", "Other")
# Flat knit machines make collars & cuffs (Pcs), all others fabric (Kgs) — same
# split as workstation_status.UOM_MACHINE_PREFIXES.
COLLAR_CUFF_TYPES = {"Flat Knit"}
FABRIC, COLLAR_CUFF = "Fabric", "Collar & Cuff"
SEND_ROLES = {"System Manager", "Knitting Supervisor", "Manufacturing Manager"}

TH = "border:1px solid #d0d7de;padding:6px 8px;background:#0f172a;color:#fff;text-align:left;font-size:12px"
TD = "border:1px solid #d0d7de;padding:5px 8px;text-align:left;font-size:13px"
TDR = "border:1px solid #d0d7de;padding:5px 8px;text-align:right;font-size:13px"
STATE_STYLE = {
    "running": "background:#dcfce7;color:#166534",
    "idle": "background:#fef3c7;color:#92400e",
    "no_work_order": "background:#fee2e2;color:#991b1b",
}


# ── entry points ─────────────────────────────────────────────────────────

def send_morning():
    _send_scheduled("send_morning")


def send_evening():
    _send_scheduled("send_evening")


def _send_scheduled(slot):
    if not frappe.db.exists("DocType", SETTINGS):
        return
    s = frappe.get_single(SETTINGS)
    if not s.enabled or not s.get(slot):
        return
    recipients = _recipients(s.recipients)
    if recipients:
        send(recipients)


@frappe.whitelist()
def send_now():
    """The Machine Status page's Email button: send it to the list now."""
    if not SEND_ROLES & set(frappe.get_roles()):
        frappe.throw(_("Only supervisors and managers can send the Machine Status email."),
                     frappe.PermissionError)
    recipients = _recipients(frappe.db.get_single_value(SETTINGS, "recipients")
                             if frappe.db.exists("DocType", SETTINGS) else "")
    if not recipients:
        frappe.throw(_("No recipients yet. Add email IDs in Desk → Machine Status Email Settings."))
    send(recipients, now=True)
    return {"recipients": recipients}


def _recipients(text):
    out = []
    for part in (text or "").replace(";", ",").replace("\n", ",").split(","):
        e = part.strip()
        if e and "@" in e and e not in out:
            out.append(e)
    return out


# ── report ───────────────────────────────────────────────────────────────

def build_report():
    """Status of every machine, as the Administrator sees it."""
    user = frappe.session.user
    try:
        frappe.set_user("Administrator")
        data = ws.build_status()
    finally:
        frappe.set_user(user)
    groups = {FABRIC: [], COLLAR_CUFF: []}
    for m in data["machines"]:
        groups[COLLAR_CUFF if m["machine_type"] in COLLAR_CUFF_TYPES else FABRIC].append(m)
    return {
        "generated_at": get_datetime(data["generated_at"]),
        "sections": [_section(title, machines) for title, machines in groups.items()],
    }


def _section(title, machines):
    """Counts, running and idle machines of one section (Fabric / Collar & Cuff)."""
    counts = {"total": len(machines), "running": 0, "idle": 0, "no_work_order": 0, "stale": 0}
    by_type = {}
    for m in machines:
        counts[m["state"]] += 1
        if m["state"] == "running" and (m.get("current") or {}).get("stale"):
            counts["stale"] += 1
        t = by_type.setdefault(m["machine_type"], {"total": 0, "running": 0, "idle": 0, "no_work_order": 0})
        t["total"] += 1
        t[m["state"]] += 1

    idle = [m for m in machines if m["state"] != "running"]
    idle.sort(key=lambda m: (-(m["idle_days"] if m["idle_days"] is not None else 10 ** 6), m["workstation"]))
    return {
        "title": title,
        "machines": machines,
        "counts": counts,
        "by_type": [(t, by_type[t]) for t in TYPE_ORDER if t in by_type],
        "running": [m for m in machines if m["state"] == "running"],
        "idle": idle,
    }


def _days(m):
    if m["state"] == "running":
        return ""
    return "Never knitted" if m["idle_days"] is None else m["idle_days"]


def _last_roll(m):
    return format_datetime(m["last_roll"], "dd-MM-yyyy HH:mm") if m.get("last_roll") else ""


def _next_wo(m):
    return (m.get("upcoming") or [{}])[0].get("work_order") or ""


def _table_rows(machines):
    """Rows of the full table (Excel)."""
    rows = []
    for m in machines:
        c = m.get("current") or {}
        nxt = (m.get("upcoming") or [{}])[0]
        rows.append([
            m["workstation"], m["machine_type"], STATE_LABEL.get(m["state"], m["state"]),
            c.get("work_order") or "", c.get("item_code") or "", c.get("item_name") or "",
            c.get("uom") or nxt.get("uom") or "",
            flt(c.get("qty")) if c else "", flt(c.get("produced_qty")) if c else "",
            flt(c.get("pending_qty")) if c else "", c.get("progress_pct") if c else "",
            _next_wo(m), _last_roll(m),
            _days(m),
        ])
    return rows


HEADERS = ["Machine", "Machine Type", "Status", "Running WO", "Item Code", "Item Name", "UOM",
           "To Manufacture", "Produced", "Pending", "Progress %", "Next Queued WO", "Last Roll",
           "Days Idle"]


def _excel(report):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    def sheet(title, headers, rows, widths):
        sh = wb.create_sheet(title)
        sh.append(headers)
        for cell in sh[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="0F172A")
        for r in rows:
            sh.append(r)
        for i, w in enumerate(widths):
            sh.column_dimensions[chr(65 + i)].width = w
        sh.freeze_panes = "A2"

    wb = Workbook()
    wb.remove(wb.active)
    for s in report["sections"]:
        sheet(s["title"], HEADERS, _table_rows(s["machines"]),
              [18, 14, 18, 14, 26, 48, 7, 14, 11, 11, 11, 16, 17, 14])
    for s in report["sections"]:
        sheet(f"{s['title']} - Idle",
              ["Machine", "Machine Type", "Status", "Days Idle", "Last Roll", "Next Queued WO"],
              [[m["workstation"], m["machine_type"], STATE_LABEL[m["state"]], _days(m),
                _last_roll(m), _next_wo(m)] for m in s["idle"]],
              [18, 14, 18, 14, 17, 16])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _table(headers, rows):
    """HTML table. `headers`: [(label, is_number)]; cells are ready-made HTML."""
    head = "".join(f'<th style="{TH}">{h}</th>' for h, _num in headers)
    body = "".join(
        "<tr>" + "".join(f'<td style="{TDR if num else TD}">{v}</td>'
                         for (_h, num), v in zip(headers, r)) + "</tr>"
        for r in rows
    )
    return f'<table style="border-collapse:collapse;margin-top:6px"><tr>{head}</tr>{body}</table>'


def _box(label, value, style):
    return (f'<td style="padding:10px 14px;border-radius:8px;{style};text-align:center;min-width:90px">'
            f'<div style="font-size:24px;font-weight:700">{value}</div>'
            f'<div style="font-size:12px">{label}</div></td>')


def _pill(state):
    return (f'<span style="{STATE_STYLE[state]};padding:2px 8px;border-radius:999px;'
            f'font-size:11px;font-weight:700">{STATE_LABEL[state].upper()}</span>')


def _section_html(s):
    esc = lambda v: frappe.utils.escape_html(str(v or ""))  # noqa: E731
    c = s["counts"]
    h3 = '<h3 style="margin:18px 0 4px">'
    out = [
        f'<h2 style="margin:28px 0 8px;padding:8px 12px;background:#e2e8f0;font-size:18px">{esc(s["title"])}</h2>',
        '<table cellspacing="6" style="border-collapse:separate"><tr>'
        + _box("Total machines", c["total"], "background:#f1f5f9;color:#0f172a")
        + _box("Running", c["running"], STATE_STYLE["running"])
        + _box("Idle · WO queued", c["idle"], STATE_STYLE["idle"])
        + _box("Idle · No WO", c["no_work_order"], STATE_STYLE["no_work_order"])
        + "</tr></table>",
    ]
    if c["stale"]:
        out.append(f'<p style="color:#92400e">{c["stale"]} running machine(s) have no roll in the last '
                   f'{ws.STALE_HOURS} hours.</p>')

    if len(s["by_type"]) > 1:
        out.append(f"{h3}By machine type</h3>" + _table(
            [("Machine type", 0), ("Total", 1), ("Running", 1), ("Idle · WO queued", 1), ("Idle · No WO", 1)],
            [[t, v["total"], v["running"], v["idle"], v["no_work_order"]] for t, v in s["by_type"]]))

    out.append(f"{h3}Running machines</h3>")
    if s["running"]:
        rows = []
        for m in s["running"]:
            cur = m["current"]
            rows.append([
                f'<b>{esc(m["workstation"])}</b>', m["machine_type"], esc(cur["work_order"]),
                esc(cur["item_code"]), esc(cur["item_name"]), esc(cur["uom"]),
                f'{flt(cur["qty"]):,.0f}', f'{flt(cur["produced_qty"]):,.0f}',
                f'{flt(cur["pending_qty"]):,.0f}', cur["progress_pct"], esc(_next_wo(m)), _last_roll(m),
            ])
        out.append(_table(
            [("Machine", 0), ("Type", 0), ("Running WO", 0), ("Item code", 0), ("Item name", 0), ("UOM", 0),
             ("To manufacture", 1), ("Produced", 1), ("Pending", 1), ("Progress %", 1),
             ("Next queued WO", 0), ("Last roll", 0)], rows))
    else:
        out.append('<p style="margin:0">No machines running.</p>')

    out.append(f"{h3}Idle machines — longest idle first</h3>")
    if s["idle"]:
        rows = []
        for m in s["idle"]:
            late = m["idle_days"] is None or m["idle_days"] >= 2
            rows.append([
                f'<b>{esc(m["workstation"])}</b>', m["machine_type"], _pill(m["state"]),
                f'<b style="color:{"#b91c1c" if late else "#0f172a"}">{_days(m)}</b>',
                _last_roll(m) or "—", esc(_next_wo(m)),
            ])
        out.append(_table([("Machine", 0), ("Type", 0), ("Status", 0), ("Days idle", 1),
                           ("Last roll", 0), ("Next queued WO", 0)], rows))
    else:
        out.append('<p style="margin:0">No idle machines.</p>')
    return "".join(out)


def _html(report):
    when = format_datetime(report["generated_at"], "dd-MM-yyyy HH:mm")
    link = get_url("/knit-app/workstation-status-table")
    sections = "".join(_section_html(s) for s in report["sections"])
    return f"""
    <div style="font-family:Arial,Helvetica,sans-serif;color:#0f172a">
      <p>Knitting machine status at <b>{when}</b>. Days idle = days since the last roll knitted on the machine.</p>
      {sections}
      <p style="font-size:12px;color:#64748b">Live page: <a href="{link}">{link}</a> · The full machine table is attached as Excel, with separate Fabric and Collar &amp; Cuff sheets.</p>
    </div>
    """


def send(recipients, now=False):
    report = build_report()
    when = format_datetime(report["generated_at"], "dd-MM-yyyy HH:mm")
    running = " · ".join(f"{s['title']} {s['counts']['running']}/{s['counts']['total']} running"
                         for s in report["sections"])
    frappe.sendmail(
        recipients=recipients,
        subject=f"Machine Status {when} · {running}",
        message=_html(report),
        attachments=[{
            "fname": f"Machine_Status_{report['generated_at'].strftime('%Y%m%d_%H%M')}.xlsx",
            "fcontent": _excel(report),
        }],
        now=now,
    )
    if frappe.db.exists("DocType", SETTINGS):
        frappe.db.set_single_value(SETTINGS, "last_sent_on", now_datetime())
    return report
