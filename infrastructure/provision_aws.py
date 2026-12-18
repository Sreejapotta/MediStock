"""Idempotent AWS provisioning script for MediStock (Cognito, DynamoDB + PITR, S3, SNS, CloudWatch, Lambda, EventBridge, EC2 IAM).

IMPORTANT: Run ONLY after configuring AWS CLI credentials and reviewing expected AWS charges.
Never run automatically without explicit operator confirmation.
"""

import argparse
import io
import json
import os
import time
import zipfile
import boto3
from botocore.exceptions import ClientError


def ensure_dynamodb_tables(ddb_client) -> None:
    """Create the 5 MediStock DynamoDB tables with PAY_PER_REQUEST billing and PITR backups."""
    tables = [
        {
            "TableName": "MediStock_Users",
            "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "user_id", "KeyType": "S"},
                {"AttributeName": "email", "KeyType": "S"},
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
            "TableName": "MediStock_InventoryTransactions",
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

        try:
            ddb_client.update_continuous_backups(
                TableName=name,
                PointInTimeRecoverySpecification={"PointInTimeRecoveryEnabled": True},
            )
            print(f"[DynamoDB] PITR backup enabled: {name}")
        except ClientError as exc:
            print(f"[DynamoDB] PITR note for {name}: {exc}")


def ensure_s3_bucket(s3_client, bucket_name: str, region: str) -> None:
    """Create a private encrypted S3 bucket for medicine docs and exported reports."""
    try:
        s3_client.head_bucket(Bucket=bucket_name)
        print(f"[S3] Exists: {bucket_name}")
    except ClientError:
        print(f"[S3] Creating private bucket: {bucket_name}...")
        if region == "us-east-1":
            s3_client.create_bucket(Bucket=bucket_name)
        else:
            s3_client.create_bucket(
                Bucket=bucket_name,
                CreateBucketConfiguration={"LocationConstraint": region},
            )

    s3_client.put_public_access_block(
        Bucket=bucket_name,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
    )
    s3_client.put_bucket_encryption(
        Bucket=bucket_name,
        ServerSideEncryptionConfiguration={
            "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]
        },
    )
    s3_client.put_bucket_versioning(
        Bucket=bucket_name, VersioningConfiguration={"Status": "Enabled"}
    )
    print(f"[S3] Private access block, encryption, and versioning enabled: {bucket_name}")


def ensure_cognito(cognito_client) -> tuple[str, str]:
    """Create Cognito User Pool, RBAC groups, and App Client."""
    pools = cognito_client.list_user_pools(MaxResults=60).get("UserPools", [])
    pool_id = next((p["Id"] for p in pools if p["Name"] == "MediStock-UserPool"), None)
    if not pool_id:
        resp = cognito_client.create_user_pool(
            PoolName="MediStock-UserPool",
            UsernameAttributes=["email"],
            AutoVerifiedAttributes=["email"],
            Policies={
                "PasswordPolicy": {
                    "MinimumLength": 8,
                    "RequireUppercase": True,
                    "RequireLowercase": True,
                    "RequireNumbers": True,
                    "RequireSymbols": False,
                }
            },
        )
        pool_id = resp["UserPool"]["Id"]
        print(f"[Cognito] Created User Pool: {pool_id}")
    else:
        print(f"[Cognito] Exists User Pool: {pool_id}")

    for group_name, desc in [
        ("Admin", "MediStock Administrators"),
        ("Inventory Manager", "Inventory Managers"),
        ("Staff", "Pharmacy & Medical Staff"),
    ]:
        try:
            cognito_client.create_group(GroupName=group_name, UserPoolId=pool_id, Description=desc)
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "GroupExistsException":
                raise

    clients = cognito_client.list_user_pool_clients(UserPoolId=pool_id, MaxResults=60).get(
        "UserPoolClients", []
    )
    client_id = next((c["ClientId"] for c in clients if c["ClientName"] == "MediStock-WebClient"), None)
    if not client_id:
        c_resp = cognito_client.create_user_pool_client(
            UserPoolId=pool_id,
            ClientName="MediStock-WebClient",
            GenerateSecret=False,
            ExplicitAuthFlows=[
                "ALLOW_USER_PASSWORD_AUTH",
                "ALLOW_REFRESH_TOKEN_AUTH",
                "ALLOW_USER_SRP_AUTH",
            ],
        )
        client_id = c_resp["UserPoolClient"]["ClientId"]
        print(f"[Cognito] Created App Client: {client_id}")
    else:
        print(f"[Cognito] Exists App Client: {client_id}")

    return pool_id, client_id


def ensure_sns_topic(sns_client, alert_email: str | None) -> str:
    """Create the MediStock-Alerts SNS topic and optionally subscribe an email."""
    resp = sns_client.create_topic(Name="MediStock-Alerts")
    topic_arn = resp["TopicArn"]
    print(f"[SNS] Topic ARN: {topic_arn}")
    if alert_email:
        sns_client.subscribe(TopicArn=topic_arn, Protocol="email", Endpoint=alert_email.strip().lower())
        print(f"[SNS] Subscribed {alert_email} (confirm via inbox link).")
    return topic_arn


def ensure_cloudwatch_log_group(logs_client, log_group: str = "/medistock/application") -> None:
    """Create CloudWatch log group with 30-day retention."""
    try:
        logs_client.create_log_group(logGroupName=log_group)
        print(f"[CloudWatch] Created log group: {log_group}")
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceAlreadyExistsException":
            raise
    logs_client.put_retention_policy(logGroupName=log_group, retentionInDays=30)


def ensure_lambda_and_eventbridge(session, region: str, account_id: str, sns_topic_arn: str) -> None:
    """Deploy the daily stock & expiry Lambda monitor and EventBridge rule."""
    iam = session.client("iam")
    lam = session.client("lambda")
    events = session.client("events")

    role_name = "MediStock-Lambda-Role"
    trust_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "lambda.amazonaws.com"},
                "Action": "sts:AssumeRole",
            }
        ],
    }
    try:
        role_arn = iam.get_role(RoleName=role_name)["Role"]["Arn"]
    except ClientError:
        role_arn = iam.create_role(
            RoleName=role_name, AssumeRolePolicyDocument=json.dumps(trust_policy)
        )["Role"]["Arn"]
        time.sleep(8)

    policy_path = os.path.join(os.path.dirname(__file__), "iam", "lambda_least_privilege_policy.json")
    with open(policy_path, "r", encoding="utf-8") as fh:
        raw_policy = (
            fh.read()
            .replace("${AWS_REGION}", region)
            .replace("${AWS_ACCOUNT_ID}", account_id)
        )
    iam.put_role_policy(
        RoleName=role_name,
        PolicyName="MediStock-Lambda-LeastPrivilege",
        PolicyDocument=raw_policy,
    )

    lambda_src = os.path.join(
        os.path.dirname(__file__), "..", "lambda_functions", "stock_expiry_monitor.py"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(lambda_src, arcname="stock_expiry_monitor.py")
    zip_bytes = buf.getvalue()

    fn_name = "MediStock-StockExpiryMonitor"
    env_vars = {
        "Variables": {
            "DYNAMODB_MEDICINES_TABLE": "MediStock_Medicines",
            "DYNAMODB_NOTIFICATIONS_TABLE": "MediStock_Notifications",
            "SNS_TOPIC_ARN": sns_topic_arn,
        }
    }
    try:
        fn_arn = lam.get_function(FunctionName=fn_name)["Configuration"]["FunctionArn"]
        lam.update_function_code(FunctionName=fn_name, ZipFile=zip_bytes)
        print(f"[Lambda] Updated: {fn_name}")
    except ClientError:
        fn_arn = lam.create_function(
            FunctionName=fn_name,
            Runtime="python3.12",
            Role=role_arn,
            Handler="stock_expiry_monitor.lambda_handler",
            Code={"ZipFile": zip_bytes},
            Timeout=30,
            MemorySize=128,
            Environment=env_vars,
        )["FunctionArn"]
        print(f"[Lambda] Created: {fn_name}")

    rule_name = "MediStock-DailyExpiryCheck"
    rule_arn = events.put_rule(
        Name=rule_name,
        ScheduleExpression="cron(0 2 * * ? *)",
        State="ENABLED",
        Description="Daily MediStock low-stock and expiry monitoring scan",
    )["RuleArn"]
    try:
        lam.add_permission(
            FunctionName=fn_name,
            StatementId="AllowEventBridgeDailyInvoke",
            Action="lambda:InvokeFunction",
            Principal="events.amazonaws.com",
            SourceArn=rule_arn,
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceConflictException":
            raise
    events.put_targets(Rule=rule_name, Targets=[{"Id": "1", "Arn": fn_arn}])
    print(f"[EventBridge] Daily rule attached: {rule_name}")


def ensure_ec2_instance_profile(session, region: str, account_id: str, bucket_name: str) -> str:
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
            .replace("${S3_BUCKET_NAME}", bucket_name)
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
    parser = argparse.ArgumentParser(description="Provision all MediStock AWS resources.")
    parser.add_argument("--region", default="ap-south-1")
    parser.add_argument("--bucket", default=None, help="Globally unique S3 bucket name")
    parser.add_argument("--alert-email", default=None, help="Email to subscribe to SNS alerts")
    args = parser.parse_args()

    session = boto3.Session(region_name=args.region)
    account_id = session.client("sts").get_caller_identity()["Account"]
    bucket_name = args.bucket or f"medistock-files-{account_id}-{args.region}"
    print(f"Provisioning MediStock in AWS Account {account_id} ({args.region})...")

    ensure_dynamodb_tables(session.client("dynamodb"))
    ensure_s3_bucket(session.client("s3"), bucket_name, args.region)
    topic_arn = ensure_sns_topic(session.client("sns"), args.alert_email)
    pool_id, client_id = ensure_cognito(session.client("cognito-idp"))
    ensure_cloudwatch_log_group(session.client("logs"))
    ensure_lambda_and_eventbridge(session, args.region, account_id, topic_arn)
    profile_arn = ensure_ec2_instance_profile(session, args.region, account_id, bucket_name)

    print("\n=== Add these values to your .env file ===")
    print("FLASK_ENV=production")
    print("AUTH_BACKEND=cognito")
    print("DB_BACKEND=dynamodb")
    print("USE_AWS_DYNAMODB=True")
    print("ENABLE_DEV_SEED=False")
    print("ENABLE_CLOUDWATCH_LOGGING=True")
    print(f"AWS_REGION={args.region}")
    print(f"COGNITO_USER_POOL_ID={pool_id}")
    print(f"COGNITO_APP_CLIENT_ID={client_id}")
    print(f"S3_BUCKET_NAME={bucket_name}")
    print(f"SNS_TOPIC_ARN={topic_arn}")
    print(f"EC2_INSTANCE_PROFILE={profile_arn}")


if __name__ == "__main__":
    main()
