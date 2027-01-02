from . import __version__ as app_version

app_name        = "pranera_knit"
app_title       = "Pranera Knit"
app_publisher   = "Pranera Services & Solutions"
app_description = "Knitting production floor app for ERPNext"
app_email       = "admin@pranera.in"
app_license     = "MIT"
app_version     = "1.0.0"

add_to_apps_screen = [
    {
        "name": "pranera_knit",
        "logo": "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Crect width='100' height='100' rx='22' fill='%230f6e56'/%3E%3Ccircle cx='30' cy='50' r='12' fill='white'/%3E%3Ccircle cx='70' cy='50' r='12' fill='white'/%3E%3Cpath d='M30 50 Q50 20 70 50 Q50 80 30 50' fill='none' stroke='white' stroke-width='3'/%3E%3C/svg%3E",
        "title": "Knit App",
        "route": "/knit-app",
    }
]

website_route_rules = [
    {"from_route": "/knit-app/<path:app_path>", "to_route": "knit-app"},
]

# Injects a form script into the "Roll Wise Pick List" doctype, which
# belongs to a different app — doctype_js works regardless of which app
# owns the doctype. Adds the "Cancel Pick + Stock Entry" button.
doctype_js = {
    "Roll Wise Pick List": "public/js/roll_wise_pick_list.js",
    # Batch Items → Warehouse dropdown: user's building's warehouses with batch qty.
    "Roll Pick Assignment": "public/js/roll_pick_assignment_warehouse.js",
}

# ── Document event hooks ──────────────────────────────────────────────────────
# These replace the three DB Server Scripts:
#   knit-jobcard-qi-cancel   (Before Cancel) — auto-cancel QI + rejected guard
#   knit-jobcard-on-cancel   (After Cancel)  — reassign rolls to amended JC
#   knit-jobcard-qi-recreate (After Insert)  — auto-create draft QI on amendment
# Keep those Server Scripts disabled (not deleted) as a reference backup.
doc_events = {
    # Needle / Sinker Capacity page: spare target + required qty per row.
    "Machine Needle Setup": {
        "validate": "pranera_knit.needle_capacity.compute",
    },
    # Keep roll numbers continuous: only the last, empty, unused roll may be
    # deleted (pranera_knit.roll_numbering).
    "Roll": {
        "on_trash": "pranera_knit.roll_numbering.validate_roll_delete",
    },
    "Job Card": {
        "before_cancel": "pranera_knit.job_card_events.on_before_cancel",
        "after_cancel":  "pranera_knit.job_card_events.on_after_cancel",
        "after_insert":  "pranera_knit.job_card_events.on_after_insert",
        # Knitting job cards can't go to Work In Progress without an operator
        # (Employee) in the Time Logs table.
        "validate":      "pranera_knit.job_card_events.validate_operator_assigned",
        # Loads the ERPNext v15.125+ transfer-check fix before Submit runs
        # (see pranera_knit/job_card_transfer_check.py).
        "on_submit":     "pranera_knit.job_card_transfer_check.load",
    },
    # Keeps each Roll's `warehouse` field in sync with where it actually
    # is after a Roll Wise Pick List transfer — scoped to only the Stock
    # Entries that app creates (see roll_wise_pick_list_events.py).
    "Stock Entry": {
        # Needle / Sinker Issue page: the Material Issue ERPNext creates for
        # an app-raised Asset Repair gets the MI/<yy>/ series.
        "before_insert": "pranera_knit.spares_issue_events.set_material_issue_series",
        # ERPNext v15.128 clears work_order on plain Material Transfers in
        # before_validate; this handler's import patches that back (see
        # pranera_knit/stock_entry_work_order.py).
        "before_validate": "pranera_knit.stock_entry_work_order.before_validate",
        "on_submit": [
            "pranera_knit.roll_wise_pick_list_events.on_stock_entry_submit",
            "pranera_knit.outward_request_events.on_stock_entry_change",
            # Auto-create + email Work Order Process Loss when the WO completes
            "pranera_knit.process_loss.on_stock_entry_submit",
        ],
        # A Manufacture entry's auto-created Process Loss is cancelled with it
        # (and re-issued afterwards if the Work Order is still finished).
        "before_cancel": [
            "pranera_knit.process_loss.on_stock_entry_before_cancel",
            # Sample Bit Issue: refused once the roll has moved on.
            "pranera_knit.sample_bit_events.on_stock_entry_before_cancel",
        ],
        "on_cancel": [
            "pranera_knit.roll_wise_pick_list_events.on_stock_entry_cancel",
            "pranera_knit.outward_request_events.on_stock_entry_change",
            "pranera_knit.process_loss.on_stock_entry_cancel",
            # Sample Bit Issue: gives the roll its weight back.
            "pranera_knit.sample_bit_events.on_stock_entry_cancel",
        ],
    },
    # Roll Pick Assignment is owned by the Textiles And Garments app, not
    # this one (see patches/v1_1/add_pick_qty_summary.py) — a doc_event is
    # how this app reaches into a doctype it doesn't own, same as the
    # Stock Entry hook above. Recomputes the per-UOM pick_qty_summary
    # table (and the pick_qty grand total) from batch_items on every save.
    "Roll Pick Assignment": {
        "validate": "pranera_knit.pick_qty_summary.set_pick_qty_summary",
        # A same-day Outward Request must be approved before it's picked.
        "before_submit": "pranera_knit.outward_request_approval.before_roll_pick_assignment_submit",
        # Outward Request status tracking (see outward_request_events.py).
        "on_submit": [
            "pranera_knit.outward_request_events.on_roll_pick_assignment_change",
            "pranera_knit.push.on_roll_pick_assignment_submit",
        ],
        "on_cancel": "pranera_knit.outward_request_events.on_roll_pick_assignment_change",
        "on_update_after_submit": "pranera_knit.outward_request_events.on_roll_pick_assignment_change",
    },
    # Roll Wise Pick List is likewise owned by the Textiles And Garments
    # app — keeps the "weight" Custom Field on batch_wise_pick_item rows
    # in sync with the summed roll_weight of the matching Roll Wise Pick
    # Item rows (grouped by Item Code + Warehouse + Batch).
    # on_submit / on_cancel also refresh the linked Roll Pick Assignment's
    # Pick Qty (by UOM) Total Weight column (see pick_qty_summary.py).
    "Roll Wise Pick List": {
        "validate": "pranera_knit.roll_wise_pick_list_events.set_batch_wise_weight",
        "on_submit": [
            "pranera_knit.pick_qty_summary.refresh_from_pick_list",
            "pranera_knit.outward_request_events.on_roll_wise_pick_list_change",
        ],
        "on_cancel": [
            "pranera_knit.pick_qty_summary.refresh_from_pick_list",
            "pranera_knit.outward_request_events.on_roll_wise_pick_list_change",
        ],
    },
    # Outward Request — app-owned (patches/v1_5/add_outward_request.py).
    # Status is driven by the pick chain via the hooks above.
    "Outward Request": {
        "validate": "pranera_knit.outward_request_events.validate_outward_request",
        # Alerts the approvers when a same-day request needs approval.
        "on_update": "pranera_knit.outward_request_approval.on_update",
        "on_trash": "pranera_knit.outward_request_events.on_trash_outward_request",
        "after_insert": "pranera_knit.push.on_outward_request_insert",
    },
    # Vehicle Gate Entry — app-owned (patches/v1_6/add_vehicle_gate_entry.py).
    "Vehicle Gate Entry": {
        "validate": "pranera_knit.vehicle_gate_entry_events.validate_vehicle_gate_entry",
        "on_update": "pranera_knit.push.on_vehicle_gate_entry_update",
    },
    # Knit Down Approval — app-owned (patches/v1_19/add_knit_down_approval.py).
    # Knitting posts a knit down per WO + machine; production approves it.
    "Knit Down Approval": {
        "validate": "pranera_knit.knit_down_events.validate_knit_down",
        "after_insert": "pranera_knit.push.on_knit_down_insert",
        "on_update": "pranera_knit.push.on_knit_down_update",
    },
}

# Load the Job Card transfer-check fix in every web request and background
# job: Start (add_time_log) runs ERPNext's check outside any doc_event.
# See pranera_knit/job_card_transfer_check.py.
before_request = ["pranera_knit.job_card_transfer_check.load"]
before_job = ["pranera_knit.job_card_transfer_check.load"]

# ── Job Card / Work Order visibility restriction ──────────────────────────────
# Knitting Supervisor / System Manager: everything. Fabric Knitting Supervisor:
# Kgs work orders. Collar Cuff Knitting Supervisor: Pcs work orders. Job Card
# Operator: job cards where their Employee is in the Time Logs table, and
# those job cards' work orders. See job_card_permissions.py.
permission_query_conditions = {
    "Job Card": "pranera_knit.job_card_permissions.get_permission_query_conditions",
    "Work Order": "pranera_knit.job_card_permissions.get_work_order_permission_query_conditions",
}

has_permission = {
    "Job Card": "pranera_knit.job_card_permissions.has_permission",
    "Work Order": "pranera_knit.job_card_permissions.work_order_has_permission",
}

fixtures = [
    # "Page" intentionally excluded: the "knit-app" desk Page already exists
    # in production (created once, back when developer_mode was on). Frappe
    # blocks ANY insert/update of a standard=Yes Page outside developer
    # mode — even a no-op re-sync of an already-identical record — which
    # made `bench migrate` fail on production with "Not in Developer Mode".
    # Since this Page never needs to be created again, simply not fixture-
    # syncing it avoids the check entirely with no functional change; the
    # record itself is untouched and the app keeps working exactly as
    # before. If the Page ever needs to change, edit it directly via the
    # UI with developer_mode on temporarily, rather than through fixtures.
    {"doctype": "Workspace", "filters": [["module", "in", ["Knit Module"]]]},
    {
        "doctype": "Custom Field",
        "filters": [
            [
                "name", "in", [
                    "Work Order Item-custom_before_qty",
                    "Work Order Item-custom_after_qty",
                    "Work Order Item-custom_actual_consumed_qty",
                    # Needle / Sinker Issue page (api/spares_issue.py)
                    "Workstation-custom_asset",
                    "Asset Repair-custom_workstation",
                    # Receiver acknowledgement on the same page
                    "Asset Repair-custom_receiver",
                    "Asset Repair-custom_ack_status",
                    "Asset Repair-custom_acknowledged_on",
                    "Asset Repair-custom_ack_remarks",
                ],
            ],
        ],
    },
    {
        "doctype": "Server Script",
        "filters": [["name", "in", [
            "knit_submit_roll_packing_list_v2",
            "knit-save-roll-data",
        ]]],
    },
    # Generic worker role for the Roll Pick Assignment flow — deliberately
    # not "Knitting X" named, since the same pick/scan/tolerance procedure
    # is meant to be reused for Dyeing, Stentering, and any other
    # operation that needs the same "supervisor sets a target weight,
    # worker scans until within tolerance" pattern. One shared role means
    # a worker moving between departments doesn't need a different role
    # per department just to use this feature.
    {"doctype": "Role", "filters": [["name", "in", ["Roll Picker"]]]},
]

override_whitelisted_methods = {
    "knit_is_first_job_card": "pranera_knit.api.yarn_consumption.is_first_job_card",
    "knit_snapshot_before_consumption": "pranera_knit.api.yarn_consumption.snapshot_before_consumption",
    "knit_save_before_consumption": "pranera_knit.api.yarn_consumption.save_before_consumption",
    "knit_get_yarn_consumption": "pranera_knit.api.yarn_consumption.get_yarn_consumption",
    "knit_apply_actual_bom": "pranera_knit.api.yarn_consumption.apply_actual_bom",
    # Replaces the "knit-save-roll-data" Server Script: same behaviour, but
    # refuses to overwrite a roll that belongs to a different job card.
    "knit_save_roll_data": "pranera_knit.api.knit.save_roll_data",
    "knit_log_sync_failure": "pranera_knit.api.knit.log_sync_failure",
    # Replaces the "knit-create-roll" Server Script: same response, but a
    # roll-number collision between two tablets is retried server-side instead
    # of pushing the PWA onto a locally guessed (wrong) roll number.
    "knit_create_roll": "pranera_knit.api.knit.create_roll",
    # Create Roll page Reset (↺): delete the job card's running empty roll
    # (only when it is the last roll number, so numbering stays continuous).
    "knit_delete_open_roll": "pranera_knit.api.knit.delete_open_roll",
    # Replaces the "knit_get_work_orders" Server Script: same columns, but a
    # Job Card Operator only gets the Work Orders of their own Job Cards.
    "knit_get_work_orders": "pranera_knit.api.knit.get_work_orders",
    # Login: the signed-in user's own Employee record, without needing read
    # permission on the whole Employee doctype.
    "knit_get_my_employee": "pranera_knit.api.knit.get_my_employee",
    # Home page "Scan Machine": the operator's open job card on a scanned workstation.
    "knit_scan_workstation": "pranera_knit.api.knit.get_job_card_by_workstation",
    # Replaces the "knit_assign_employee_to_job_card" Server Script: same
    # behaviour, but only supervisors (by role) may assign, and only on job
    # cards they can see (Fabric = Kgs, Collar Cuff = Pcs).
    "knit_assign_employee_to_job_card": "pranera_knit.api.knit.assign_employee_to_job_card",
    # Replaces the "knit_submit_roll_packing_list_v2" Server Script (Job Card
    # submit): same behaviour, plus an automatic MR/26/ top-up instead of a
    # negative-stock failure, with an email to the audit team.
    "knit_submit_roll_packing_list_v2": "pranera_knit.api.job_card_submit.submit_roll_packing_list_v2",
}

# Machine Status email (pranera_knit/machine_status_email.py): 9 AM and 6 PM,
# to the list in Desk → Machine Status Email Settings.
scheduler_events = {
    "cron": {
        "0 9 * * *": ["pranera_knit.machine_status_email.send_morning"],
        "0 18 * * *": ["pranera_knit.machine_status_email.send_evening"],
    },
}
