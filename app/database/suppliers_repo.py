"""Supplier repository supporting AWS DynamoDB and SQLite local fallback."""

import uuid
from botocore.exceptions import ClientError

from app.database.dynamodb_service import (
    deserialize_item,
    get_table,
    is_dynamodb_active,
    utc_now_iso,
)
from app.database.sqlite_service import get_sqlite_conn


def create_supplier(data: dict) -> dict:
    """Create a new supplier record."""
    now = utc_now_iso()
    supplier_id = str(uuid.uuid4())
    item = {
        "supplier_id": supplier_id,
        "supplier_name": data["supplier_name"].strip(),
        "contact_person": data["contact_person"].strip(),
        "phone": data["phone"].strip(),
        "email": data["email"].strip().lower(),
        "address": data["address"].strip(),
        "supplied_medicines": data.get("supplied_medicines", "").strip(),
        "notes": data.get("notes", "").strip(),
        "status": data.get("status", "ACTIVE").strip() or "ACTIVE",
        "created_date": now,
        "updated_date": now,
    }

    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            conn.execute(
                """
                INSERT INTO suppliers (
                    supplier_id, supplier_name, contact_person, phone, email, address,
                    supplied_medicines, notes, status, created_date, updated_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item["supplier_id"],
                    item["supplier_name"],
                    item["contact_person"],
                    item["phone"],
                    item["email"],
                    item["address"],
                    item["supplied_medicines"],
                    item["notes"],
                    item["status"],
                    now,
                    now,
                ),
            )
        return item

    table = get_table("DYNAMODB_SUPPLIERS_TABLE")
    table.put_item(Item=item)
    return deserialize_item(item)


def get_supplier_by_id(supplier_id: str) -> dict | None:
    """Fetch a single supplier by supplier_id."""
    if not supplier_id:
        return None
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            row = conn.execute(
                "SELECT * FROM suppliers WHERE supplier_id = ?", (supplier_id,)
            ).fetchone()
            return dict(row) if row else None

    table = get_table("DYNAMODB_SUPPLIERS_TABLE")
    resp = table.get_item(Key={"supplier_id": supplier_id})
    return deserialize_item(resp.get("Item"))


def list_all_suppliers() -> list[dict]:
    """Return all suppliers sorted alphabetically."""
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM suppliers ORDER BY lower(supplier_name) ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    table = get_table("DYNAMODB_SUPPLIERS_TABLE")
    items = []
    response = table.scan()
    items.extend(response.get("Items", []))
    while "LastEvaluatedKey" in response:
        response = table.scan(ExclusiveStartKey=response["LastEvaluatedKey"])
        items.extend(response.get("Items", []))
    suppliers = [deserialize_item(s) for s in items]
    suppliers.sort(key=lambda s: s.get("supplier_name", "").lower())
    return suppliers


def search_suppliers(query: str = "") -> list[dict]:
    """Filter suppliers by name, contact person, email, phone, or supplied medicines."""
    suppliers = list_all_suppliers()
    q = query.strip().lower()
    if not q:
        return suppliers
    return [
        s
        for s in suppliers
        if q
        in " ".join(
            [
                s.get("supplier_name", ""),
                s.get("contact_person", ""),
                s.get("email", ""),
                s.get("phone", ""),
                s.get("supplied_medicines", ""),
                s.get("address", ""),
            ]
        ).lower()
    ]


def update_supplier(supplier_id: str, data: dict) -> dict | None:
    """Update supplier details."""
    now = utc_now_iso()
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            cur = conn.execute(
                """
                UPDATE suppliers
                SET supplier_name = ?, contact_person = ?, phone = ?, email = ?,
                    address = ?, supplied_medicines = ?, notes = ?, status = ?,
                    updated_date = ?
                WHERE supplier_id = ?
                """,
                (
                    data["supplier_name"].strip(),
                    data["contact_person"].strip(),
                    data["phone"].strip(),
                    data["email"].strip().lower(),
                    data["address"].strip(),
                    data.get("supplied_medicines", "").strip(),
                    data.get("notes", "").strip(),
                    data.get("status", "ACTIVE").strip() or "ACTIVE",
                    now,
                    supplier_id,
                ),
            )
            if cur.rowcount == 0:
                return None
        return get_supplier_by_id(supplier_id)

    table = get_table("DYNAMODB_SUPPLIERS_TABLE")
    try:
        resp = table.update_item(
            Key={"supplier_id": supplier_id},
            UpdateExpression=(
                "SET supplier_name = :sname, contact_person = :cp, phone = :ph, "
                "email = :em, address = :addr, supplied_medicines = :sm, "
                "notes = :notes, #st = :st, updated_date = :updated"
            ),
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={
                ":sname": data["supplier_name"].strip(),
                ":cp": data["contact_person"].strip(),
                ":ph": data["phone"].strip(),
                ":em": data["email"].strip().lower(),
                ":addr": data["address"].strip(),
                ":sm": data.get("supplied_medicines", "").strip(),
                ":notes": data.get("notes", "").strip(),
                ":st": data.get("status", "ACTIVE").strip() or "ACTIVE",
                ":updated": now,
            },
            ConditionExpression="attribute_exists(supplier_id)",
            ReturnValues="ALL_NEW",
        )
        return deserialize_item(resp.get("Attributes"))
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return None
        raise


def delete_supplier(supplier_id: str) -> dict | None:
    """Delete a supplier record."""
    if not is_dynamodb_active():
        existing = get_supplier_by_id(supplier_id)
        if not existing:
            return None
        with get_sqlite_conn() as conn:
            conn.execute("DELETE FROM suppliers WHERE supplier_id = ?", (supplier_id,))
        return existing

    table = get_table("DYNAMODB_SUPPLIERS_TABLE")
    resp = table.delete_item(
        Key={"supplier_id": supplier_id},
        ReturnValues="ALL_OLD",
    )
    return deserialize_item(resp.get("Attributes"))
