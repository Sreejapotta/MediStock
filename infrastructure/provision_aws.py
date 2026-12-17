"""Idempotent AWS provisioning script for MediStock DynamoDB, SNS, and EC2 IAM Role.

IMPORTANT: Run ONLY after configuring AWS CLI credentials and reviewing expected AWS usage.
Never run automatically without explicit operator confirmation.
"""

import argparse
import json
import os
import time
import boto3
from botocore.exceptions import ClientError


def ensure_dynamodb_tables(ddb_client) -> None:
    """Create the 5 MediStock DynamoDB tables with PAY_PER_REQUEST billing."""
    tables = [
        {
            "TableName": "MediStock_Users",
            "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [{"AttributeName": "user_id", "AttributeType": "S"}],
        },
        {
            "TableName": "MediStock_Medicines",
            "KeySchema": [{"AttributeName": "medicine_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [{"AttributeName": "medicine_id", "AttributeType": "S"}],
        },
        {
            "TableName": "MediStock_Suppliers",
            "KeySchema": [{"AttributeName": "supplier_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [{"AttributeName": "supplier_id", "AttributeType": "S"}],
        },
        {
            "TableName": "MediStock_StockMovements",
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
            "TableName": "MediStock_Notifications",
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

    for spec in tables:
        name = spec["TableName"]
        try:
            ddb_client.describe_table(TableName=name)
            print(f"[DynamoDB] Exists: {name}")
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
            print(f"[DynamoDB] Creating {name} (PAY_PER_REQUEST)...")
            ddb_client.create_table(BillingMode="PAY_PER_REQUEST", **spec)
            ddb_client.get_waiter("table_exists").wait(TableName=name)


def ensure_sns_topic(sns_client, alert_email: str | None) -> str:
    """Create the MediStock-Alerts SNS topic and optionally subscribe an email."""
    resp = sns_client.create_topic(Name="MediStock-Alerts")
    topic_arn = resp["TopicArn"]
    print(f"[SNS] Topic ARN: {topic_arn}")
    if alert_email:
        sns_client.subscribe(TopicArn=topic_arn, Protocol="email", Endpoint=alert_email.strip().lower())
        print(f"[SNS] Subscribed {alert_email} (confirm via inbox link).")
    return topic_arn


def ensure_ec2_instance_profile(session, region: str, account_id: str) -> str:
    """Create least-privilege IAM Role and Instance Profile for EC2 hosting."""
    iam = session.client("iam")
    role_name = "MediStock-EC2-Role"
    profile_name = "MediStock-EC2-InstanceProfile"
    trust_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "ec2.amazonaws.com"},
                "Action": "sts:AssumeRole",
            }
        ],
    }
    try:
        iam.get_role(RoleName=role_name)
    except ClientError:
        iam.create_role(RoleName=role_name, AssumeRolePolicyDocument=json.dumps(trust_policy))
        print(f"[IAM] Created role: {role_name}")
        time.sleep(5)

    policy_path = os.path.join(os.path.dirname(__file__), "iam", "ec2_least_privilege_policy.json")
    with open(policy_path, "r", encoding="utf-8") as fh:
        raw_policy = (
            fh.read()
            .replace("${AWS_REGION}", region)
            .replace("${AWS_ACCOUNT_ID}", account_id)
        )
    iam.put_role_policy(
        RoleName=role_name,
        PolicyName="MediStock-EC2-LeastPrivilege",
        PolicyDocument=raw_policy,
    )

    try:
        profile_arn = iam.get_instance_profile(InstanceProfileName=profile_name)["InstanceProfile"]["Arn"]
    except ClientError:
        profile_arn = iam.create_instance_profile(InstanceProfileName=profile_name)["InstanceProfile"]["Arn"]
        iam.add_role_to_instance_profile(InstanceProfileName=profile_name, RoleName=role_name)
        print(f"[IAM] Created EC2 Instance Profile: {profile_name}")
    return profile_arn


def main():
    parser = argparse.ArgumentParser(description="Provision MediStock AWS resources.")
    parser.add_argument("--region", default="ap-south-1")
    parser.add_argument("--alert-email", default=None, help="Email to subscribe to SNS alerts")
    args = parser.parse_args()

    session = boto3.Session(region_name=args.region)
    account_id = session.client("sts").get_caller_identity()["Account"]
    print(f"Provisioning MediStock in AWS Account {account_id} ({args.region})...")

    ensure_dynamodb_tables(session.client("dynamodb"))
    topic_arn = ensure_sns_topic(session.client("sns"), args.alert_email)
    profile_arn = ensure_ec2_instance_profile(session, args.region, account_id)

    print("\n=== Add these values to your EC2 .env file ===")
    print("FLASK_ENV=production")
    print("DB_BACKEND=dynamodb")
    print("USE_AWS_DYNAMODB=True")
    print("ENABLE_DEV_SEED=False")
    print(f"AWS_REGION={args.region}")
    print(f"SNS_TOPIC_ARN={topic_arn}")
    print(f"EC2_INSTANCE_PROFILE={profile_arn}")


if __name__ == "__main__":
    main()
