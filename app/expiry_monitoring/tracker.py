"""Expiry date calculations, dispensing guard, and deduplicated expiry alerting."""

from datetime import date, datetime, timezone

from app.database.dynamodb_service import today_iso
from app.database.notifications_repo import has_sent_alert_recently, record_notification
from app.notifications.sns_service import publish_sns_alert


def classify_expiry(expiry_date_str: str, reference_date: date | None = None) -> dict:
    """Classify a medicine's expiry date into EXPIRED, EXPIRING_30, EXPIRING_60, or VALID."""
    ref = reference_date or datetime.now(timezone.utc).date()
    try:
        exp_date = datetime.strptime(expiry_date_str.strip(), "%Y-%m-%d").date()
    except (ValueError, AttributeError):
        return {
            "code": "UNKNOWN",
            "label": "Invalid Date",
            "badge": "secondary",
            "days_remaining": None,
            "dispensable": False,
        }

    days = (exp_date - ref).days
    if days < 0:
        return {
            "code": "EXPIRED",
            "label": f"Expired ({abs(days)}d ago)",
            "badge": "danger",
            "days_remaining": days,
            "dispensable": False,
        }
    if days <= 30:
        return {
            "code": "EXPIRING_30",
            "label": f"Expiring in {days}d",
            "badge": "warning",
            "days_remaining": days,
            "dispensable": True,
        }
    if days <= 60:
        return {
            "code": "EXPIRING_60",
            "label": f"Expiring in {days}d",
            "badge": "info",
            "days_remaining": days,
            "dispensable": True,
        }
    return {
        "code": "VALID",
        "label": "Valid",
        "badge": "success",
        "days_remaining": days,
        "dispensable": True,
    }


def is_dispensable(medicine: dict, reference_date: date | None = None) -> bool:
    """Return False if the medicine batch is expired or has an invalid expiry date."""
    info = classify_expiry(medicine.get("expiry_date", ""), reference_date=reference_date)
    return info["dispensable"]


def categorize_medicines_by_expiry(
    medicines: list[dict], reference_date: date | None = None
) -> dict:
    """Partition medicines into expired, expiring_30, expiring_60, and valid buckets."""
    buckets = {"expired": [], "expiring_30": [], "expiring_60": [], "valid": []}
    for med in medicines:
        info = classify_expiry(med.get("expiry_date", ""), reference_date=reference_date)
        enriched = dict(med)
        enriched["expiry_status"] = info
        code = info["code"]
        if code == "EXPIRED":
            buckets["expired"].append(enriched)
        elif code == "EXPIRING_30":
            buckets["expiring_30"].append(enriched)
        elif code == "EXPIRING_60":
            buckets["expiring_60"].append(enriched)
        else:
            buckets["valid"].append(enriched)

    for key in buckets:
        buckets[key].sort(key=lambda m: m.get("expiry_date", "9999-12-31"))
    return buckets


def evaluate_expiry_and_notify(med: dict) -> dict | None:
    """Check a single medicine batch for expiry alerts (EXPIRED or <=30d) and deduplicate."""
    info = classify_expiry(med.get("expiry_date", ""))
    code = info["code"]
    if code not in ("EXPIRED", "EXPIRING_30"):
        return None

    med_id = med["medicine_id"]
    med_name = med["medicine_name"]
    batch_num = med.get("batch_number", "N/A")
    dedup_key = f"{med_id}#{code}#{today_iso()}"

    if has_sent_alert_recently(med_id, code, dedup_key):
        return None

    if code == "EXPIRED":
        severity = "CRITICAL"
        subject = f"[MediStock CRITICAL] EXPIRED Batch: {med_name}"
        msg = (
            f"CRITICAL EXPIRED MEDICINE ALERT\n\n"
            f"Medicine: {med_name}\n"
            f"Batch: {batch_num}\n"
            f"Expiry Date: {med.get('expiry_date')}\n"
            f"Quantity on Hand: {med.get('quantity', 0)} {med.get('unit', 'Units')}\n\n"
            f"Action Required: Quarantine immediately. Expired stock is excluded from available stock."
        )
        short_msg = f"CRITICAL EXPIRED: {med_name} (Batch {batch_num}) expired on {med.get('expiry_date')}."
    else:
        severity = "WARNING"
        subject = f"[MediStock Alert] Expiring Soon ({info['days_remaining']}d): {med_name}"
        msg = (
            f"EXPIRY WARNING (<= 30 DAYS)\n\n"
            f"Medicine: {med_name}\n"
            f"Batch: {batch_num}\n"
            f"Expiry Date: {med.get('expiry_date')} ({info['days_remaining']} days left)\n"
            f"Quantity on Hand: {med.get('quantity', 0)} {med.get('unit', 'Units')}\n"
        )
        short_msg = (
            f"Expiring in {info['days_remaining']} days: {med_name} "
            f"(Batch {batch_num}, Qty {med.get('quantity', 0)})."
        )

    channel, status, _ = publish_sns_alert(subject, msg)
    return record_notification(
        medicine_id=med_id,
        medicine_name=med_name,
        batch_number=batch_num,
        notification_type=code,
        severity=severity,
        message=short_msg,
        channel=channel,
        delivery_status=status,
        dedup_key=dedup_key,
    )


def run_expiry_notifications(medicines: list[dict]) -> list[dict]:
    """Run deduplicated expiry alerts across all medicine batches."""
    sent_records = []
    for med in medicines:
        rec = evaluate_expiry_and_notify(med)
        if rec:
            sent_records.append(rec)
    return sent_records
