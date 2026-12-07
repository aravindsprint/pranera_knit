"""
pranera_knit/patches/v1_30/add_needle_setup_bed_section.py

Flat knitting machines (FK..) have a front and a back needle bed instead of
a cylinder, dial and sinkers. Adds "Bed" to Machine Needle Setup Item's
section options; on a Bed row the track is the bed:
1 = Low bed (front), 2 = High bed (back).
"""
import frappe

CHILD = "Machine Needle Setup Item"
SECTION_OPTIONS = "Cylinder\nDial\nSinker\nBed"
TRACK_DESCRIPTION = ("1–4 for cylinder / dial needles; leave 0 for sinkers; "
                     "for Bed: 1 = Low bed (front), 2 = High bed (back)")


def execute():
    if not frappe.db.exists("DocType", CHILD):
        return
    doc = frappe.get_doc("DocType", CHILD)
    changed = False
    for f in doc.fields:
        if f.fieldname == "section" and f.options != SECTION_OPTIONS:
            f.options = SECTION_OPTIONS
            changed = True
        elif f.fieldname == "track" and f.description != TRACK_DESCRIPTION:
            f.description = TRACK_DESCRIPTION
            changed = True
    if changed:
        doc.save(ignore_permissions=True)
