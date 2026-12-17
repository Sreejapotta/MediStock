"""Shared database helpers, backend detection, and DynamoDB type utilities."""

from datetime import datetime, timezone
from decimal import Decimal
from flask import current_app

from app.aws_services.clients import get_dynamodb_resource


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today_iso() -> str:
    """Return current UTC date in YYYY-MM-DD format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def is_dynamodb_active() -> bool:
    """Return True when DynamoDB backend is selected; False when SQLite local fallback is active."""
    backend = current_app.config.get("DB_BACKEND", "auto").lower()
    if backend == "dynamodb":
        return True
    if backend == "sqlite":
        return False
    return bool(
        current_app.config.get("USE_AWS_DYNAMODB")
        or current_app.config.get("DYNAMODB_ENDPOINT_URL")
    )


def get_table(config_key: str):
    """Return a Boto3 DynamoDB Table object for the configured table name."""
    table_name = current_app.config[config_key]
    return get_dynamodb_resource().Table(table_name)


def deserialize_item(item: dict | None) -> dict | None:
    """Recursively convert DynamoDB Decimal values to Python int or float."""
    if item is None:
        return None
    if isinstance(item, list):
        return [deserialize_item(v) for v in item]
    if isinstance(item, dict):
        return {k: deserialize_item(v) for k, v in item.items()}
    if isinstance(item, Decimal):
        return int(item) if item % 1 == 0 else float(item)
    return item
