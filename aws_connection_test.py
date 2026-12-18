"""Real AWS connectivity verification for MediStock (no mocked or fake statuses).

Tests:
1. AWS STS identity & credentials
2. Amazon DynamoDB table existence & real Put/Get/Delete read-write round-trip
3. Amazon S3 private bucket connectivity & public-access-block verification
4. Amazon SNS topic permissions & subscription listing
"""

import os
import sys
import uuid
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from aws_config import (
    get_aws_region,
    get_boto3_session,
    get_dynamodb_client,
    get_dynamodb_resource,
    get_s3_client,
    get_sns_client,
    get_table_names,
)


def run_real_aws_checks(verify_rw: bool = True) -> dict:
    """Execute live AWS API checks and return explicit CONNECTED / NOT CONNECTED statuses."""
    region = get_aws_region()
    results = {
        "region": region,
        "overall_connected": False,
        "services": {
            "sts": {"status": "NOT CONNECTED", "detail": ""},
            "dynamodb": {"status": "NOT CONNECTED", "detail": "", "tables": {}},
            "s3": {"status": "NOT CONNECTED", "detail": ""},
            "sns": {"status": "NOT CONNECTED", "detail": ""},
        },
    }

    # 1. AWS STS Identity
    try:
        session = get_boto3_session(region=region)
        ident = session.client("sts").get_caller_identity()
        results["services"]["sts"] = {
            "status": "CONNECTED",
            "detail": f"Account {ident['Account']} ({ident['Arn']})",
        }
    except (NoCredentialsError, BotoCoreError, ClientError) as exc:
        results["services"]["sts"] = {"status": "NOT CONNECTED", "detail": str(exc)}
        for svc_key in ("dynamodb", "s3", "sns"):
            results["services"][svc_key]["detail"] = "Skipped until AWS credentials are configured (STS check failed)"
        return results

    # 2. Amazon DynamoDB connectivity + read/write test
    table_names = get_table_names()
    try:
        ddb_client = get_dynamodb_client(region=region)
        ddb_resource = get_dynamodb_resource(region=region)
        all_tables_ok = True
        for logical_name, tbl_name in table_names.items():
            try:
                desc = ddb_client.describe_table(TableName=tbl_name)["Table"]
                results["services"]["dynamodb"]["tables"][tbl_name] = desc["TableStatus"]
                if desc["TableStatus"] != "ACTIVE":
                    all_tables_ok = False
            except ClientError as exc:
                results["services"]["dynamodb"]["tables"][tbl_name] = f"MISSING/ERROR: {exc.response['Error']['Code']}"
                all_tables_ok = False

        if all_tables_ok and verify_rw:
            probe_id = f"healthcheck-{uuid.uuid4().hex}"
            med_tbl = ddb_resource.Table(table_names["medicines"])
            med_tbl.put_item(
                Item={
                    "medicine_id": probe_id,
                    "medicine_name": "__aws_connection_probe__",
                    "batch_number": probe_id,
                }
            )
            fetched = med_tbl.get_item(Key={"medicine_id": probe_id}).get("Item")
            med_tbl.delete_item(Key={"medicine_id": probe_id})
            if not fetched or fetched.get("medicine_id") != probe_id:
                raise RuntimeError("DynamoDB Put/Get verification mismatch.")
            results["services"]["dynamodb"]["status"] = "CONNECTED"
            results["services"]["dynamodb"]["detail"] = "All 5 tables ACTIVE; live Put/Get/Delete verified"
        elif all_tables_ok:
            results["services"]["dynamodb"]["status"] = "CONNECTED"
            results["services"]["dynamodb"]["detail"] = "All 5 tables ACTIVE"
        else:
            results["services"]["dynamodb"]["status"] = "NOT CONNECTED"
            results["services"]["dynamodb"]["detail"] = "One or more DynamoDB tables are missing or not ACTIVE"
    except (BotoCoreError, ClientError, RuntimeError) as exc:
        results["services"]["dynamodb"]["status"] = "NOT CONNECTED"
        results["services"]["dynamodb"]["detail"] = str(exc)

    # 3. Amazon S3 connectivity & private bucket check
    bucket = (os.environ.get("S3_BUCKET_NAME") or "").strip()
    if not bucket:
        results["services"]["s3"] = {
            "status": "NOT CONFIGURED",
            "detail": "S3_BUCKET_NAME is not set in .env",
        }
    else:
        try:
            s3 = get_s3_client(region=region)
            s3.head_bucket(Bucket=bucket)
            pab = s3.get_public_access_block(Bucket=bucket)["PublicAccessBlockConfiguration"]
            is_private = all(
                pab.get(k, False)
                for k in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")
            )
            if verify_rw:
                probe_key = f"_healthcheck/{uuid.uuid4().hex}.txt"
                s3.put_object(Bucket=bucket, Key=probe_key, Body=b"ok", ServerSideEncryption="AES256")
                s3.delete_object(Bucket=bucket, Key=probe_key)
            results["services"]["s3"] = {
                "status": "CONNECTED",
                "detail": f"Bucket '{bucket}' accessible (PrivateBlock={is_private})",
            }
        except (BotoCoreError, ClientError) as exc:
            results["services"]["s3"] = {"status": "NOT CONNECTED", "detail": str(exc)}

    # 4. Amazon SNS permissions & topic check
    topic_arn = (os.environ.get("SNS_TOPIC_ARN") or "").strip()
    if not topic_arn:
        results["services"]["sns"] = {
            "status": "NOT CONFIGURED",
            "detail": "SNS_TOPIC_ARN is not set in .env",
        }
    else:
        try:
            sns = get_sns_client(region=region)
            attrs = sns.get_topic_attributes(TopicArn=topic_arn)["Attributes"]
            subs = sns.list_subscriptions_by_topic(TopicArn=topic_arn).get("Subscriptions", [])
            confirmed = sum(1 for s in subs if s.get("SubscriptionArn") not in ("PendingConfirmation", "Deleted", None))
            results["services"]["sns"] = {
                "status": "CONNECTED",
                "detail": f"Topic '{attrs.get('TopicArn')}' ready ({confirmed}/{len(subs)} confirmed subscriptions)",
            }
        except (BotoCoreError, ClientError) as exc:
            results["services"]["sns"] = {"status": "NOT CONNECTED", "detail": str(exc)}

    results["overall_connected"] = all(
        results["services"][k]["status"] == "CONNECTED" for k in ("sts", "dynamodb", "s3", "sns")
    )
    return results


def main() -> int:
    report = run_real_aws_checks(verify_rw=True)
    print(f"=== MediStock Real AWS Connection Verification (Region: {report['region']}) ===")
    for name, info in report["services"].items():
        print(f"[{info['status']}] {name.upper()}: {info['detail']}")
        if name == "dynamodb" and info.get("tables"):
            for tbl, st in info["tables"].items():
                print(f"    - {tbl}: {st}")

    print(f"\nOVERALL AWS STATUS: {'CONNECTED' if report['overall_connected'] else 'NOT CONNECTED'}")
    return 0 if report["overall_connected"] else 1


if __name__ == "__main__":
    sys.exit(main())
