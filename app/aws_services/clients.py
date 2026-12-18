"""Shared Boto3 AWS client and resource factories backed by aws_config.py."""

from flask import current_app

from aws_config import (
    get_boto3_session,
    get_cognito_client as _cfg_cognito,
    get_dynamodb_client as _cfg_ddb_client,
    get_dynamodb_resource as _cfg_ddb_resource,
    get_logs_client as _cfg_logs,
    get_s3_client as _cfg_s3,
    get_sns_client as _cfg_sns,
)


def _get_session():
    return get_boto3_session(
        region=current_app.config.get("AWS_REGION", "ap-south-1"),
        profile=current_app.config.get("AWS_PROFILE"),
    )


def get_cognito_client():
    """Return a Boto3 Cognito Identity Provider client."""
    return _cfg_cognito(
        region=current_app.config.get("AWS_REGION", "ap-south-1"),
        profile=current_app.config.get("AWS_PROFILE"),
    )


def get_dynamodb_resource():
    """Return a Boto3 DynamoDB service resource (supports DynamoDB Local via endpoint_url)."""
    return _cfg_ddb_resource(
        region=current_app.config.get("AWS_REGION", "ap-south-1"),
        profile=current_app.config.get("AWS_PROFILE"),
        endpoint_url=current_app.config.get("DYNAMODB_ENDPOINT_URL"),
    )


def get_dynamodb_client():
    """Return a Boto3 low-level DynamoDB client (supports DynamoDB Local via endpoint_url)."""
    return _cfg_ddb_client(
        region=current_app.config.get("AWS_REGION", "ap-south-1"),
        profile=current_app.config.get("AWS_PROFILE"),
        endpoint_url=current_app.config.get("DYNAMODB_ENDPOINT_URL"),
    )


def get_s3_client():
    """Return a Boto3 S3 client."""
    return _cfg_s3(
        region=current_app.config.get("AWS_REGION", "ap-south-1"),
        profile=current_app.config.get("AWS_PROFILE"),
    )


def get_sns_client():
    """Return a Boto3 SNS client."""
    return _cfg_sns(
        region=current_app.config.get("AWS_REGION", "ap-south-1"),
        profile=current_app.config.get("AWS_PROFILE"),
    )


def get_logs_client():
    """Return a Boto3 CloudWatch Logs client."""
    return _cfg_logs(
        region=current_app.config.get("AWS_REGION", "ap-south-1"),
        profile=current_app.config.get("AWS_PROFILE"),
    )
