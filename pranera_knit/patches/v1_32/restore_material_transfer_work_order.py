"""
pranera_knit/patches/v1_32/restore_material_transfer_work_order.py

Puts the Work Order back on pick-list Material Transfers that lost it to
ERPNext v15.128.0 (see pranera_knit/stock_entry_work_order.py).

create_roll_picking_entry (api/knit.py) sets Stock Entry.work_order from the
Roll Pick Assignment for "To Work Order" / "From Work Order" picks; from the
upgrade on (bench migrate, 2026-12-08 ~23:47) ERPNext blanked it on save.
The Work Order is taken back from the Roll Pick Assignment behind each entry's
Roll Wise Pick List. Only entries created since the upgrade, with purpose
"Material Transfer", not cancelled and with no Work Order now, are touched.

Material Transfers made by hand on the Desk in that window can't be recovered
this way (nothing records which Work Order was chosen) — fix those manually.

For "Material Transfer" ERPNext doesn't update Work Order quantities, so only
the link itself is restored; nothing is reposted.
"""
import frappe

UPGRADE_START = "2026-12-08 23:45:00"


def execute():
    rows = frappe.db.sql(
        """
        SELECT se.name, rpa.work_order
        FROM `tabStock Entry` se
        JOIN `tabRoll Wise Pick List` pl ON pl.name = se.custom_roll_wise_pick_list
        JOIN `tabRoll Pick Assignment` rpa ON rpa.name = pl.roll_pick_assignment
        WHERE se.creation >= %(since)s
          AND se.purpose = 'Material Transfer'
          AND se.docstatus < 2
          AND IFNULL(se.work_order, '') = ''
          AND rpa.pick_type IN ('To Work Order', 'From Work Order')
          AND IFNULL(rpa.work_order, '') != ''
        """,
        {"since": UPGRADE_START},
        as_dict=True,
    )
    for row in rows:
        # Submitted Work Orders only, as the Desk link filter allows. One
        # still in draft (e.g. WO/26/12687 behind MT/26/58264) is left for
        # the user to set once it is approved.
        if frappe.db.get_value("Work Order", row.work_order, "docstatus") == 1:
            frappe.db.set_value(
                "Stock Entry", row.name, "work_order", row.work_order, update_modified=False
            )
