"""Medicine CRUD, batch details, search/filter/pagination, and stock adjustments."""

from datetime import datetime
import math
from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from app.auth.decorators import login_required, manager_or_admin_required
from app.aws_services.s3_service import (
    allowed_file,
    delete_s3_object,
    generate_presigned_download_url,
    upload_file_to_s3,
)
from app.database.activities_repo import get_movements_by_medicine, log_movement
from app.database.medicines_repo import (
    create_medicine,
    delete_medicine,
    get_medicine_by_id,
    list_all_medicines,
    search_medicines,
    update_medicine,
    update_medicine_quantity,
)
from app.database.notifications_repo import list_recent_notifications
from app.database.suppliers_repo import get_supplier_by_id, list_all_suppliers
from app.expiry_monitoring.tracker import classify_expiry, is_dispensable
from app.notifications.alert_engine import evaluate_medicine_alerts
from app.stock_monitoring.monitor import get_stock_status

medicine_bp = Blueprint("medicines", __name__)

MEDICINE_CATEGORIES = [
    "Analgesics",
    "Antibiotics",
    "Antivirals",
    "Cardiovascular",
    "Diabetes Care",
    "Gastrointestinal",
    "Respiratory",
    "Vaccines & Biologics",
    "Vitamins & Supplements",
    "Emergency & ICU",
    "Other",
]

UNITS = ["Tablets", "Capsules", "Bottles", "Vials", "Ampoules", "Boxes", "Strips", "Tubes", "Units"]

FACILITIES = [
    "Central Pharmacy",
    "Emergency Department",
    "ICU Wing",
    "Outpatient Clinic",
    "Pediatrics Ward",
    "Surgical Store",
    "Maternity Ward",
    "Diagnostic Lab",
]


def _validate_medicine_form(form) -> tuple[dict | None, str | None]:
    required_fields = [
        ("medicine_name", "Medicine Name"),
        ("generic_name", "Generic Name"),
        ("category", "Category"),
        ("manufacturer", "Manufacturer"),
        ("batch_number", "Batch Number"),
        ("quantity", "Quantity"),
        ("unit", "Unit"),
        ("purchase_price", "Purchase Price"),
        ("manufacturing_date", "Manufacturing Date"),
        ("expiry_date", "Expiry Date"),
        ("min_stock_threshold", "Minimum Stock Level"),
        ("storage_location", "Storage Location"),
    ]
    for field, label in required_fields:
        if not form.get(field, "").strip():
            return None, f"{label} is required."

    supplier_id = form.get("supplier_id", "").strip()
    supplier_name = form.get("supplier", "").strip()
    supplier_contact = form.get("supplier_contact", "").strip()
    if supplier_id:
        sup_obj = get_supplier_by_id(supplier_id)
        if sup_obj:
            supplier_name = sup_obj["supplier_name"]
            if not supplier_contact:
                supplier_contact = sup_obj.get("phone", "")
    if not supplier_name:
        return None, "Supplier is required."

    try:
        quantity = int(form["quantity"])
        min_stock = int(form["min_stock_threshold"])
        purchase_price = float(form["purchase_price"])
    except ValueError:
        return None, "Quantity, Minimum Stock Level, and Purchase Price must be valid numbers."

    if quantity < 0 or min_stock < 0 or purchase_price < 0:
        return None, "Quantity, Minimum Stock Level, and Purchase Price cannot be negative."

    try:
        mfg_dt = datetime.strptime(form["manufacturing_date"].strip(), "%Y-%m-%d").date()
        exp_dt = datetime.strptime(form["expiry_date"].strip(), "%Y-%m-%d").date()
    except ValueError:
        return None, "Manufacturing Date and Expiry Date must be valid YYYY-MM-DD dates."

    if exp_dt <= mfg_dt:
        return None, "Expiry Date must be after Manufacturing Date."

    return {
        "medicine_name": form["medicine_name"].strip(),
        "generic_name": form["generic_name"].strip(),
        "category": form["category"].strip(),
        "manufacturer": form["manufacturer"].strip(),
        "batch_number": form["batch_number"].strip(),
        "quantity": quantity,
        "unit": form["unit"].strip(),
        "purchase_price": round(purchase_price, 2),
        "supplier_id": supplier_id,
        "supplier": supplier_name,
        "supplier_contact": supplier_contact,
        "manufacturing_date": form["manufacturing_date"].strip(),
        "expiry_date": form["expiry_date"].strip(),
        "min_stock_threshold": min_stock,
        "storage_location": form["storage_location"].strip(),
        "facility": form.get("facility", "Central Pharmacy").strip() or "Central Pharmacy",
    }, None


def _enrich_medicine(med: dict) -> dict:
    enriched = dict(med)
    enriched["stock_status"] = get_stock_status(med)
    enriched["expiry_status"] = classify_expiry(med.get("expiry_date", ""))
    return enriched


@medicine_bp.route("/medicines")
@login_required
def list_medicines():
    """View, search, filter, and paginate medicine batches."""
    query = request.args.get("q", "").strip()
    category = request.args.get("category", "").strip()
    batch = request.args.get("batch", "").strip()
    supplier = request.args.get("supplier", "").strip()
    stock_filter = request.args.get("stock_status", "").strip().upper()
    expiry_filter = request.args.get("expiry_status", "").strip().upper()
    page = max(1, request.args.get("page", 1, type=int) or 1)
    per_page = 10

    raw_medicines = search_medicines(
        query=query,
        category=category,
        batch_number=batch,
        supplier=supplier,
    )
    enriched = [_enrich_medicine(m) for m in raw_medicines]

    if stock_filter:
        enriched = [m for m in enriched if m["stock_status"]["code"] == stock_filter]
    if expiry_filter:
        enriched = [m for m in enriched if m["expiry_status"]["code"] == expiry_filter]

    total_items = len(enriched)
    total_pages = max(1, math.ceil(total_items / per_page))
    page = min(page, total_pages)
    start = (page - 1) * per_page
    paged_medicines = enriched[start : start + per_page]

    all_meds = list_all_medicines()
    categories = sorted({m.get("category", "") for m in all_meds if m.get("category")} | set(MEDICINE_CATEGORIES))
    suppliers = list_all_suppliers()

    return render_template(
        "medicines/list.html",
        medicines=paged_medicines,
        categories=categories,
        suppliers=suppliers,
        page=page,
        total_pages=total_pages,
        total_items=total_items,
        per_page=per_page,
        filters={
            "q": query,
            "category": category,
            "batch": batch,
            "supplier": supplier,
            "stock_status": stock_filter,
            "expiry_status": expiry_filter,
        },
    )


def _handle_s3_upload(file_storage, folder: str, label: str) -> tuple[dict | None, str | None]:
    """Validate and upload a file to private Amazon S3 without failing silently."""
    if not file_storage or not file_storage.filename:
        return None, None
    if not current_app.config.get("S3_BUCKET_NAME"):
        return None, f"{label} upload skipped because S3_BUCKET_NAME is not configured."
    if not allowed_file(file_storage.filename):
        return None, f"Unsupported {label.lower()} file type."
    uploaded = upload_file_to_s3(file_storage, folder=folder)
    return uploaded, None


@medicine_bp.route("/medicines/add", methods=["GET", "POST"])
@manager_or_admin_required
def add_medicine():
    """Add a new medicine batch with duplicate batch prevention and automated alerting."""
    suppliers = list_all_suppliers()

    if request.method == "POST":
        data, error = _validate_medicine_form(request.form)
        if error:
            flash(error, "danger")
            return render_template(
                "medicines/add.html",
                categories=MEDICINE_CATEGORIES,
                units=UNITS,
                facilities=FACILITIES,
                suppliers=suppliers,
                form_data=request.form,
            )

        data["created_by"] = g.current_user["user_id"]
        doc_file = request.files.get("medicine_document")
        img_file = request.files.get("medicine_image")
        try:
            doc_up, doc_warn = _handle_s3_upload(doc_file, "uploads/medicines", "Invoice / Document")
            if doc_warn and doc_warn.startswith("Unsupported"):
                flash(doc_warn, "danger")
                return render_template(
                    "medicines/add.html",
                    categories=MEDICINE_CATEGORIES,
                    units=UNITS,
                    facilities=FACILITIES,
                    suppliers=suppliers,
                    form_data=request.form,
                )
            if doc_warn:
                flash(doc_warn, "warning")
            if doc_up:
                data["document_s3_key"] = doc_up["s3_key"]
                data["document_filename"] = doc_up["filename"]

            img_up, img_warn = _handle_s3_upload(img_file, "uploads/images", "Medicine Image")
            if img_warn and img_warn.startswith("Unsupported"):
                flash(img_warn, "danger")
                return render_template(
                    "medicines/add.html",
                    categories=MEDICINE_CATEGORIES,
                    units=UNITS,
                    facilities=FACILITIES,
                    suppliers=suppliers,
                    form_data=request.form,
                )
            if img_warn:
                flash(img_warn, "warning")
            if img_up:
                data["image_s3_key"] = img_up["s3_key"]
                data["image_filename"] = img_up["filename"]
        except Exception as exc:
            current_app.logger.warning("S3 upload failed: %s", exc)
            flash(f"File upload to S3 failed: {exc}", "warning")

        try:
            created = create_medicine(data)
            log_movement(
                medicine_id=created["medicine_id"],
                medicine_name=created["medicine_name"],
                batch_number=created["batch_number"],
                movement_type="IN",
                previous_quantity=0,
                updated_quantity=created["quantity"],
                user_id=g.current_user["user_id"],
                user_name=g.current_user["name"],
                reference_no=f"INIT-{created['batch_number']}",
                notes=f"New batch {created['batch_number']} added at {created['storage_location']}",
            )
            alerts = evaluate_medicine_alerts(created)
            flash(
                f"Medicine '{created['medicine_name']}' (Batch {created['batch_number']}) added successfully!"
                + (f" ({len(alerts)} automated alert generated.)" if alerts else ""),
                "success",
            )
            return redirect(url_for("medicines.batch_details", medicine_id=created["medicine_id"]))
        except ValueError as exc:
            flash(str(exc), "danger")
        except Exception as exc:
            current_app.logger.error("Failed to add medicine: %s", exc)
            flash(f"Failed to save medicine: {exc}", "danger")

        return render_template(
            "medicines/add.html",
            categories=MEDICINE_CATEGORIES,
            units=UNITS,
            facilities=FACILITIES,
            suppliers=suppliers,
            form_data=request.form,
        )

    return render_template(
        "medicines/add.html",
        categories=MEDICINE_CATEGORIES,
        units=UNITS,
        facilities=FACILITIES,
        suppliers=suppliers,
        form_data={},
    )


@medicine_bp.route("/medicines/<medicine_id>")
@login_required
def batch_details(medicine_id: str):
    """View full medicine batch details, supplier link, movement history, and alerts."""
    medicine = get_medicine_by_id(medicine_id)
    if not medicine:
        flash("Medicine batch record not found.", "danger")
        return redirect(url_for("medicines.list_medicines"))

    enriched = _enrich_medicine(medicine)
    supplier = get_supplier_by_id(medicine.get("supplier_id", ""))
    movements = get_movements_by_medicine(medicine_id, limit=50)
    all_alerts = list_recent_notifications(limit=100)
    batch_alerts = [a for a in all_alerts if a.get("medicine_id") == medicine_id]

    return render_template(
        "medicines/detail.html",
        medicine=enriched,
        supplier=supplier,
        movements=movements,
        batch_alerts=batch_alerts,
    )


@medicine_bp.route("/medicines/<medicine_id>/edit", methods=["GET", "POST"])
@manager_or_admin_required
def edit_medicine(medicine_id: str):
    """Edit an existing medicine batch."""
    medicine = get_medicine_by_id(medicine_id)
    if not medicine:
        flash("Medicine record not found.", "danger")
        return redirect(url_for("medicines.list_medicines"))

    suppliers = list_all_suppliers()

    if request.method == "POST":
        data, error = _validate_medicine_form(request.form)
        if error:
            flash(error, "danger")
            return render_template(
                "medicines/edit.html",
                medicine=_enrich_medicine(medicine),
                categories=MEDICINE_CATEGORIES,
                units=UNITS,
                facilities=FACILITIES,
                suppliers=suppliers,
            )

        doc_file = request.files.get("medicine_document")
        img_file = request.files.get("medicine_image")
        try:
            doc_up, doc_warn = _handle_s3_upload(doc_file, "uploads/medicines", "Invoice / Document")
            if doc_warn and doc_warn.startswith("Unsupported"):
                flash(doc_warn, "danger")
                return render_template(
                    "medicines/edit.html",
                    medicine=_enrich_medicine(medicine),
                    categories=MEDICINE_CATEGORIES,
                    units=UNITS,
                    facilities=FACILITIES,
                    suppliers=suppliers,
                )
            if doc_warn:
                flash(doc_warn, "warning")
            if doc_up:
                data["document_s3_key"] = doc_up["s3_key"]
                data["document_filename"] = doc_up["filename"]
                if medicine.get("document_s3_key"):
                    delete_s3_object(medicine["document_s3_key"])

            img_up, img_warn = _handle_s3_upload(img_file, "uploads/images", "Medicine Image")
            if img_warn and img_warn.startswith("Unsupported"):
                flash(img_warn, "danger")
                return render_template(
                    "medicines/edit.html",
                    medicine=_enrich_medicine(medicine),
                    categories=MEDICINE_CATEGORIES,
                    units=UNITS,
                    facilities=FACILITIES,
                    suppliers=suppliers,
                )
            if img_warn:
                flash(img_warn, "warning")
            if img_up:
                data["image_s3_key"] = img_up["s3_key"]
                data["image_filename"] = img_up["filename"]
                if medicine.get("image_s3_key"):
                    delete_s3_object(medicine["image_s3_key"])
        except Exception as exc:
            current_app.logger.warning("S3 replacement upload failed: %s", exc)
            flash(f"File upload to S3 failed: {exc}", "warning")

        try:
            prev_qty = int(medicine.get("quantity", 0))
            updated = update_medicine(medicine_id, data)
            if not updated:
                flash("Medicine could not be updated.", "danger")
                return redirect(url_for("medicines.list_medicines"))

            log_movement(
                medicine_id=medicine_id,
                medicine_name=updated["medicine_name"],
                batch_number=updated["batch_number"],
                movement_type="ADJUST" if prev_qty != updated["quantity"] else "UPDATE",
                previous_quantity=prev_qty,
                updated_quantity=updated["quantity"],
                user_id=g.current_user["user_id"],
                user_name=g.current_user["name"],
                notes="Updated batch details",
            )
            evaluate_medicine_alerts(updated)
            flash(f"Medicine '{updated['medicine_name']}' updated successfully.", "success")
            return redirect(url_for("medicines.batch_details", medicine_id=medicine_id))
        except ValueError as exc:
            flash(str(exc), "danger")
        except Exception as exc:
            current_app.logger.error("Failed to update medicine %s: %s", medicine_id, exc)
            flash(f"Error updating medicine: {exc}", "danger")

    return render_template(
        "medicines/edit.html",
        medicine=_enrich_medicine(medicine),
        categories=MEDICINE_CATEGORIES,
        units=UNITS,
        facilities=FACILITIES,
        suppliers=suppliers,
    )


@medicine_bp.route("/medicines/<medicine_id>/quantity", methods=["POST"])
@login_required
def adjust_quantity(medicine_id: str):
    """Record incoming or outgoing stock with strict negative-stock & expiry blocking."""
    medicine = get_medicine_by_id(medicine_id)
    if not medicine:
        flash("Medicine batch not found.", "danger")
        return redirect(url_for("medicines.list_medicines"))

    action = request.form.get("action", "out").strip().lower()
    next_page = request.form.get("next") or url_for("medicines.batch_details", medicine_id=medicine_id)
    reference_no = request.form.get("reference_no", "").strip()
    notes = request.form.get("notes", "").strip()

    try:
        delta = int(request.form.get("delta", 0))
    except ValueError:
        flash("Quantity change must be a whole number.", "danger")
        return redirect(next_page)

    if delta <= 0:
        flash("Quantity must be greater than zero.", "danger")
        return redirect(next_page)

    prev_qty = int(medicine.get("quantity", 0))

    if action in ("dispense", "out"):
        if not is_dispensable(medicine):
            flash(
                f"BLOCKED: '{medicine['medicine_name']}' (Batch {medicine['batch_number']}) is EXPIRED "
                f"and cannot be issued or treated as available stock.",
                "danger",
            )
            return redirect(next_page)
        if delta > prev_qty:
            flash(
                f"Insufficient stock for '{medicine['medicine_name']}'. Available: {prev_qty} {medicine.get('unit', 'units')}.",
                "danger",
            )
            return redirect(next_page)
        new_qty = prev_qty - delta
        movement_type = "OUT"
    elif action in ("restock", "in"):
        new_qty = prev_qty + delta
        movement_type = "IN"
    elif action == "adjust":
        if g.current_user.get("role") not in ("Admin", "Inventory Manager"):
            flash("Only Admin or Inventory Manager can perform direct stock overrides.", "danger")
            return redirect(next_page)
        new_qty = delta
        movement_type = "ADJUST"
    else:
        flash("Invalid stock movement action.", "danger")
        return redirect(next_page)

    if new_qty < 0:
        flash("Stock quantity cannot become negative.", "danger")
        return redirect(next_page)

    updated = update_medicine_quantity(medicine_id, new_qty)
    if updated:
        log_movement(
            medicine_id=medicine_id,
            medicine_name=updated["medicine_name"],
            batch_number=updated["batch_number"],
            movement_type=movement_type,
            previous_quantity=prev_qty,
            updated_quantity=new_qty,
            user_id=g.current_user["user_id"],
            user_name=g.current_user["name"],
            reference_no=reference_no,
            notes=notes or f"Stock {movement_type}: {prev_qty} -> {new_qty}",
        )
        alerts = evaluate_medicine_alerts(updated)
        flash(
            f"Stock {movement_type} recorded for '{updated['medicine_name']}': {prev_qty} -> {new_qty} {updated.get('unit', '')}."
            + (f" Generated {len(alerts)} alert(s)." if alerts else ""),
            "success",
        )
    return redirect(next_page)


@medicine_bp.route("/medicines/<medicine_id>/delete", methods=["POST"])
@manager_or_admin_required
def remove_medicine(medicine_id: str):
    """Delete a medicine batch and log the audit record."""
    deleted = delete_medicine(medicine_id)
    if not deleted:
        flash("Medicine not found or already deleted.", "warning")
        return redirect(url_for("medicines.list_medicines"))

    if current_app.config.get("S3_BUCKET_NAME"):
        for key_field in ("document_s3_key", "image_s3_key"):
            if deleted.get(key_field):
                try:
                    delete_s3_object(deleted[key_field])
                except Exception as exc:
                    current_app.logger.warning("S3 cleanup warning: %s", exc)

    log_movement(
        medicine_id=medicine_id,
        medicine_name=deleted.get("medicine_name", "Unknown"),
        batch_number=deleted.get("batch_number", ""),
        movement_type="DELETE",
        previous_quantity=int(deleted.get("quantity", 0)),
        updated_quantity=0,
        user_id=g.current_user["user_id"],
        user_name=g.current_user["name"],
        notes=f"Deleted batch {deleted.get('batch_number', '')}",
    )
    flash(f"Medicine batch '{deleted.get('medicine_name')}' deleted.", "info")
    return redirect(url_for("medicines.list_medicines"))


@medicine_bp.route("/medicines/<medicine_id>/document")
@login_required
def download_document(medicine_id: str):
    """Generate a short-lived S3 pre-signed URL for a medicine's attached document."""
    medicine = get_medicine_by_id(medicine_id)
    if not medicine or not medicine.get("document_s3_key"):
        flash("No document attached to this medicine batch.", "warning")
        return redirect(url_for("medicines.batch_details", medicine_id=medicine_id))
    if not current_app.config.get("S3_BUCKET_NAME"):
        flash("S3_BUCKET_NAME is not configured.", "warning")
        return redirect(url_for("medicines.batch_details", medicine_id=medicine_id))

    url = generate_presigned_download_url(
        medicine["document_s3_key"],
        expiration=300,
        download_name=medicine.get("document_filename") or "medicine-document",
    )
    return redirect(url)


@medicine_bp.route("/medicines/<medicine_id>/image")
@login_required
def view_image(medicine_id: str):
    """Generate a short-lived S3 pre-signed URL for a medicine's private image."""
    medicine = get_medicine_by_id(medicine_id)
    if not medicine or not medicine.get("image_s3_key"):
        flash("No image attached to this medicine batch.", "warning")
        return redirect(url_for("medicines.batch_details", medicine_id=medicine_id))
    if not current_app.config.get("S3_BUCKET_NAME"):
        flash("S3_BUCKET_NAME is not configured.", "warning")
        return redirect(url_for("medicines.batch_details", medicine_id=medicine_id))

    url = generate_presigned_download_url(
        medicine["image_s3_key"],
        expiration=300,
        download_name=None,
    )
    return redirect(url)


@medicine_bp.route("/api/medicines")
@login_required
def api_list_medicines():
    """Protected JSON endpoint for medicines with search and filter support."""
    q = request.args.get("q", "")
    category = request.args.get("category", "")
    batch = request.args.get("batch", "")
    supplier = request.args.get("supplier", "")
    items = [
        _enrich_medicine(m)
        for m in search_medicines(query=q, category=category, batch_number=batch, supplier=supplier)
    ]
    return jsonify({"count": len(items), "medicines": items})
