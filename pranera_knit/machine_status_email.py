"""
pranera_knit/machine_status_email.py

Machine Status email: how many knitting machines are running / idle, and for
how many days each idle machine has been idle — the same data as the Knit App
"Machine Status" page (api/workstation_status.build_status).

Sent at 9:00 AM and 6:00 PM (hooks.py scheduler_events) to the recipients in
Desk → Machine Status Email Settings, and on demand from the page's "Email"
button (send_now). Each email has:

  * counts: total / running / idle with work queued / idle with no WO, and
    running machines with no roll for STALE_HOURS,
  * the same counts per machine type (Single Jersey / Interlock / Flat Knit),
  * the idle machines, longest idle first, with days since their last roll,
  * the full machine table, and the same table as an Excel attachment.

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
    machines = data["machines"]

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
        "generated_at": get_datetime(data["generated_at"]),
        "machines": machines,
        "counts": counts,
        "by_type": [(t, by_type[t]) for t in TYPE_ORDER if t in by_type],
        "idle": idle,
    }


def _days(m):
    if m["state"] == "running":
        return ""
    return "Never knitted" if m["idle_days"] is None else m["idle_days"]


def _table_rows(report):
    """Rows of the full table (email + Excel)."""
    rows = []
    for m in report["machines"]:
        c = m.get("current") or {}
        nxt = (m.get("upcoming") or [{}])[0]
        rows.append([
            m["workstation"], m["machine_type"], STATE_LABEL.get(m["state"], m["state"]),
            c.get("work_order") or "", c.get("item_code") or "", c.get("item_name") or "",
            c.get("uom") or nxt.get("uom") or "",
            flt(c.get("qty")) if c else "", flt(c.get("produced_qty")) if c else "",
            flt(c.get("pending_qty")) if c else "", c.get("progress_pct") if c else "",
            nxt.get("work_order") or "",
            format_datetime(m["last_roll"], "dd-MM-yyyy HH:mm") if m.get("last_roll") else "",
            _days(m),
        ])
    return rows


HEADERS = ["Machine", "Machine Type", "Status", "Running WO", "Item Code", "Item Name", "UOM",
           "To Manufacture", "Produced", "Pending", "Progress %", "Next Queued WO", "Last Roll",
           "Days Idle"]


def _excel(report):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    sh = wb.active
    sh.title = "Machine Status"
    sh.append(HEADERS)
    for cell in sh[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0F172A")
    for r in _table_rows(report):
        sh.append(r)
    widths = [18, 14, 18, 14, 26, 48, 7, 14, 11, 11, 11, 16, 17, 14]
    for i, w in enumerate(widths):
        sh.column_dimensions[chr(65 + i)].width = w
    sh.freeze_panes = "A2"

    idle = wb.create_sheet("Idle Machines")
    idle.append(["Machine", "Machine Type", "Status", "Days Idle", "Last Roll", "Next Queued WO"])
    for cell in idle[1]:
        cell.font = Font(bold=True)
    for m in report["idle"]:
        idle.append([m["workstation"], m["machine_type"], STATE_LABEL[m["state"]], _days(m),
                     format_datetime(m["last_roll"], "dd-MM-yyyy HH:mm") if m.get("last_roll") else "",
                     (m.get("upcoming") or [{}])[0].get("work_order") or ""])
    for col, w in zip("ABCDEF", (18, 14, 18, 14, 17, 16)):
        idle.column_dimensions[col].width = w

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _html(report):
    c = report["counts"]
    when = format_datetime(report["generated_at"], "dd-MM-yyyy HH:mm")
    link = get_url("/knit-app/workstation-status-table")

    def box(label, value, style):
        return (f'<td style="padding:10px 14px;border-radius:8px;{style};text-align:center;min-width:90px">'
                f'<div style="font-size:24px;font-weight:700">{value}</div>'
                f'<div style="font-size:12px">{label}</div></td>')

    summary = (
        '<table cellspacing="6" style="border-collapse:separate"><tr>'
        + box("Total machines", c["total"], "background:#f1f5f9;color:#0f172a")
        + box("Running", c["running"], STATE_STYLE["running"])
        + box("Idle · WO queued", c["idle"], STATE_STYLE["idle"])
        + box("Idle · No WO", c["no_work_order"], STATE_STYLE["no_work_order"])
        + "</tr></table>"
    )
    stale = (f'<p style="color:#92400e">{c["stale"]} running machine(s) have no roll in the last '
             f'{ws.STALE_HOURS} hours.</p>' if c["stale"] else "")

    type_rows = "".join(
        f'<tr><td style="{TD}">{t}</td><td style="{TDR}">{v["total"]}</td>'
        f'<td style="{TDR}">{v["running"]}</td><td style="{TDR}">{v["idle"]}</td>'
        f'<td style="{TDR}">{v["no_work_order"]}</td></tr>'
        for t, v in report["by_type"]
    )
    by_type = (
        f'<table style="border-collapse:collapse;margin-top:6px"><tr>'
        f'<th style="{TH}">Machine type</th><th style="{TH}">Total</th><th style="{TH}">Running</th>'
        f'<th style="{TH}">Idle · WO queued</th><th style="{TH}">Idle · No WO</th></tr>{type_rows}</table>'
    )

    def pill(state):
        return (f'<span style="{STATE_STYLE[state]};padding:2px 8px;border-radius:999px;'
                f'font-size:11px;font-weight:700">{STATE_LABEL[state].upper()}</span>')

    idle_rows = "".join(
        f'<tr><td style="{TD}"><b>{m["workstation"]}</b></td><td style="{TD}">{m["machine_type"]}</td>'
        f'<td style="{TD}">{pill(m["state"])}</td>'
        f'<td style="{TDR}"><b style="color:{"#b91c1c" if (m["idle_days"] or 0) >= 2 or m["idle_days"] is None else "#0f172a"}">{_days(m)}</b></td>'
        f'<td style="{TD}">{format_datetime(m["last_roll"], "dd-MM-yyyy HH:mm") if m.get("last_roll") else "—"}</td>'
        f'<td style="{TD}">{(m.get("upcoming") or [{}])[0].get("work_order") or ""}</td></tr>'
        for m in report["idle"]
    ) or f'<tr><td style="{TD}" colspan="6">No idle machines.</td></tr>'
    idle = (
        f'<table style="border-collapse:collapse;margin-top:6px"><tr>'
        f'<th style="{TH}">Machine</th><th style="{TH}">Type</th><th style="{TH}">Status</th>'
        f'<th style="{TH}">Days idle</th><th style="{TH}">Last roll</th><th style="{TH}">Next queued WO</th>'
        f'</tr>{idle_rows}</table>'
    )

    num = {7, 8, 9, 10, 13}
    full_rows = []
    for m, r in zip(report["machines"], _table_rows(report)):
        cells = []
        for i, v in enumerate(r):
            if i == 2:
                cells.append(f'<td style="{TD}">{pill(m["state"])}</td>')
            elif i in num:
                v = f"{v:,.0f}" if isinstance(v, float) and i in (7, 8, 9) else v
                cells.append(f'<td style="{TDR}">{v}</td>')
            else:
                cells.append(f'<td style="{TD}">{frappe.utils.escape_html(str(v))}</td>')
        full_rows.append("<tr>" + "".join(cells) + "</tr>")
    full = (
        '<table style="border-collapse:collapse;margin-top:6px"><tr>'
        + "".join(f'<th style="{TH}">{h}</th>' for h in HEADERS)
        + "</tr>" + "".join(full_rows) + "</table>"
    )

    return f"""
    <div style="font-family:Arial,Helvetica,sans-serif;color:#0f172a">
      <p>Knitting machine status at <b>{when}</b>.</p>
      {summary}
      {stale}
      <h3 style="margin:18px 0 4px">By machine type</h3>
      {by_type}
      <h3 style="margin:18px 0 4px">Idle machines — longest idle first</h3>
      <p style="margin:0;font-size:12px;color:#64748b">Days idle = days since the last roll knitted on the machine.</p>
      {idle}
      <h3 style="margin:18px 0 4px">All machines</h3>
      {full}
      <p style="font-size:12px;color:#64748b">Live page: <a href="{link}">{link}</a> · The same table is attached as Excel.</p>
    </div>
    """


def send(recipients, now=False):
    report = build_report()
    c = report["counts"]
    when = format_datetime(report["generated_at"], "dd-MM-yyyy HH:mm")
    idle = c["idle"] + c["no_work_order"]
    frappe.sendmail(
        recipients=recipients,
        subject=f"Machine Status {when} · {c['running']} running, {idle} idle of {c['total']}",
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
