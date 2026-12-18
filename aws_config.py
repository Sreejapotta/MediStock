"""Centralized AWS Boto3 session and client configuration for MediStock.

Supports:
- Local development via AWS_PROFILE or standard AWS environment/CLI credentials.
- Amazon EC2 production via attached IAM Instance Profile (no static keys required).
"""

import os
import boto3
from dotenv import load_dotenv

load_dotenv()


def get_aws_region(region: str | None = None) -> str:
    """Return the configured AWS region consistently across app and setup scripts."""
    return (region or os.environ.get("AWS_REGION") or "ap-south-1").strip()


def get_aws_profile(profile: str | None = None) -> str | None:
    """Return the configured AWS named profile, or None to use default/IAM Role chain."""
    resolved = (profile if profile is not None else os.environ.get("AWS_PROFILE", "")).strip()
    return resolved or None


def get_boto3_session(region: str | None = None, profile: str | None = None) -> boto3.Session:
    """Create a Boto3 Session using named profile (local) or IAM Role (EC2)."""
    resolved_region = get_aws_region(region)
    resolved_profile = get_aws_profile(profile)
    if resolved_profile:
        return boto3.Session(profile_name=resolved_profile, region_name=resolved_region)
    return boto3.Session(region_name=resolved_region)


def get_table_names() -> dict[str, str]:
    """Return consistent DynamoDB table names across Flask and setup scripts."""
    tx_table = (
        os.environ.get("DYNAMODB_TRANSACTIONS_TABLE")
        or os.environ.get("DYNAMODB_MOVEMENTS_TABLE")
        or "MediStock_InventoryTransactions"
    )
    return {
        "users": os.environ.get("DYNAMODB_USERS_TABLE", "MediStock_Users"),
        "medicines": os.environ.get("DYNAMODB_MEDICINES_TABLE", "MediStock_Medicines"),
        "suppliers": os.environ.get("DYNAMODB_SUPPLIERS_TABLE", "MediStock_Suppliers"),
        "transactions": tx_table,
        "notifications": os.environ.get("DYNAMODB_NOTIFICATIONS_TABLE", "MediStock_Notifications"),
    }


def get_dynamodb_resource(region: str | None = None, profile: str | None = None, endpoint_url: str | None = None):
    """Return a Boto3 DynamoDB service resource."""
    endpoint = endpoint_url or os.environ.get("DYNAMODB_ENDPOINT_URL") or None
    kwargs = {"endpoint_url": endpoint} if endpoint else {}
    return get_boto3_session(region=region, profile=profile).resource("dynamodb", **kwargs)


def get_dynamodb_client(region: str | None = None, profile: str | None = None, endpoint_url: str | None = None):
    """Return a Boto3 low-level DynamoDB client."""
    endpoint = endpoint_url or os.environ.get("DYNAMODB_ENDPOINT_URL") or None
    kwargs = {"endpoint_url": endpoint} if endpoint else {}
    return get_boto3_session(region=region, profile=profile).client("dynamodb", **kwargs)


def get_s3_client(region: str | None = None, profile: str | None = None):
    """Return a Boto3 S3 client."""
    return get_boto3_session(region=region, profile=profile).client("s3")


def get_sns_client(region: str | None = None, profile: str | None = None):
    """Return a Boto3 SNS client."""
    return get_boto3_session(region=region, profile=profile).client("sns")


def get_cognito_client(region: str | None = None, profile: str | None = None):
    """Return a Boto3 Cognito IDP client."""
    return get_boto3_session(region=region, profile=profile).client("cognito-idp")


def get_logs_client(region: str | None = None, profile: str | None = None):
    """Return a Boto3 CloudWatch Logs client."""
    return get_boto3_session(region=region, profile=profile).client("logs")
