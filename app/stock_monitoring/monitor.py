"""Low-stock detection, dashboard filtering, and deduplicated automated alerting."""

from app.database.dynamodb_service import today_iso
from app.database.notifications_repo import has_sent_alert_recently, record_notification
from app.notifications.sns_service import publish_sns_alert


def is_low_stock(medicine: dict) -> bool:
    """Return True when quantity is less than or equal to the minimum stock threshold."""
    qty = int(medicine.get("quantity", 0))
    threshold = int(medicine.get("min_stock_threshold", 0))
    return qty <= threshold


def get_stock_status(medicine: dict) -> dict:
    """Return display status metadata for a medicine's stock level."""
    qty = int(medicine.get("quantity", 0))
    threshold = int(medicine.get("min_stock_threshold", 0))
    if qty == 0:
        return {"code": "OUT_OF_STOCK", "label": "Out of Stock", "badge": "danger", "is_low": True}
    if qty <= threshold:
        return {"code": "LOW_STOCK", "label": "Low Stock", "badge": "warning", "is_low": True}
    return {"code": "IN_STOCK", "label": "In Stock", "badge": "success", "is_low": False}


def get_low_stock_medicines(medicines: list[dict]) -> list[dict]:
    """Filter medicines whose quantity is less than or equal to minimum threshold."""
    low = []
    for med in medicines:
        status = get_stock_status(med)
        if status["is_low"]:
            enriched = dict(med)
            enriched["stock_status"] = status
            enriched["deficit"] = max(
                0, int(med.get("min_stock_threshold", 0)) - int(med.get("quantity", 0))
            )
            low.append(enriched)
    low.sort(key=lambda m: (int(m.get("quantity", 0)), -m["deficit"]))
    return low


def evaluate_stock_and_notify(medicine: dict) -> dict | None:
    """Check if a medicine is <= minimum threshold and trigger a deduplicated alert."""
    if not is_low_stock(medicine):
        return None

    medicine_id = medicine["medicine_id"]
    medicine_name = medicine["medicine_name"]
    batch_number = medicine.get("batch_number", "N/A")
    qty = int(medicine.get("quantity", 0))
    threshold = int(medicine.get("min_stock_threshold", 0))

    alert_type = "OUT_OF_STOCK" if qty == 0 else "LOW_STOCK"
    severity = "CRITICAL" if qty == 0 else "WARNING"
    dedup_key = f"{medicine_id}#{alert_type}#{today_iso()}"

    if has_sent_alert_recently(medicine_id, alert_type, dedup_key):
        return None

    subject = (
        f"[MediStock CRITICAL] Out of Stock: {medicine_name}"
        if qty == 0
        else f"[MediStock Alert] Low Stock: {medicine_name}"
    )
    message = (
        f"{alert_type.replace('_', ' ')} ALERT\n\n"
        f"Medicine: {medicine_name}\n"
        f"Batch Number: {batch_number}\n"
        f"Current Quantity: {qty} {medicine.get('unit', 'Units')}\n"
        f"Minimum Threshold: {threshold}\n"
        f"Supplier: {medicine.get('supplier', 'N/A')}\n\n"
        f"Please restock immediately via the MediStock dashboard."
    )
    channel, delivery_status, _ = publish_sns_alert(subject, message)
    short_msg = (
        f"OUT OF STOCK: {medicine_name} (Batch {batch_number}) has 0 {medicine.get('unit', 'units')} remaining (Min: {threshold})."
        if qty == 0
        else f"Low stock: {medicine_name} (Batch {batch_number}) has {qty} {medicine.get('unit', 'units')} (Min: {threshold})."
    )
    return record_notification(
        medicine_id=medicine_id,
        medicine_name=medicine_name,
        batch_number=batch_number,
        notification_type=alert_type,
        severity=severity,
        message=short_msg,
        channel=channel,
        delivery_status=delivery_status,
        dedup_key=dedup_key,
    )
