"""Amazon DynamoDB table setup script for MediStock.

Creates all 5 required tables with proper primary keys, Global Secondary Indexes,
and On-Demand (PAY_PER_REQUEST) capacity:
- Users (MediStock_Users)
- Medicines (MediStock_Medicines)
- Suppliers (MediStock_Suppliers)
- InventoryTransactions (MediStock_InventoryTransactions)
- Notifications (MediStock_Notifications)

IMPORTANT: Run only after authenticating AWS CLI and approving AWS usage.
"""

import argparse
from botocore.exceptions import ClientError

from aws_config import get_aws_region, get_dynamodb_client, get_table_names


def build_table_definitions() -> list[dict]:
    """Return DynamoDB schema definitions for all 5 MediStock tables."""
    names = get_table_names()
    return [
        {
            "TableName": names["users"],
            "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "user_id", "AttributeType": "S"},
                {"AttributeName": "email", "AttributeType": "S"},
            ],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "GSI_UserEmail",
                    "KeySchema": [{"AttributeName": "email", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        },
        {
            "TableName": names["medicines"],
            "KeySchema": [{"AttributeName": "medicine_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [{"AttributeName": "medicine_id", "AttributeType": "S"}],
        },
        {
            "TableName": names["suppliers"],
            "KeySchema": [{"AttributeName": "supplier_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [{"AttributeName": "supplier_id", "AttributeType": "S"}],
        },
        {
            "TableName": names["transactions"],
            "KeySchema": [{"AttributeName": "movement_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "movement_id", "AttributeType": "S"},
                {"AttributeName": "entity_type", "AttributeType": "S"},
                {"AttributeName": "movement_date", "AttributeType": "S"},
            ],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "GSI_RecentMovements",
                    "KeySchema": [
                        {"AttributeName": "entity_type", "KeyType": "HASH"},
                        {"AttributeName": "movement_date", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        },
        {
            "TableName": names["notifications"],
            "KeySchema": [{"AttributeName": "notification_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "notification_id", "AttributeType": "S"},
                {"AttributeName": "entity_type", "AttributeType": "S"},
                {"AttributeName": "notification_date", "AttributeType": "S"},
            ],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "GSI_RecentNotifications",
                    "KeySchema": [
                        {"AttributeName": "entity_type", "KeyType": "HASH"},
                        {"AttributeName": "notification_date", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        },
    ]


def ensure_all_tables(region: str | None = None, profile: str | None = None, enable_pitr: bool = True) -> list[str]:
    """Create any missing MediStock DynamoDB tables and wait until ACTIVE."""
    ddb = get_dynamodb_client(region=region, profile=profile)
    created_or_active = []

    for spec in build_table_definitions():
        name = spec["TableName"]
        try:
            ddb.describe_table(TableName=name)
            print(f"[DynamoDB] Table exists: {name}")
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
            print(f"[DynamoDB] Creating table {name} (PAY_PER_REQUEST)...")
            ddb.create_table(BillingMode="PAY_PER_REQUEST", **spec)
            ddb.get_waiter("table_exists").wait(TableName=name)
            print(f"[DynamoDB] Created and ACTIVE: {name}")

        if enable_pitr:
            try:
                ddb.update_continuous_backups(
                    TableName=name,
                    PointInTimeRecoverySpecification={"PointInTimeRecoveryEnabled": True},
                )
            except ClientError as exc:
                print(f"[DynamoDB] PITR backup note for {name}: {exc}")

        created_or_active.append(name)

    return created_or_active


def main() -> None:
    parser = argparse.ArgumentParser(description="Create MediStock Amazon DynamoDB tables.")
    parser.add_argument("--region", default=None, help="AWS region (defaults to AWS_REGION or ap-south-1)")
    parser.add_argument("--profile", default=None, help="Optional AWS CLI named profile")
    parser.add_argument("--no-pitr", action="store_true", help="Skip enabling Point-in-Time Recovery backups")
    args = parser.parse_args()

    resolved_region = get_aws_region(args.region)
    print(f"Setting up MediStock DynamoDB tables in region {resolved_region}...")
    ensure_all_tables(region=resolved_region, profile=args.profile, enable_pitr=not args.no_pitr)
    print("DynamoDB setup complete.")


if __name__ == "__main__":
    main()
