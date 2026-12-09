"""Keep Work Order on plain "Material Transfer" Stock Entries.

ERPNext v15.128.0 added StockEntry.clear_links_hidden_for_purpose(), run from
before_validate. It blanks `work_order` (and `job_card`) on every Stock Entry
whose purpose is not a manufacturing one (WORK_ORDER_PURPOSES), which now
includes plain "Material Transfer". Up to v15.127.0 ERPNext kept work_order on
"Material Transfer" (validate_work_order only cleared it for other purposes).

Pranera relies on that: greige lots go to dyeing as MT/26/ Material Transfers
tagged with their Work Order (create_roll_picking_entry in api/knit.py, Roll
Pick Assignment "To Work Order"), and the Desk user can also set the field by
hand. After the 9 Dec 2026 upgrade every such entry lost its Work Order on
save (e.g. MT/26/58221 / WO/26/12120).

This restores the pre-v15.128 behaviour for "Material Transfer" only: the
Work Order is kept, everything else ERPNext's method does (clearing job_card,
from_bom / bom_no for other purposes) is unchanged.

The patch is applied when this module is imported. The Stock Entry
"before_validate" doc_event in hooks.py points here: Frappe resolves (imports)
doc_event handlers before it runs the controller's own before_validate, so the
patch is in place in every worker before ERPNext's method runs. Importing from
pranera_knit/__init__.py would also work, but would pull ERPNext into every
import of the app (bench build, setup), so it's done here instead.
"""

from erpnext.stock.doctype.stock_entry.stock_entry import StockEntry

KEEP_WORK_ORDER_PURPOSES = ("Material Transfer",)

_current = getattr(StockEntry, "clear_links_hidden_for_purpose", None)
# On a module reload the class already holds our wrapper: unwrap it, so we
# never wrap the wrapper (that recursed forever).
_original = getattr(_current, "_pranera_original", _current)


def _clear_links_hidden_for_purpose(self):
    work_order = self.work_order if self.purpose in KEEP_WORK_ORDER_PURPOSES else None
    _original(self)
    if work_order:
        self.work_order = work_order


_clear_links_hidden_for_purpose._pranera_original = _original


def _apply():
    # Older ERPNext (no such method): nothing to patch.
    if _original is None:
        return
    StockEntry.clear_links_hidden_for_purpose = _clear_links_hidden_for_purpose


_apply()


def before_validate(doc, method=None):
    """doc_event: no work of its own. Its only job is to make sure this module
    (and so the patch above) is imported before ERPNext's before_validate runs
    — see the module docstring."""
    return None
