"""
pranera_knit/recheck_outward_limit.py

One-time: re-check open, unassigned Outward Requests against the per-building
daily Kgs limit (which counts Kgs pending from earlier dates since v1_34), and
send the ones over it for approval. Requests created before v1_34 went live
were only checked against their own date.

Uses outward_request_approval.approval_reasons, so the rule and the reason text
are the app's own. Lateness is ignored: these requests were on time when made.

  1. List only, changes nothing:
     bench --site SITE execute pranera_knit.recheck_outward_limit.run

  2. Apply. `expect` is the count from step 1; if the list has changed since,
     nothing is written:
     bench --site SITE execute pranera_knit.recheck_outward_limit.run \
         --kwargs "{'dry_run': 0, 'expect': 19}"

  3. Undo (only requests this script marked that are still waiting):
     bench --site SITE execute pranera_knit.recheck_outward_limit.undo

Never touched: requests with a Roll Pick Assignment (draft or submitted),
Completed requests, and requests that already have an approval state.
"""
import frappe
from frappe.utils import cint, now_datetime

from pranera_knit import outward_request_approval as approval

MARK = "Re-check of older requests"


def _candidates(building):
    rows = frappe.get_all(
        "Outward Request",
        filters={"from_building": building, "request_status": "Pending"},
        fields=["name", "same_day_approval"],
        order_by="date asc, name asc", limit_page_length=0,
    )
    assigned = set(frappe.get_all(
        "Roll Pick Assignment",
        filters={"outward_request": ["in", [r.name for r in rows] or [""]], "docstatus": ["<", 2]},
        pluck="outward_request", limit_page_length=0,
    ))
    return [r.name for r in rows if not r.same_day_approval and r.name not in assigned]


def run(building="NAP", dry_run=1, expect=None):
    dry_run = cint(dry_run)
    settings = approval.get_settings()
    if not settings.approvers:
        frappe.throw("No enabled approver in Outward Request Settings: nobody could approve these.")
    # With this off, approval_reasons returns only the over-limit reason.
    limit_only = frappe._dict(settings, require_approval=False)

    over = []
    for name in _candidates(building):
        doc = frappe.get_doc("Outward Request", name)
        reasons = approval.approval_reasons(doc, settings=limit_only)
        print(f"{'OVER' if reasons else 'ok  '}  {name}  {doc.date}  {'; '.join(reasons)}")
        if reasons:
            over.append((name, "\n".join(reasons)))

    print(f"\n{len(over)} request(s) from {building} over the limit.")
    if dry_run:
        print("Dry run: nothing changed.")
        return
    if expect is None or cint(expect) != len(over):
        frappe.throw(f"expect={expect}, but {len(over)} are over the limit now. Nothing changed; "
                     "do the dry run again.")
    if not over:
        return

    now = now_datetime()
    for name, reason in over:
        frappe.db.set_value("Outward Request", name, {
            "same_day_approval": approval.PENDING,
            "approval_requested_on": now,
            "approval_reason": f"{MARK}: {reason}",
        }, update_modified=True)
        frappe.get_doc("Outward Request", name).add_comment(
            "Info", f"Sent for approval. {MARK}: {reason}")

    # One alert for the whole batch, not one per request.
    from pranera_knit.push import send
    send(settings.approvers, "Outward Requests need approval",
         f"{len(over)} older requests from {building} are over the daily limit and need approval.",
         "/knit-app/outward-request", tag="or-approval:recheck")
    frappe.db.commit()
    print(f"Done: {len(over)} request(s) now awaiting approval.")


def undo():
    names = frappe.get_all(
        "Outward Request",
        filters={"same_day_approval": approval.PENDING, "approval_reason": ["like", f"{MARK}:%"]},
        pluck="name", limit_page_length=0,
    )
    for name in names:
        frappe.db.set_value("Outward Request", name, {
            "same_day_approval": None, "approval_requested_on": None, "approval_reason": None,
        }, update_modified=True)
        frappe.get_doc("Outward Request", name).add_comment("Info", f"{MARK}: undone")
    frappe.db.commit()
    print(f"Cleared {len(names)} request(s).")
