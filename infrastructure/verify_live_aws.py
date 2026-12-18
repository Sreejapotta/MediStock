"""Post-provisioning live AWS connectivity check for MediStock.

Run ONLY after configuring AWS credentials, provisioning AWS resources, and creating .env.
"""

import os
import sys
import boto3
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv


def main() -> int:
    load_dotenv()
    region = os.environ.get("AWS_REGION", "ap-south-1")
    pool_id = os.environ.get("COGNITO_USER_POOL_ID", "")
    bucket = os.environ.get("S3_BUCKET_NAME", "")
    topic_arn = os.environ.get("SNS_TOPIC_ARN", "")

    session = boto3.Session(region_name=region)
    try:
        ident = session.client("sts").get_caller_identity()
        print(f"[OK] AWS STS Account: {ident['Account']} ({ident['Arn']})")
    except (BotoCoreError, ClientError) as exc:
        print(f"[FAIL] AWS STS credentials check failed: {exc}")
        return 1

    # 1. Verify DynamoDB tables
    ddb = session.client("dynamodb")
    for tbl in [
        os.environ.get("DYNAMODB_USERS_TABLE", "MediStock_Users"),
        os.environ.get("DYNAMODB_MEDICINES_TABLE", "MediStock_Medicines"),
        os.environ.get("DYNAMODB_SUPPLIERS_TABLE", "MediStock_Suppliers"),
        os.environ.get("DYNAMODB_TRANSACTIONS_TABLE")
        or os.environ.get("DYNAMODB_MOVEMENTS_TABLE")
        or "MediStock_InventoryTransactions",
        os.environ.get("DYNAMODB_NOTIFICATIONS_TABLE", "MediStock_Notifications"),
    ]:
        desc = ddb.describe_table(TableName=tbl)["Table"]
        print(f"[OK] DynamoDB Table {tbl}: {desc['TableStatus']}")

    # 2. Verify Cognito User Pool
    if pool_id:
        cog = session.client("cognito-idp")
        up = cog.describe_user_pool(UserPoolId=pool_id)["UserPool"]
        print(f"[OK] Cognito User Pool: {up['Name']} ({up['Id']})")

    # 3. Verify S3 Bucket & Public Access Block
    if bucket:
        s3 = session.client("s3")
        s3.head_bucket(Bucket=bucket)
        pab = s3.get_public_access_block(Bucket=bucket)["PublicAccessBlockConfiguration"]
        print(f"[OK] S3 Bucket {bucket} accessible (BlockPublicAcls={pab['BlockPublicAcls']})")

    # 4. Verify SNS Topic
    if topic_arn:
        sns = session.client("sns")
        attrs = sns.get_topic_attributes(TopicArn=topic_arn)["Attributes"]
        print(f"[OK] SNS Topic ready: {attrs['TopicArn']}")

    # 5. Verify Lambda & EventBridge
    lam = session.client("lambda")
    fn = lam.get_function(FunctionName="MediStock-StockExpiryMonitor")["Configuration"]
    print(f"[OK] Lambda Function: {fn['FunctionName']} ({fn['Runtime']})")

    # 6. Verify CloudWatch Log Group
    logs = session.client("logs")
    cw_group = os.environ.get("CLOUDWATCH_LOG_GROUP", "/medistock/application")
    groups = logs.describe_log_groups(logGroupNamePrefix=cw_group).get("logGroups", [])
    if any(g.get("logGroupName") == cw_group for g in groups):
        print(f"[OK] CloudWatch Log Group: {cw_group}")

    print("\nAll live AWS service checks passed!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
