"""AWS Lambda function for scheduled daily stock & expiry monitoring via EventBridge."""

from datetime import datetime, timezone
import json
import logging
import os
import uuid
import boto3
from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

MEDICINES_TABLE = os.environ.get("DYNAMODB_MEDICINES_TABLE", "MediStock_Medicines")
NOTIFICATIONS_TABLE = os.environ.get("DYNAMODB_NOTIFICATIONS_TABLE", "MediStock_Notifications")
SNS_TOPIC_ARN = os.environ.get("SNS_TOPIC_ARN", "")


def _get_dynamodb():
    return boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "ap-south-1"))


def _get_sns():
    return boto3.client("sns", region_name=os.environ.get("AWS_REGION", "ap-south-1"))


def _scan_all(table) -> list[dict]:
    items = []
    resp = table.scan()
    items.extend(resp.get("Items", []))
    while "LastEvaluatedKey" in resp:
        resp = table.scan(ExclusiveStartKey=resp["LastEvaluatedKey"])
        items.extend(resp.get("Items", []))
    return items


def _already_notified_today(notifications: list[dict], dedup_key: str) -> bool:
    return any(
        n.get("dedup_key") == dedup_key and n.get("delivery_status") in ("SENT", "LOCAL_LOGGED")
        for n in notifications
    )


def _send_and_record(
    notif_table,
    existing_notifications: list[dict],
    medicine: dict,
    alert_type: str,
    severity: str,
    subject: str,
    message: str,
    today_str: str,
) -> bool:
    med_id = medicine["medicine_id"]
    dedup_key = f"{med_id}#{alert_type}#{today_str}"
    if _already_notified_today(existing_notifications, dedup_key):
        return False

    status = "FAILED"
    channel = "LOCAL"
    if SNS_TOPIC_ARN:
        try:
            _get_sns().publish(TopicArn=SNS_TOPIC_ARN, Subject=subject[:100], Message=message)
            status = "SENT"
            channel = "SNS"
        except (BotoCoreError, ClientError) as exc:
            logger.error("SNS publish failed for %s: %s", med_id, exc)
    else:
        logger.warning("SNS_TOPIC_ARN is unset in Lambda environment.")

    record = {
        "notification_id": str(uuid.uuid4()),
        "entity_type": "NOTIFICATION",
        "medicine_id": med_id,
        "medicine_name": medicine.get("medicine_name", "Unknown"),
        "batch_number": medicine.get("batch_number", "N/A"),
        "notification_type": alert_type,
        "severity": severity,
        "dedup_key": dedup_key,
        "message": message.splitlines()[0][:240],
        "channel": channel,
        "delivery_status": status,
        "status": "UNREAD",
        "notification_date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "acknowledged_by": "",
        "acknowledged_at": "",
    }
    notif_table.put_item(Item=record)
    existing_notifications.append(record)
    return status == "SENT"


def lambda_handler(event, context):
    """EventBridge-triggered handler checking low stock and expiry across DynamoDB."""
    today = datetime.now(timezone.utc).date()
    today_str = today.strftime("%Y-%m-%d")

    ddb = _get_dynamodb()
    med_table = ddb.Table(MEDICINES_TABLE)
    notif_table = ddb.Table(NOTIFICATIONS_TABLE)

    medicines = _scan_all(med_table)
    existing_notifications = _scan_all(notif_table)

    summary = {"checked": len(medicines), "low_stock_alerts": 0, "expiry_alerts": 0}

    for med in medicines:
        name = med.get("medicine_name", "Unknown")
        batch = med.get("batch_number", "N/A")
        qty = int(med.get("quantity", 0))
        min_stock = int(med.get("min_stock_threshold", 0))

        # 1. Stock threshold check (out of stock & low stock)
        if qty == 0:
            sent = _send_and_record(
                notif_table,
                existing_notifications,
                med,
                "OUT_OF_STOCK",
                "CRITICAL",
                f"[MediStock CRITICAL] Out of Stock: {name}",
                f"OUT OF STOCK: {name} (Batch {batch}) has 0 units remaining (minimum: {min_stock}).",
                today_str,
            )
            if sent:
                summary["low_stock_alerts"] += 1
        elif qty <= min_stock:
            sent = _send_and_record(
                notif_table,
                existing_notifications,
                med,
                "LOW_STOCK",
                "WARNING",
                f"[MediStock Daily] Low Stock: {name}",
                f"LOW STOCK ALERT: {name} (Batch {batch}) has {qty} units (minimum: {min_stock}).",
                today_str,
            )
            if sent:
                summary["low_stock_alerts"] += 1

        # 2. Expiry check
        exp_str = med.get("expiry_date", "")
        try:
            exp_date = datetime.strptime(exp_str, "%Y-%m-%d").date()
        except ValueError:
            continue

        days_left = (exp_date - today).days
        if days_left < 0:
            sent = _send_and_record(
                notif_table,
                existing_notifications,
                med,
                "EXPIRED",
                "CRITICAL",
                f"[MediStock Daily] EXPIRED: {name}",
                f"EXPIRED MEDICINE: {name} (Batch {batch}) expired on {exp_str}. Quarantine immediately.",
                today_str,
            )
            if sent:
                summary["expiry_alerts"] += 1
        elif days_left <= 30:
            sent = _send_and_record(
                notif_table,
                existing_notifications,
                med,
                "EXPIRING_30",
                "WARNING",
                f"[MediStock Daily] Expiring in {days_left}d: {name}",
                f"EXPIRY WARNING: {name} (Batch {batch}) expires in {days_left} days ({exp_str}).",
                today_str,
            )
            if sent:
                summary["expiry_alerts"] += 1
        elif days_left <= 60:
            sent = _send_and_record(
                notif_table,
                existing_notifications,
                med,
                "EXPIRING_60",
                "WARNING",
                f"[MediStock Daily] Expiring in {days_left}d: {name}",
                f"EXPIRY NOTICE: {name} (Batch {batch}) expires in {days_left} days ({exp_str}).",
                today_str,
            )
            if sent:
                summary["expiry_alerts"] += 1

    logger.info("MediStock daily monitor completed: %s", json.dumps(summary))
    return {"statusCode": 200, "body": json.dumps(summary)}
