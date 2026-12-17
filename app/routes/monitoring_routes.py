"""Stock management, expiry tracking, and notifications & alerts centre routes."""

import math
from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from app.auth.decorators import login_required, manager_or_admin_required
from app.database.activities_repo import filter_movements, log_movement
from app.database.medicines_repo import get_medicine_by_id, list_all_medicines, update_medicine_quantity
from app.database.notifications_repo import (
    list_recent_notifications,
    mark_all_notifications_read,
    update_notification_status,
)
from app.expiry_monitoring.tracker import (
    categorize_medicines_by_expiry,
    classify_expiry,
    is_dispensable,
    run_expiry_notifications,
)
from app.notifications.alert_engine import evaluate_medicine_alerts, run_full_inventory_scan
from app.notifications.sns_service import is_sns_configured, list_topic_subscriptions
from app.stock_monitoring.monitor import get_low_stock_medicines, get_stock_status

monitoring_bp = Blueprint("monitoring", __name__)


@monitoring_bp.route("/stock-management", methods=["GET", "POST"])
@monitoring_bp.route("/stock-monitoring")
@login_required
def stock_management():
    """Stock management: record incoming/outgoing movements and inspect history."""
    if request.method == "POST":
        medicine_id = request.form.get("medicine_id", "").strip()
        movement_type = request.form.get("movement_type", "IN").strip().upper()
        reference_no = request.form.get("reference_no", "").strip()
        notes = request.form.get("notes", "").strip()

        if not medicine_id:
            flash("Please select a medicine batch.", "danger")
            return redirect(url_for("monitoring.stock_management"))

        medicine = get_medicine_by_id(medicine_id)
        if not medicine:
            flash("Selected medicine batch was not found.", "danger")
            return redirect(url_for("monitoring.stock_management"))

        try:
            qty_delta = int(request.form.get("quantity", 0))
        except ValueError:
            flash("Quantity must be a valid whole number.", "danger")
            return redirect(url_for("monitoring.stock_management"))

        if qty_delta <= 0:
            flash("Movement quantity must be greater than zero.", "danger")
            return redirect(url_for("monitoring.stock_management"))

        prev_qty = int(medicine.get("quantity", 0))
        if movement_type == "IN":
            new_qty = prev_qty + qty_delta
        elif movement_type == "OUT":
            if not is_dispensable(medicine):
                flash(
                    f"BLOCKED: '{medicine['medicine_name']}' (Batch {medicine['batch_number']}) is EXPIRED "
                    f"and cannot be issued from available stock.",
                    "danger",
                )
                return redirect(url_for("monitoring.stock_management"))
            if qty_delta > prev_qty:
                flash(
                    f"Insufficient stock for '{medicine['medicine_name']}'. Available: {prev_qty} {medicine.get('unit', 'units')}.",
                    "danger",
                )
                return redirect(url_for("monitoring.stock_management"))
            new_qty = prev_qty - qty_delta
        else:
            flash("Invalid movement type. Choose Incoming (IN) or Outgoing (OUT).", "danger")
            return redirect(url_for("monitoring.stock_management"))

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
                notes=notes or f"{movement_type} {qty_delta} {updated.get('unit', 'units')}",
            )
            alerts = evaluate_medicine_alerts(updated)
            flash(
                f"Recorded {movement_type} of {qty_delta} for '{updated['medicine_name']}' "
                f"({prev_qty} -> {new_qty})."
                + (f" Generated {len(alerts)} alert(s)." if alerts else ""),
                "success",
            )
        return redirect(url_for("monitoring.stock_management"))

    medicines = list_all_medicines()
    enriched = []
    for med in medicines:
        item = dict(med)
        item["stock_status"] = get_stock_status(med)
        item["expiry_status"] = classify_expiry(med.get("expiry_date", ""))
        threshold = max(1, int(med.get("min_stock_threshold", 1)))
        item["coverage_pct"] = min(100, round((int(med.get("quantity", 0)) / threshold) * 100))
        enriched.append(item)

    enriched.sort(key=lambda m: (not m["stock_status"]["is_low"], m["coverage_pct"]))
    low_count = sum(1 for m in enriched if m["stock_status"]["is_low"])

    q = request.args.get("q", "").strip()
    mtype = request.args.get("type", "").strip().upper()
    page = max(1, request.args.get("page", 1, type=int) or 1)
    per_page = 10

    movements = filter_movements(query=q, movement_type=mtype, limit=500)
    total_movements = len(movements)
    total_pages = max(1, math.ceil(total_movements / per_page))
    page = min(page, total_pages)
    paged_movements = movements[(page - 1) * per_page : page * per_page]

    return render_template(
        "monitoring/stock_management.html",
        medicines=enriched,
        low_count=low_count,
        healthy_count=len(enriched) - low_count,
        movements=paged_movements,
        page=page,
        total_pages=total_pages,
        total_movements=total_movements,
        filters={"q": q, "type": mtype},
    )


@monitoring_bp.route("/expiry-tracking")
@login_required
def expiry_tracking():
    """Track expired, <=30d, <=60d, and valid medicine batches with date filtering."""
    medicines = list_all_medicines()
    buckets = categorize_medicines_by_expiry(medicines)

    bucket_filter = request.args.get("bucket", "all").strip().lower()
    expiry_from = request.args.get("expiry_from", "").strip()
    expiry_to = request.args.get("expiry_to", "").strip()
    q = request.args.get("q", "").strip().lower()

    if bucket_filter == "expired":
        filtered = buckets["expired"]
    elif bucket_filter == "30":
        filtered = buckets["expiring_30"]
    elif bucket_filter == "60":
        filtered = buckets["expiring_60"]
    elif bucket_filter == "valid":
        filtered = buckets["valid"]
    else:
        filtered = (
            buckets["expired"]
            + buckets["expiring_30"]
            + buckets["expiring_60"]
            + buckets["valid"]
        )

    final_rows = []
    for med in filtered:
        exp = med.get("expiry_date", "")
        if expiry_from and exp < expiry_from:
            continue
        if expiry_to and exp > expiry_to:
            continue
        if q:
            hay = f"{med.get('medicine_name', '')} {med.get('batch_number', '')} {med.get('category', '')}".lower()
            if q not in hay:
                continue
        final_rows.append(med)

    return render_template(
        "monitoring/expiry_tracking.html",
        buckets=buckets,
        filtered_medicines=final_rows,
        filters={
            "bucket": bucket_filter,
            "expiry_from": expiry_from,
            "expiry_to": expiry_to,
            "q": q,
        },
    )


@monitoring_bp.route("/expiry-tracking/check", methods=["POST"])
@login_required
def trigger_expiry_check():
    """Run automated expiry scan and generate deduplicated alerts."""
    medicines = list_all_medicines()
    sent = run_expiry_notifications(medicines)
    flash(f"Expiry monitoring scan complete. {len(sent)} new alert(s) generated.", "info")
    return redirect(url_for("monitoring.expiry_tracking"))


@monitoring_bp.route("/notifications")
@monitoring_bp.route("/low-stock-alerts")
@login_required
def notifications_centre():
    """Notifications and alerts centre with status management and AWS SNS status."""
    medicines = list_all_medicines()
    low_stock = get_low_stock_medicines(medicines)
    buckets = categorize_medicines_by_expiry(medicines)

    type_filter = request.args.get("type", "").strip().upper()
    status_filter = request.args.get("status", "").strip().upper()

    all_notifications = list_recent_notifications(limit=200)
    filtered_notifications = []
    for n in all_notifications:
        if type_filter and n.get("notification_type", "").upper() != type_filter:
            continue
        if status_filter and n.get("status", "UNREAD").upper() != status_filter:
            continue
        filtered_notifications.append(n)

    unread_count = sum(1 for n in all_notifications if n.get("status", "UNREAD") == "UNREAD")
    subscriptions = list_topic_subscriptions()

    return render_template(
        "monitoring/notifications.html",
        low_stock_medicines=low_stock,
        expired_medicines=buckets["expired"],
        expiring_30_medicines=buckets["expiring_30"],
        notifications=filtered_notifications,
        unread_count=unread_count,
        sns_configured=is_sns_configured(),
        subscriptions=subscriptions,
        filters={"type": type_filter, "status": status_filter},
    )


@monitoring_bp.route("/notifications/scan", methods=["POST"])
@monitoring_bp.route("/low-stock-alerts/check", methods=["POST"])
@login_required
def trigger_full_scan():
    """Scan all inventory batches for low-stock and expiry conditions."""
    medicines = list_all_medicines()
    result = run_full_inventory_scan(medicines)
    flash(
        f"Inventory alert scan finished across {result['scanned']} batch(es): "
        f"{result['stock_alerts']} stock alert(s) and {result['expiry_alerts']} expiry alert(s) created.",
        "info",
    )
    return redirect(url_for("monitoring.notifications_centre"))


@monitoring_bp.route("/notifications/<notification_id>/status", methods=["POST"])
@login_required
def set_notification_status(notification_id: str):
    """Acknowledge or resolve an alert."""
    new_status = request.form.get("status", "ACKNOWLEDGED").strip().upper()
    if new_status not in ("ACKNOWLEDGED", "RESOLVED", "UNREAD"):
        flash("Invalid alert status.", "danger")
        return redirect(url_for("monitoring.notifications_centre"))

    updated = update_notification_status(
        notification_id, new_status, actor_name=g.current_user["name"]
    )
    if updated:
        flash(f"Alert marked as {new_status}.", "success")
    else:
        flash("Notification not found.", "warning")
    return redirect(url_for("monitoring.notifications_centre"))


@monitoring_bp.route("/notifications/mark-all-read", methods=["POST"])
@login_required
def mark_all_read():
    """Mark all unread notifications as acknowledged."""
    count = mark_all_notifications_read(actor_name=g.current_user["name"])
    flash(f"Marked {count} alert(s) as acknowledged.", "success")
    return redirect(url_for("monitoring.notifications_centre"))
