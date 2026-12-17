"""Notification repository for automated stock/expiry alerts, history, and deduplication."""

import uuid
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from app.database.dynamodb_service import (
    deserialize_item,
    get_table,
    is_dynamodb_active,
    today_iso,
    utc_now_iso,
)
from app.database.sqlite_service import get_sqlite_conn


def record_notification(
    medicine_id: str,
    medicine_name: str,
    notification_type: str,
    message: str,
    delivery_status: str,
    dedup_key: str = "",
    batch_number: str = "",
    severity: str = "WARNING",
    channel: str = "LOCAL",
) -> dict:
    """Persist an automated alert notification."""
    now = utc_now_iso()
    item = {
        "notification_id": str(uuid.uuid4()),
        "entity_type": "NOTIFICATION",
        "medicine_id": medicine_id,
        "medicine_name": medicine_name,
        "batch_number": batch_number,
        "notification_type": notification_type,
        "severity": severity,
        "dedup_key": dedup_key or f"{medicine_id}#{notification_type}#{today_iso()}",
        "message": message,
        "channel": channel,
        "delivery_status": delivery_status,
        "status": "UNREAD",
        "notification_date": now,
        "acknowledged_by": "",
        "acknowledged_at": "",
    }

    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            conn.execute(
                """
                INSERT INTO notifications (
                    notification_id, entity_type, medicine_id, medicine_name, batch_number,
                    notification_type, severity, dedup_key, message, channel,
                    delivery_status, status, notification_date, acknowledged_by, acknowledged_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item["notification_id"],
                    item["entity_type"],
                    item["medicine_id"],
                    item["medicine_name"],
                    item["batch_number"],
                    item["notification_type"],
                    item["severity"],
                    item["dedup_key"],
                    item["message"],
                    item["channel"],
                    item["delivery_status"],
                    item["status"],
                    now,
                    "",
                    "",
                ),
            )
        return item

    table = get_table("DYNAMODB_NOTIFICATIONS_TABLE")
    table.put_item(Item=item)
    return deserialize_item(item)


def list_recent_notifications(limit: int = 100) -> list[dict]:
    """Return notification history newest first."""
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM notifications ORDER BY notification_date DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [dict(r) for r in rows]

    table = get_table("DYNAMODB_NOTIFICATIONS_TABLE")
    try:
        resp = table.query(
            IndexName="GSI_RecentNotifications",
            KeyConditionExpression=Key("entity_type").eq("NOTIFICATION"),
            ScanIndexForward=False,
            Limit=limit,
        )
        return [deserialize_item(i) for i in resp.get("Items", [])]
    except ClientError:
        resp = table.scan()
        items = [deserialize_item(i) for i in resp.get("Items", [])]
        items.sort(key=lambda x: x.get("notification_date", ""), reverse=True)
        return items[:limit]


def has_sent_alert_recently(medicine_id: str, notification_type: str, dedup_key: str) -> bool:
    """Return True if an alert with the exact dedup_key was already generated."""
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            row = conn.execute(
                """
                SELECT notification_id FROM notifications
                WHERE medicine_id = ? AND notification_type = ? AND dedup_key = ?
                  AND delivery_status IN ('SENT', 'LOCAL_LOGGED')
                LIMIT 1
                """,
                (medicine_id, notification_type, dedup_key),
            ).fetchone()
            return row is not None

    recent = list_recent_notifications(limit=250)
    for item in recent:
        if (
            item.get("medicine_id") == medicine_id
            and item.get("notification_type") == notification_type
            and item.get("dedup_key") == dedup_key
            and item.get("delivery_status") in ("SENT", "LOCAL_LOGGED")
        ):
            return True
    return False


def update_notification_status(notification_id: str, new_status: str, actor_name: str = "") -> dict | None:
    """Mark a notification as ACKNOWLEDGED or RESOLVED."""
    if new_status not in ("UNREAD", "ACKNOWLEDGED", "RESOLVED"):
        raise ValueError("Invalid notification status.")
    now = utc_now_iso()

    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            cur = conn.execute(
                """
                UPDATE notifications
                SET status = ?, acknowledged_by = ?, acknowledged_at = ?
                WHERE notification_id = ?
                """,
                (new_status, actor_name, now, notification_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM notifications WHERE notification_id = ?", (notification_id,)
            ).fetchone()
            return dict(row) if row else None

    table = get_table("DYNAMODB_NOTIFICATIONS_TABLE")
    try:
        resp = table.update_item(
            Key={"notification_id": notification_id},
            UpdateExpression="SET #st = :st, acknowledged_by = :by, acknowledged_at = :at",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={":st": new_status, ":by": actor_name, ":at": now},
            ConditionExpression="attribute_exists(notification_id)",
            ReturnValues="ALL_NEW",
        )
        return deserialize_item(resp.get("Attributes"))
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return None
        raise


def mark_all_notifications_read(actor_name: str = "") -> int:
    """Mark all UNREAD notifications as ACKNOWLEDGED."""
    now = utc_now_iso()
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            cur = conn.execute(
                """
                UPDATE notifications
                SET status = 'ACKNOWLEDGED', acknowledged_by = ?, acknowledged_at = ?
                WHERE status = 'UNREAD'
                """,
                (actor_name, now),
            )
            return cur.rowcount

    items = list_recent_notifications(limit=250)
    count = 0
    for item in items:
        if item.get("status", "UNREAD") == "UNREAD":
            if update_notification_status(item["notification_id"], "ACKNOWLEDGED", actor_name):
                count += 1
    return count
