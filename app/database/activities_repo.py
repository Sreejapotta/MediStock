"""Stock movements & audit trail repository supporting DynamoDB and SQLite fallback."""

import uuid
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from app.database.dynamodb_service import (
    deserialize_item,
    get_table,
    is_dynamodb_active,
    utc_now_iso,
)
from app.database.sqlite_service import get_sqlite_conn


def log_movement(
    medicine_id: str,
    medicine_name: str,
    movement_type: str,
    previous_quantity: int,
    updated_quantity: int,
    user_id: str,
    user_name: str = "",
    batch_number: str = "",
    reference_no: str = "",
    notes: str = "",
) -> dict:
    """Record a stock movement (IN, OUT, ADJUST, ADD, UPDATE, DELETE)."""
    now = utc_now_iso()
    qty_change = int(updated_quantity) - int(previous_quantity)
    item = {
        "movement_id": str(uuid.uuid4()),
        "entity_type": "MOVEMENT",
        "medicine_id": medicine_id,
        "medicine_name": medicine_name,
        "batch_number": batch_number,
        "movement_type": movement_type,
        "quantity_change": qty_change,
        "previous_quantity": int(previous_quantity),
        "updated_quantity": int(updated_quantity),
        "user_id": user_id,
        "user_name": user_name,
        "reference_no": reference_no.strip(),
        "notes": notes.strip(),
        "movement_date": now,
    }

    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            conn.execute(
                """
                INSERT INTO stock_movements (
                    movement_id, entity_type, medicine_id, medicine_name, batch_number,
                    movement_type, quantity_change, previous_quantity, updated_quantity,
                    user_id, user_name, reference_no, notes, movement_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item["movement_id"],
                    item["entity_type"],
                    item["medicine_id"],
                    item["medicine_name"],
                    item["batch_number"],
                    item["movement_type"],
                    item["quantity_change"],
                    item["previous_quantity"],
                    item["updated_quantity"],
                    item["user_id"],
                    item["user_name"],
                    item["reference_no"],
                    item["notes"],
                    now,
                ),
            )
        return item

    table = get_table("DYNAMODB_MOVEMENTS_TABLE")
    table.put_item(Item=item)
    return deserialize_item(item)


def get_recent_movements(limit: int = 50) -> list[dict]:
    """Fetch most recent stock movements."""
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM stock_movements ORDER BY movement_date DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [dict(r) for r in rows]

    table = get_table("DYNAMODB_MOVEMENTS_TABLE")
    try:
        resp = table.query(
            IndexName="GSI_RecentMovements",
            KeyConditionExpression=Key("entity_type").eq("MOVEMENT"),
            ScanIndexForward=False,
            Limit=limit,
        )
        return [deserialize_item(i) for i in resp.get("Items", [])]
    except ClientError:
        resp = table.scan()
        items = [deserialize_item(i) for i in resp.get("Items", [])]
        items.sort(key=lambda x: x.get("movement_date", ""), reverse=True)
        return items[:limit]


def get_movements_by_medicine(medicine_id: str, limit: int = 100) -> list[dict]:
    """Return stock movement history for a specific medicine batch."""
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM stock_movements WHERE medicine_id = ? ORDER BY movement_date DESC LIMIT ?",
                (medicine_id, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]

    all_items = get_recent_movements(limit=500)
    return [m for m in all_items if m.get("medicine_id") == medicine_id][:limit]


def filter_movements(
    query: str = "",
    movement_type: str = "",
    start_date: str = "",
    end_date: str = "",
    limit: int = 500,
) -> list[dict]:
    """Filter stock movements by keyword, type, and ISO date range."""
    items = get_recent_movements(limit=limit)
    q = query.strip().lower()
    mtype = movement_type.strip().upper()
    results = []
    for m in items:
        if mtype and m.get("movement_type", "").upper() != mtype:
            continue
        m_date = (m.get("movement_date") or "")[:10]
        if start_date and m_date < start_date:
            continue
        if end_date and m_date > end_date:
            continue
        if q:
            haystack = " ".join(
                [
                    m.get("medicine_name", ""),
                    m.get("batch_number", ""),
                    m.get("user_name", ""),
                    m.get("reference_no", ""),
                    m.get("notes", ""),
                ]
            ).lower()
            if q not in haystack:
                continue
        results.append(m)
    return results


# Compatibility aliases
def log_activity(
    medicine_id: str,
    medicine_name: str,
    activity_type: str,
    previous_quantity: int,
    updated_quantity: int,
    user_id: str,
    user_name: str = "",
    notes: str = "",
    batch_number: str = "",
    reference_no: str = "",
) -> dict:
    return log_movement(
        medicine_id=medicine_id,
        medicine_name=medicine_name,
        movement_type=activity_type,
        previous_quantity=previous_quantity,
        updated_quantity=updated_quantity,
        user_id=user_id,
        user_name=user_name,
        batch_number=batch_number,
        reference_no=reference_no,
        notes=notes,
    )


def get_recent_activities(limit: int = 15) -> list[dict]:
    return get_recent_movements(limit=limit)
