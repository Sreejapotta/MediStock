"""Supplier management routes: list, search, view, create, edit, and delete suppliers."""

import re
from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for

from app.auth.decorators import login_required, manager_or_admin_required
from app.database.medicines_repo import list_all_medicines
from app.database.suppliers_repo import (
    create_supplier,
    delete_supplier,
    get_supplier_by_id,
    list_all_suppliers,
    search_suppliers,
    update_supplier,
)

supplier_bp = Blueprint("suppliers", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _validate_supplier_form(form) -> tuple[dict | None, str | None]:
    required = [
        ("supplier_name", "Supplier Name"),
        ("contact_person", "Contact Person"),
        ("phone", "Phone Number"),
        ("email", "Email Address"),
        ("address", "Address"),
    ]
    for field, label in required:
        if not form.get(field, "").strip():
            return None, f"{label} is required."

    email = form["email"].strip().lower()
    if not EMAIL_RE.match(email):
        return None, "Please enter a valid supplier email address."

    return {
        "supplier_name": form["supplier_name"].strip(),
        "contact_person": form["contact_person"].strip(),
        "phone": form["phone"].strip(),
        "email": email,
        "address": form["address"].strip(),
        "supplied_medicines": form.get("supplied_medicines", "").strip(),
        "notes": form.get("notes", "").strip(),
        "status": form.get("status", "ACTIVE").strip() or "ACTIVE",
    }, None


@supplier_bp.route("/suppliers")
@login_required
def list_suppliers():
    """List and search suppliers along with linked medicine batch counts."""
    query = request.args.get("q", "").strip()
    suppliers = search_suppliers(query)
    medicines = list_all_medicines()

    batch_counts = {}
    for m in medicines:
        sid = m.get("supplier_id") or ""
        sname = (m.get("supplier") or "").strip().lower()
        if sid:
            batch_counts[sid] = batch_counts.get(sid, 0) + 1
        elif sname:
            batch_counts[f"name:{sname}"] = batch_counts.get(f"name:{sname}", 0) + 1

    for s in suppliers:
        count = batch_counts.get(s["supplier_id"], 0) + batch_counts.get(
            f"name:{s['supplier_name'].strip().lower()}", 0
        )
        s["linked_batch_count"] = count

    return render_template("suppliers/list.html", suppliers=suppliers, query=query)


@supplier_bp.route("/suppliers/add", methods=["POST"])
@manager_or_admin_required
def add_supplier():
    """Create a new supplier record."""
    data, error = _validate_supplier_form(request.form)
    if error:
        flash(error, "danger")
        return redirect(url_for("suppliers.list_suppliers"))

    created = create_supplier(data)
    flash(f"Supplier '{created['supplier_name']}' added successfully.", "success")
    return redirect(url_for("suppliers.list_suppliers"))


@supplier_bp.route("/suppliers/<supplier_id>")
@login_required
def view_supplier(supplier_id: str):
    """View supplier details and all linked medicine batches."""
    supplier = get_supplier_by_id(supplier_id)
    if not supplier:
        flash("Supplier not found.", "danger")
        return redirect(url_for("suppliers.list_suppliers"))

    all_meds = list_all_medicines()
    linked_batches = [
        m
        for m in all_meds
        if m.get("supplier_id") == supplier_id
        or (
            not m.get("supplier_id")
            and m.get("supplier", "").strip().lower() == supplier["supplier_name"].strip().lower()
        )
    ]
    return render_template(
        "suppliers/detail.html",
        supplier=supplier,
        linked_batches=linked_batches,
    )


@supplier_bp.route("/suppliers/<supplier_id>/edit", methods=["POST"])
@manager_or_admin_required
def edit_supplier(supplier_id: str):
    """Update an existing supplier."""
    data, error = _validate_supplier_form(request.form)
    if error:
        flash(error, "danger")
        return redirect(url_for("suppliers.list_suppliers"))

    updated = update_supplier(supplier_id, data)
    if not updated:
        flash("Supplier not found.", "danger")
    else:
        flash(f"Supplier '{updated['supplier_name']}' updated.", "success")
    return redirect(url_for("suppliers.list_suppliers"))


@supplier_bp.route("/suppliers/<supplier_id>/delete", methods=["POST"])
@manager_or_admin_required
def remove_supplier(supplier_id: str):
    """Delete a supplier if no medicine batches depend on it (or prevent orphan errors)."""
    supplier = get_supplier_by_id(supplier_id)
    if not supplier:
        flash("Supplier not found.", "warning")
        return redirect(url_for("suppliers.list_suppliers"))

    linked = [
        m
        for m in list_all_medicines()
        if m.get("supplier_id") == supplier_id
        or m.get("supplier", "").strip().lower() == supplier["supplier_name"].strip().lower()
    ]
    if linked:
        flash(
            f"Cannot delete '{supplier['supplier_name']}': {len(linked)} medicine batch(es) are linked to this supplier.",
            "warning",
        )
        return redirect(url_for("suppliers.list_suppliers"))

    delete_supplier(supplier_id)
    flash(f"Supplier '{supplier['supplier_name']}' deleted.", "info")
    return redirect(url_for("suppliers.list_suppliers"))


@supplier_bp.route("/api/suppliers")
@login_required
def api_list_suppliers():
    """Protected JSON endpoint for suppliers."""
    q = request.args.get("q", "")
    items = search_suppliers(q)
    return jsonify({"count": len(items), "suppliers": items})
