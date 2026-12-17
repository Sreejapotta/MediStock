"""Unified automated alert evaluation for stock thresholds and batch expiry."""

from app.expiry_monitoring.tracker import evaluate_expiry_and_notify
from app.stock_monitoring.monitor import evaluate_stock_and_notify


def evaluate_medicine_alerts(medicine: dict) -> list[dict]:
    """Run both stock-level and expiry checks for a single medicine batch."""
    created = []
    stock_alert = evaluate_stock_and_notify(medicine)
    if stock_alert:
        created.append(stock_alert)
    expiry_alert = evaluate_expiry_and_notify(medicine)
    if expiry_alert:
        created.append(expiry_alert)
    return created


def run_full_inventory_scan(medicines: list[dict]) -> dict:
    """Scan all medicines for low-stock, out-of-stock, expiring-30d, and expired alerts."""
    stock_alerts = 0
    expiry_alerts = 0
    for med in medicines:
        if evaluate_stock_and_notify(med):
            stock_alerts += 1
        if evaluate_expiry_and_notify(med):
            expiry_alerts += 1
    return {
        "scanned": len(medicines),
        "stock_alerts": stock_alerts,
        "expiry_alerts": expiry_alerts,
        "total_new_alerts": stock_alerts + expiry_alerts,
    }
