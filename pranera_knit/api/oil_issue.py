"""
pranera_knit/api/oil_issue.py
Whitelisted methods behind the knit-app "Oil Issue" page.

Same flow as the Needle / Sinker Issue page (see api/spares_issue.py, which
holds the shared code): issuing knitting / cone oil to a machine is booked as
an Asset Repair against the machine's Asset with stock consumption, saved as
a draft until the receiver acknowledges it on their own login; then it is
submitted and ERPNext posts the Material Issue (MI/<yy>/) from the spare
store. Asset Repair.custom_issue_type = "Oil" keeps these out of the needle
page's lists (and the needle ones out of this page's).

Oil items: any item whose name, code or item group has the word OIL, in
stock in the spare store. Quantities may be decimals (Litre / Kgs).
Page access key: "oil-issue".
"""
import frappe

from pranera_knit.api.spares_issue import (
    OIL, acknowledge_for, issue_for, link_asset_for, pending_for, receivers_for, recent_for,
    reject_for, search_assets_for, setup_for, stock_for, withdraw_for,
)


@frappe.whitelist()
def get_setup():
    return setup_for(OIL)


@frappe.whitelist()
def get_stock(warehouse=None):
    return stock_for(OIL, warehouse)


@frappe.whitelist()
def search_assets(txt=None):
    return search_assets_for(OIL, txt)


@frappe.whitelist()
def link_asset(workstation, asset):
    return link_asset_for(OIL, workstation, asset)


@frappe.whitelist()
def get_recent_issues(workstation=None, limit=15):
    return recent_for(OIL, workstation, limit)


@frappe.whitelist()
def search_receivers(txt=None):
    return receivers_for(OIL, txt)


@frappe.whitelist()
def issue_oil(workstation, items, receiver=None, asset=None, reason=None, remarks=None, failure_date=None,
              warehouse=None):
    return issue_for(OIL, workstation, items, receiver=receiver, asset=asset, reason=reason,
                     remarks=remarks, failure_date=failure_date, warehouse=warehouse)


@frappe.whitelist()
def get_pending_issues(workstation=None):
    return pending_for(OIL, workstation)


@frappe.whitelist()
def acknowledge_issue(asset_repair):
    return acknowledge_for(OIL, asset_repair)


@frappe.whitelist()
def reject_issue(asset_repair, remarks=None):
    return reject_for(OIL, asset_repair, remarks)


@frappe.whitelist()
def withdraw_issue(asset_repair):
    return withdraw_for(OIL, asset_repair)
