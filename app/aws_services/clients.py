"""Shared Boto3 AWS client and resource factories."""

import boto3
from flask import current_app


def _get_session():
    region = current_app.config.get("AWS_REGION", "ap-south-1")
    profile = current_app.config.get("AWS_PROFILE")
    if profile:
        return boto3.Session(profile_name=profile, region_name=region)
    return boto3.Session(region_name=region)


def get_cognito_client():
    """Return a Boto3 Cognito Identity Provider client."""
    return _get_session().client("cognito-idp")


def get_dynamodb_resource():
    """Return a Boto3 DynamoDB service resource (supports DynamoDB Local via endpoint_url)."""
    endpoint = current_app.config.get("DYNAMODB_ENDPOINT_URL")
    kwargs = {"endpoint_url": endpoint} if endpoint else {}
    return _get_session().resource("dynamodb", **kwargs)


def get_dynamodb_client():
    """Return a Boto3 low-level DynamoDB client (supports DynamoDB Local via endpoint_url)."""
    endpoint = current_app.config.get("DYNAMODB_ENDPOINT_URL")
    kwargs = {"endpoint_url": endpoint} if endpoint else {}
    return _get_session().client("dynamodb", **kwargs)


def get_s3_client():
    """Return a Boto3 S3 client."""
    return _get_session().client("s3")


def get_sns_client():
    """Return a Boto3 SNS client."""
    return _get_session().client("sns")


def get_logs_client():
    """Return a Boto3 CloudWatch Logs client."""
    return _get_session().client("logs")
