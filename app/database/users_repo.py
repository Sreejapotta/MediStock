"""User repository supporting AWS DynamoDB and SQLite local fallback."""

import uuid
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from app.database.dynamodb_service import (
    deserialize_item,
    get_table,
    is_dynamodb_active,
    utc_now_iso,
)
from app.database.sqlite_service import get_sqlite_conn

VALID_ROLES = ("Admin", "Inventory Manager", "Staff")


def _row_to_user(row) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    d["notify_email"] = bool(d.get("notify_email", 1))
    d["notify_low_stock"] = bool(d.get("notify_low_stock", 1))
    d["notify_expiry"] = bool(d.get("notify_expiry", 1))
    return d


def get_user_by_id(user_id: str) -> dict | None:
    """Fetch a user by user_id."""
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            return _row_to_user(row)

    table = get_table("DYNAMODB_USERS_TABLE")
    resp = table.get_item(Key={"user_id": user_id})
    return deserialize_item(resp.get("Item"))


def get_user_by_email(email: str) -> dict | None:
    """Fetch a user by lowercase email (uses GSI_UserEmail with paginated scan fallback)."""
    clean_email = email.strip().lower()
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE lower(email) = ?", (clean_email,)).fetchone()
            return _row_to_user(row)

    table = get_table("DYNAMODB_USERS_TABLE")
    try:
        resp = table.query(
            IndexName="GSI_UserEmail",
            KeyConditionExpression=Key("email").eq(clean_email),
            Limit=1,
        )
        items = resp.get("Items", [])
        if items:
            return deserialize_item(items[0])
    except ClientError:
        pass

    resp = table.scan(FilterExpression=Attr("email").eq(clean_email))
    items = resp.get("Items", [])
    while not items and "LastEvaluatedKey" in resp:
        resp = table.scan(
            FilterExpression=Attr("email").eq(clean_email),
            ExclusiveStartKey=resp["LastEvaluatedKey"],
        )
        items = resp.get("Items", [])
    return deserialize_item(items[0]) if items else None


def create_user(
    name: str,
    email: str,
    password_hash: str,
    role: str = "Staff",
    phone: str = "",
    department: str = "Central Pharmacy",
    status: str = "ACTIVE",
) -> dict:
    """Create a new user with hashed password (never stores plaintext passwords)."""
    if role not in VALID_ROLES:
        raise ValueError(f"Role must be one of {VALID_ROLES}.")
    clean_email = email.strip().lower()
    if get_user_by_email(clean_email):
        raise ValueError("An account with this email already exists.")

    now = utc_now_iso()
    user_id = str(uuid.uuid4())
    item = {
        "user_id": user_id,
        "name": name.strip(),
        "email": clean_email,
        "password_hash": password_hash,
        "role": role,
        "phone": phone.strip(),
        "department": (department or "Central Pharmacy").strip(),
        "status": status,
        "notify_email": True,
        "notify_low_stock": True,
        "notify_expiry": True,
        "registration_date": now,
        "updated_date": now,
    }

    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            conn.execute(
                """
                INSERT INTO users (
                    user_id, name, email, password_hash, role, phone, department,
                    status, notify_email, notify_low_stock, notify_expiry,
                    registration_date, updated_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 1, ?, ?)
                """,
                (
                    item["user_id"],
                    item["name"],
                    item["email"],
                    item["password_hash"],
                    item["role"],
                    item["phone"],
                    item["department"],
                    item["status"],
                    now,
                    now,
                ),
            )
        return item

    table = get_table("DYNAMODB_USERS_TABLE")
    table.put_item(Item=item)
    return deserialize_item(item)


def upsert_cognito_user(
    user_id: str,
    name: str,
    email: str,
    role: str = "Staff",
    phone: str = "",
    department: str = "Central Pharmacy",
    status: str = "ACTIVE",
) -> dict:
    """Create or sync a Cognito-authenticated user profile without storing any password."""
    resolved_role = role if role in VALID_ROLES else "Staff"
    clean_email = email.strip().lower()
    existing = get_user_by_id(user_id)
    now = utc_now_iso()

    item = {
        "user_id": user_id,
        "name": name.strip() or clean_email.split("@")[0],
        "email": clean_email,
        "role": existing.get("role", resolved_role) if existing else resolved_role,
        "phone": existing.get("phone", phone.strip()) if existing else phone.strip(),
        "department": existing.get("department", (department or "Central Pharmacy").strip())
        if existing
        else (department or "Central Pharmacy").strip(),
        "status": existing.get("status", status) if existing else status,
        "notify_email": existing.get("notify_email", True) if existing else True,
        "notify_low_stock": existing.get("notify_low_stock", True) if existing else True,
        "notify_expiry": existing.get("notify_expiry", True) if existing else True,
        "registration_date": existing.get("registration_date", now) if existing else now,
        "updated_date": now,
    }

    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            if existing:
                conn.execute(
                    "UPDATE users SET name = ?, email = ?, role = ?, status = ?, updated_date = ? WHERE user_id = ?",
                    (item["name"], item["email"], item["role"], item["status"], now, user_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO users (
                        user_id, name, email, password_hash, role, phone, department,
                        status, notify_email, notify_low_stock, notify_expiry,
                        registration_date, updated_date
                    ) VALUES (?, ?, ?, '', ?, ?, ?, ?, 1, 1, 1, ?, ?)
                    """,
                    (
                        item["user_id"],
                        item["name"],
                        item["email"],
                        item["role"],
                        item["phone"],
                        item["department"],
                        item["status"],
                        now,
                        now,
                    ),
                )
        return item

    table = get_table("DYNAMODB_USERS_TABLE")
    table.put_item(Item=item)
    return deserialize_item(item)


def list_all_users() -> list[dict]:
    """Return all user profiles sorted by newest registration first."""
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY registration_date DESC").fetchall()
            return [_row_to_user(r) for r in rows]

    table = get_table("DYNAMODB_USERS_TABLE")
    items = []
    response = table.scan()
    items.extend(response.get("Items", []))
    while "LastEvaluatedKey" in response:
        response = table.scan(ExclusiveStartKey=response["LastEvaluatedKey"])
        items.extend(response.get("Items", []))
    users = [deserialize_item(u) for u in items]
    users.sort(key=lambda u: u.get("registration_date", ""), reverse=True)
    return users


def update_user_role(user_id: str, new_role: str) -> dict | None:
    """Update a user's role."""
    if new_role not in VALID_ROLES:
        raise ValueError(f"Role must be one of {VALID_ROLES}.")
    now = utc_now_iso()

    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            cur = conn.execute(
                "UPDATE users SET role = ?, updated_date = ? WHERE user_id = ?",
                (new_role, now, user_id),
            )
            if cur.rowcount == 0:
                return None
        return get_user_by_id(user_id)

    table = get_table("DYNAMODB_USERS_TABLE")
    try:
        resp = table.update_item(
            Key={"user_id": user_id},
            UpdateExpression="SET #r = :role, updated_date = :updated",
            ExpressionAttributeNames={"#r": "role"},
            ExpressionAttributeValues={":role": new_role, ":updated": now},
            ConditionExpression="attribute_exists(user_id)",
            ReturnValues="ALL_NEW",
        )
        return deserialize_item(resp.get("Attributes"))
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return None
        raise


def update_user_status(user_id: str, status: str) -> dict | None:
    """Activate or deactivate a user account."""
    if status not in ("ACTIVE", "INACTIVE"):
        raise ValueError("Status must be 'ACTIVE' or 'INACTIVE'.")
    now = utc_now_iso()

    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            cur = conn.execute(
                "UPDATE users SET status = ?, updated_date = ? WHERE user_id = ?",
                (status, now, user_id),
            )
            if cur.rowcount == 0:
                return None
        return get_user_by_id(user_id)

    table = get_table("DYNAMODB_USERS_TABLE")
    try:
        resp = table.update_item(
            Key={"user_id": user_id},
            UpdateExpression="SET #s = :st, updated_date = :updated",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":st": status, ":updated": now},
            ConditionExpression="attribute_exists(user_id)",
            ReturnValues="ALL_NEW",
        )
        return deserialize_item(resp.get("Attributes"))
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return None
        raise


def update_user_profile(
    user_id: str,
    name: str,
    phone: str = "",
    department: str = "",
    notify_email: bool = True,
    notify_low_stock: bool = True,
    notify_expiry: bool = True,
) -> dict | None:
    """Update profile information and alert preferences."""
    now = utc_now_iso()
    clean_name = name.strip()
    clean_phone = phone.strip()
    clean_dept = (department or "Central Pharmacy").strip()

    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            cur = conn.execute(
                """
                UPDATE users
                SET name = ?, phone = ?, department = ?,
                    notify_email = ?, notify_low_stock = ?, notify_expiry = ?,
                    updated_date = ?
                WHERE user_id = ?
                """,
                (
                    clean_name,
                    clean_phone,
                    clean_dept,
                    int(bool(notify_email)),
                    int(bool(notify_low_stock)),
                    int(bool(notify_expiry)),
                    now,
                    user_id,
                ),
            )
            if cur.rowcount == 0:
                return None
        return get_user_by_id(user_id)

    table = get_table("DYNAMODB_USERS_TABLE")
    try:
        resp = table.update_item(
            Key={"user_id": user_id},
            UpdateExpression=(
                "SET #n = :name, phone = :phone, department = :dept, "
                "notify_email = :ne, notify_low_stock = :nls, notify_expiry = :nx, "
                "updated_date = :updated"
            ),
            ExpressionAttributeNames={"#n": "name"},
            ExpressionAttributeValues={
                ":name": clean_name,
                ":phone": clean_phone,
                ":dept": clean_dept,
                ":ne": bool(notify_email),
                ":nls": bool(notify_low_stock),
                ":nx": bool(notify_expiry),
                ":updated": now,
            },
            ConditionExpression="attribute_exists(user_id)",
            ReturnValues="ALL_NEW",
        )
        return deserialize_item(resp.get("Attributes"))
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return None
        raise


def update_user_password(user_id: str, new_password_hash: str) -> bool:
    """Update a user's hashed password."""
    now = utc_now_iso()
    if not is_dynamodb_active():
        with get_sqlite_conn() as conn:
            cur = conn.execute(
                "UPDATE users SET password_hash = ?, updated_date = ? WHERE user_id = ?",
                (new_password_hash, now, user_id),
            )
            return cur.rowcount > 0

    table = get_table("DYNAMODB_USERS_TABLE")
    try:
        table.update_item(
            Key={"user_id": user_id},
            UpdateExpression="SET password_hash = :ph, updated_date = :updated",
            ExpressionAttributeValues={":ph": new_password_hash, ":updated": now},
            ConditionExpression="attribute_exists(user_id)",
        )
        return True
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
