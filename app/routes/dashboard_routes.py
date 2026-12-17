"""Dashboard routes computing real-time KPIs and Chart.js datasets from the database."""

from collections import defaultdict
from flask import Blueprint, jsonify, render_template

from app.auth.decorators import login_required
from app.database.activities_repo import get_recent_movements
from app.database.medicines_repo import list_all_medicines
from app.database.notifications_repo import list_recent_notifications
from app.database.suppliers_repo import list_all_suppliers
from app.expiry_monitoring.tracker import categorize_medicines_by_expiry, is_dispensable
from app.stock_monitoring.monitor import get_low_stock_medicines

dashboard_bp = Blueprint("dashboard", __name__)


def _build_dashboard_context() -> dict:
    medicines = list_all_medicines()
    suppliers = list_all_suppliers()
    movements = get_recent_movements(limit=10)
    notifications = list_recent_notifications(limit=30)

    low_stock_meds = get_low_stock_medicines(medicines)
    expiry_buckets = categorize_medicines_by_expiry(medicines)

    total_medicines = len(medicines)
    # Never treat expired stock as available stock!
    available_quantity = sum(
        int(m.get("quantity", 0)) for m in medicines if is_dispensable(m)
    )
    expired_quantity = sum(
        int(m.get("quantity", 0)) for m in expiry_buckets["expired"]
    )
    available_value = sum(
        int(m.get("quantity", 0)) * float(m.get("purchase_price", 0))
        for m in medicines
        if is_dispensable(m)
    )

    category_quantities = defaultdict(int)
    for med in medicines:
        if is_dispensable(med):
            category_quantities[med.get("category", "Uncategorized")] += int(med.get("quantity", 0))

    nearing_expiry = expiry_buckets["expiring_30"] + expiry_buckets["expiring_60"]
    out_of_stock_count = sum(1 for m in medicines if int(m.get("quantity", 0)) == 0)
    low_only_count = max(0, len(low_stock_meds) - out_of_stock_count)
    healthy_stock_count = max(0, total_medicines - len(low_stock_meds))
    unread_alerts = [n for n in notifications if n.get("status", "UNREAD") == "UNREAD"]

    chart_data = {
        "categories": list(category_quantities.keys()),
        "category_quantities": list(category_quantities.values()),
        "expiry_counts": [
            len(expiry_buckets["valid"]),
            len(expiry_buckets["expiring_60"]),
            len(expiry_buckets["expiring_30"]),
            len(expiry_buckets["expired"]),
        ],
        "stock_counts": [
            healthy_stock_count,
            low_only_count,
            out_of_stock_count,
        ],
    }

    return {
        "total_medicines": total_medicines,
        "total_quantity": available_quantity,
        "expired_quantity": expired_quantity,
        "total_inventory_value": round(available_value, 2),
        "low_stock_count": len(low_stock_meds),
        "out_of_stock_count": out_of_stock_count,
        "expired_count": len(expiry_buckets["expired"]),
        "expiring_30_count": len(expiry_buckets["expiring_30"]),
        "expiring_60_count": len(expiry_buckets["expiring_60"]),
        "nearing_expiry_count": len(nearing_expiry),
        "total_suppliers": len(suppliers),
        "unread_alerts_count": len(unread_alerts),
        "low_stock_medicines": low_stock_meds[:6],
        "expired_medicines": expiry_buckets["expired"][:5],
        "nearing_expiry_medicines": nearing_expiry[:5],
        "recent_activities": movements,
        "recent_notifications": notifications[:6],
        "chart_data": chart_data,
    }


@dashboard_bp.route("/dashboard")
@login_required
def index():
    """Render the MediStock Dashboard backed by live database data."""
    ctx = _build_dashboard_context()
    return render_template("dashboard.html", **ctx)


@dashboard_bp.route("/api/dashboard-summary")
@login_required
def api_summary():
    """Protected JSON endpoint returning live dashboard KPIs and chart datasets."""
    ctx = _build_dashboard_context()
    return jsonify(
        {
            "total_medicines": ctx["total_medicines"],
            "total_quantity": ctx["total_quantity"],
            "expired_quantity": ctx["expired_quantity"],
            "total_inventory_value": ctx["total_inventory_value"],
            "low_stock_count": ctx["low_stock_count"],
            "expired_count": ctx["expired_count"],
            "nearing_expiry_count": ctx["nearing_expiry_count"],
            "total_suppliers": ctx["total_suppliers"],
            "unread_alerts_count": ctx["unread_alerts_count"],
            "chart_data": ctx["chart_data"],
        }
    )
