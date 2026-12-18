"""Medicine and batch repository supporting AWS DynamoDB and SQLite local fallback."""

import uuid
from decimal import Decimal
from botocore.exceptions import ClientError

from app.database.dynamodb_service import (
    deserialize_item,
    get_table,
    is_dynamodb_active,
    utc_now_iso,
)
from app.database.sqlite_service import get_sqlite_conn


def _normalize_medicine(item: dict | None) -> dict | None:
    if item is None:
        return None
    d = dict(item)
    price = float(d.get("purchase_price", d.get("unit_price", 0.0)) or 0.0)
    d["purchase_price"] = round(price, 2)
    d["unit_price"] = d["purchase_price"]
    d["quantity"] = int(d.get("quantity", 0))
    d["min_stock_threshold"] = int(d.get("min_stock_threshold", 0))
    d["generic_name"] = d.get("generic_name", "")
    d["unit"] = d.get("unit", "Tablets") or "Tablets"
    d["storage_location"] = d.get("storage_location", "Main Store") or "Main Store"
    d["facility"] = d.get("facility", "Central Pharmacy") or "Central Pharmacy"
    d["supplier_id"] = d.get("supplier_id", "")
    return d


def batch_exists(batch_number: str, exclude_medicine_id: str | None = None) -> bool:
    """Return True if a batch_number already exists (case-insensitive)."""
    target = batch_number.strip().lower()
    if not target:
        return False
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            if exclude_medicine_id:
                row = conn.execute(
                    "SELECT medicine_id FROM medicines WHERE lower(batch_number) = ? AND medicine_id != ?",
                    (target, exclude_medicine_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT medicine_id FROM medicines WHERE lower(batch_number) = ?",
                    (target,),
                ).fetchone()
            return row is not None

    for med in list_all_medicines():
        if med.get("batch_number", "").strip().lower() == target:
            if exclude_medicine_id and med.get("medicine_id") == exclude_medicine_id:
                continue
            return True
    return False


def create_medicine(data: dict) -> dict:
    """Insert a new medicine batch record, rejecting invalid quantities or duplicate batches."""
    qty = int(data["quantity"])
    min_stock = int(data["min_stock_threshold"])
    price = float(data.get("purchase_price", data.get("unit_price", 0.0)))
    if qty < 0 or min_stock < 0 or price < 0:
        raise ValueError("Quantity, minimum stock threshold, and purchase price cannot be negative.")

    batch_num = data["batch_number"].strip()
    if batch_exists(batch_num):
        raise ValueError(f"Duplicate batch record: Batch '{batch_num}' already exists.")

    now = utc_now_iso()
    medicine_id = str(uuid.uuid4())
    item = {
        "medicine_id": medicine_id,
        "medicine_name": data["medicine_name"].strip(),
        "generic_name": data.get("generic_name", "").strip(),
        "category": data["category"].strip(),
        "manufacturer": data["manufacturer"].strip(),
        "batch_number": batch_num,
        "quantity": qty,
        "unit": data.get("unit", "Tablets").strip() or "Tablets",
        "purchase_price": Decimal(str(round(price, 2))),
        "supplier_id": data.get("supplier_id", "").strip(),
        "supplier": data["supplier"].strip(),
        "supplier_contact": data.get("supplier_contact", "").strip(),
        "manufacturing_date": data["manufacturing_date"].strip(),
        "expiry_date": data["expiry_date"].strip(),
        "min_stock_threshold": min_stock,
        "storage_location": data.get("storage_location", "Main Store").strip() or "Main Store",
        "facility": data.get("facility", "Central Pharmacy").strip() or "Central Pharmacy",
        "document_s3_key": data.get("document_s3_key", ""),
        "document_filename": data.get("document_filename", ""),
        "image_s3_key": data.get("image_s3_key", ""),
        "image_filename": data.get("image_filename", ""),
        "created_by": data.get("created_by", ""),
        "created_date": now,
        "updated_date": now,
    }

    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            conn.execute(
                """
                INSERT INTO medicines (
                    medicine_id, medicine_name, generic_name, category, manufacturer,
                    batch_number, quantity, unit, purchase_price, supplier_id, supplier,
                    supplier_contact, manufacturing_date, expiry_date, min_stock_threshold,
                    storage_location, facility, document_s3_key, document_filename,
                    image_s3_key, image_filename, created_by, created_date, updated_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item["medicine_id"],
                    item["medicine_name"],
                    item["generic_name"],
                    item["category"],
                    item["manufacturer"],
                    item["batch_number"],
                    item["quantity"],
                    item["unit"],
                    float(item["purchase_price"]),
                    item["supplier_id"],
                    item["supplier"],
                    item["supplier_contact"],
                    item["manufacturing_date"],
                    item["expiry_date"],
                    item["min_stock_threshold"],
                    item["storage_location"],
                    item["facility"],
                    item["document_s3_key"],
                    item["document_filename"],
                    item["image_s3_key"],
                    item["image_filename"],
                    item["created_by"],
                    now,
                    now,
                ),
            )
        return _normalize_medicine(item)

    table = get_table("DYNAMODB_MEDICINES_TABLE")
    table.put_item(Item=item)
    return _normalize_medicine(deserialize_item(item))


def get_medicine_by_id(medicine_id: str) -> dict | None:
    """Fetch a single medicine batch by medicine_id."""
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            row = conn.execute(
                "SELECT * FROM medicines WHERE medicine_id = ?", (medicine_id,)
            ).fetchone()
            return _normalize_medicine(dict(row)) if row else None

    table = get_table("DYNAMODB_MEDICINES_TABLE")
    resp = table.get_item(Key={"medicine_id": medicine_id})
    return _normalize_medicine(deserialize_item(resp.get("Item")))


def list_all_medicines() -> list[dict]:
    """Return all medicine batches sorted by medicine_name then expiry_date."""
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM medicines ORDER BY lower(medicine_name) ASC, expiry_date ASC"
            ).fetchall()
            return [_normalize_medicine(dict(r)) for r in rows]

    table = get_table("DYNAMODB_MEDICINES_TABLE")
    items = []
    response = table.scan()
    items.extend(response.get("Items", []))
    while "LastEvaluatedKey" in response:
        response = table.scan(ExclusiveStartKey=response["LastEvaluatedKey"])
        items.extend(response.get("Items", []))
    medicines = [_normalize_medicine(deserialize_item(m)) for m in items]
    medicines.sort(key=lambda m: (m.get("medicine_name", "").lower(), m.get("expiry_date", "")))
    return medicines


def search_medicines(
    query: str = "",
    category: str = "",
    batch_number: str = "",
    supplier: str = "",
    supplier_id: str = "",
    facility: str = "",
) -> list[dict]:
    """Filter medicines by name, generic name, category, batch, supplier, or facility."""
    medicines = list_all_medicines()
    q = query.strip().lower()
    cat = category.strip().lower()
    batch = batch_number.strip().lower()
    sup = supplier.strip().lower()
    sup_id = supplier_id.strip()
    fac = facility.strip().lower()

    results = []
    for med in medicines:
        if q:
            haystack = " ".join(
                [
                    med.get("medicine_id", ""),
                    med.get("medicine_name", ""),
                    med.get("generic_name", ""),
                    med.get("manufacturer", ""),
                    med.get("supplier", ""),
                    med.get("batch_number", ""),
                    med.get("storage_location", ""),
                    med.get("facility", ""),
                ]
            ).lower()
            if q not in haystack:
                continue
        if cat and med.get("category", "").lower() != cat:
            continue
        if batch and batch not in med.get("batch_number", "").lower():
            continue
        if sup and sup not in med.get("supplier", "").lower():
            continue
        if sup_id and med.get("supplier_id", "") != sup_id:
            continue
        if fac and (med.get("facility") or "Central Pharmacy").lower() != fac:
            continue
        results.append(med)
    return results


def update_medicine(medicine_id: str, data: dict) -> dict | None:
    """Update medicine batch attributes."""
    qty = int(data["quantity"])
    min_stock = int(data["min_stock_threshold"])
    price = float(data.get("purchase_price", data.get("unit_price", 0.0)))
    if qty < 0 or min_stock < 0 or price < 0:
        raise ValueError("Quantity, minimum stock threshold, and purchase price cannot be negative.")

    batch_num = data["batch_number"].strip()
    if batch_exists(batch_num, exclude_medicine_id=medicine_id):
        raise ValueError(f"Duplicate batch record: Batch '{batch_num}' already exists.")

    now = utc_now_iso()
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            cur = conn.execute(
                """
                UPDATE medicines
                SET medicine_name = ?, generic_name = ?, category = ?, manufacturer = ?,
                    batch_number = ?, quantity = ?, unit = ?, purchase_price = ?,
                    supplier_id = ?, supplier = ?, supplier_contact = ?,
                    manufacturing_date = ?, expiry_date = ?, min_stock_threshold = ?,
                    storage_location = ?, facility = ?, updated_date = ?
                WHERE medicine_id = ?
                """,
                (
                    data["medicine_name"].strip(),
                    data.get("generic_name", "").strip(),
                    data["category"].strip(),
                    data["manufacturer"].strip(),
                    batch_num,
                    qty,
                    data.get("unit", "Tablets").strip() or "Tablets",
                    round(price, 2),
                    data.get("supplier_id", "").strip(),
                    data["supplier"].strip(),
                    data.get("supplier_contact", "").strip(),
                    data["manufacturing_date"].strip(),
                    data["expiry_date"].strip(),
                    min_stock,
                    data.get("storage_location", "Main Store").strip() or "Main Store",
                    data.get("facility", "Central Pharmacy").strip() or "Central Pharmacy",
                    now,
                    medicine_id,
                ),
            )
            if cur.rowcount == 0:
                return None
            if data.get("document_s3_key"):
                conn.execute(
                    "UPDATE medicines SET document_s3_key = ?, document_filename = ? WHERE medicine_id = ?",
                    (data["document_s3_key"], data.get("document_filename", ""), medicine_id),
                )
            if data.get("image_s3_key"):
                conn.execute(
                    "UPDATE medicines SET image_s3_key = ?, image_filename = ? WHERE medicine_id = ?",
                    (data["image_s3_key"], data.get("image_filename", ""), medicine_id),
                )
        return get_medicine_by_id(medicine_id)

    table = get_table("DYNAMODB_MEDICINES_TABLE")
    update_parts = [
        "medicine_name = :name",
        "generic_name = :gname",
        "category = :cat",
        "facility = :fac",
        "manufacturer = :mfg",
        "supplier_id = :sup_id",
        "supplier = :sup",
        "supplier_contact = :sup_contact",
        "batch_number = :batch",
        "quantity = :qty",
        "#u = :unit",
        "purchase_price = :price",
        "manufacturing_date = :mfg_date",
        "expiry_date = :exp_date",
        "min_stock_threshold = :min_stock",
        "storage_location = :loc",
        "updated_date = :updated",
    ]
    expr_values = {
        ":name": data["medicine_name"].strip(),
        ":gname": data.get("generic_name", "").strip(),
        ":cat": data["category"].strip(),
        ":fac": data.get("facility", "Central Pharmacy").strip() or "Central Pharmacy",
        ":mfg": data["manufacturer"].strip(),
        ":sup_id": data.get("supplier_id", "").strip(),
        ":sup": data["supplier"].strip(),
        ":sup_contact": data.get("supplier_contact", "").strip(),
        ":batch": batch_num,
        ":qty": qty,
        ":unit": data.get("unit", "Tablets").strip() or "Tablets",
        ":price": Decimal(str(round(price, 2))),
        ":mfg_date": data["manufacturing_date"].strip(),
        ":exp_date": data["expiry_date"].strip(),
        ":min_stock": min_stock,
        ":loc": data.get("storage_location", "Main Store").strip() or "Main Store",
        ":updated": now,
    }
    if data.get("document_s3_key"):
        update_parts.append("document_s3_key = :doc_key")
        update_parts.append("document_filename = :doc_name")
        expr_values[":doc_key"] = data["document_s3_key"]
        expr_values[":doc_name"] = data.get("document_filename", "")

    if data.get("image_s3_key"):
        update_parts.append("image_s3_key = :img_key")
        update_parts.append("image_filename = :img_name")
        expr_values[":img_key"] = data["image_s3_key"]
        expr_values[":img_name"] = data.get("image_filename", "")

    try:
        resp = table.update_item(
            Key={"medicine_id": medicine_id},
            UpdateExpression="SET " + ", ".join(update_parts),
            ExpressionAttributeNames={"#u": "unit"},
            ExpressionAttributeValues=expr_values,
            ConditionExpression="attribute_exists(medicine_id)",
            ReturnValues="ALL_NEW",
        )
        return _normalize_medicine(deserialize_item(resp.get("Attributes")))
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return None
        raise


def update_medicine_quantity(medicine_id: str, new_quantity: int) -> dict | None:
    """Update only the quantity and updated_date of a medicine batch."""
    if new_quantity < 0:
        raise ValueError("Quantity cannot be negative.")
    now = utc_now_iso()

    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            cur = conn.execute(
                "UPDATE medicines SET quantity = ?, updated_date = ? WHERE medicine_id = ?",
                (int(new_quantity), now, medicine_id),
            )
            if cur.rowcount == 0:
                return None
        return get_medicine_by_id(medicine_id)

    table = get_table("DYNAMODB_MEDICINES_TABLE")
    try:
        resp = table.update_item(
            Key={"medicine_id": medicine_id},
            UpdateExpression="SET quantity = :qty, updated_date = :updated",
            ExpressionAttributeValues={":qty": int(new_quantity), ":updated": now},
            ConditionExpression="attribute_exists(medicine_id)",
            ReturnValues="ALL_NEW",
        )
        return _normalize_medicine(deserialize_item(resp.get("Attributes")))
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return None
        raise


def delete_medicine(medicine_id: str) -> dict | None:
    """Delete a medicine batch and return its attributes."""
    if not is_dynamodb_active():
        existing = get_medicine_by_id(medicine_id)
        if not existing:
            return None
        with get_sqlite_conn() as conn:
            conn.execute("DELETE FROM medicines WHERE medicine_id = ?", (medicine_id,))
        return existing

    table = get_table("DYNAMODB_MEDICINES_TABLE")
    resp = table.delete_item(
        Key={"medicine_id": medicine_id},
        ReturnValues="ALL_OLD",
    )
    return _normalize_medicine(deserialize_item(resp.get("Attributes")))
