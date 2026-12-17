"""Amazon S3 file storage service for documents and generated inventory reports."""

import os
import uuid
from flask import current_app
from werkzeug.utils import secure_filename
from botocore.exceptions import BotoCoreError, ClientError

from app.aws_services.clients import get_s3_client


def allowed_file(filename: str) -> bool:
    """Check whether the uploaded filename has an allowed extension."""
    if "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in current_app.config["ALLOWED_DOCUMENT_EXTENSIONS"]


def upload_file_to_s3(file_storage, folder: str, content_type: str | None = None) -> dict:
    """Upload a Werkzeug FileStorage object privately to Amazon S3 and return object metadata."""
    bucket = current_app.config["S3_BUCKET_NAME"]
    if not bucket:
        raise RuntimeError("S3_BUCKET_NAME is not configured.")

    safe_name = secure_filename(file_storage.filename or "document")
    unique_key = f"{folder.strip('/')}/{uuid.uuid4().hex}_{safe_name}"
    extra_args = {"ServerSideEncryption": "AES256"}
    resolved_type = content_type or getattr(file_storage, "mimetype", None)
    if resolved_type:
        extra_args["ContentType"] = resolved_type

    s3 = get_s3_client()
    file_storage.stream.seek(0)
    s3.upload_fileobj(file_storage.stream, bucket, unique_key, ExtraArgs=extra_args)
    return {"s3_key": unique_key, "filename": safe_name}


def upload_bytes_to_s3(data: bytes, s3_key: str, content_type: str) -> str:
    """Upload raw bytes (e.g., generated CSV/PDF report) privately to S3."""
    bucket = current_app.config["S3_BUCKET_NAME"]
    if not bucket:
        raise RuntimeError("S3_BUCKET_NAME is not configured.")

    s3 = get_s3_client()
    s3.put_object(
        Bucket=bucket,
        Key=s3_key,
        Body=data,
        ContentType=content_type,
        ServerSideEncryption="AES256",
    )
    return s3_key


def generate_presigned_download_url(s3_key: str, expiration: int = 300, download_name: str | None = None) -> str:
    """Generate a temporary pre-signed URL for private S3 object download."""
    bucket = current_app.config["S3_BUCKET_NAME"]
    s3 = get_s3_client()
    params = {"Bucket": bucket, "Key": s3_key}
    if download_name:
        params["ResponseContentDisposition"] = f'attachment; filename="{os.path.basename(download_name)}"'
    return s3.generate_presigned_url("get_object", Params=params, ExpiresIn=expiration)


def list_reports_in_s3(prefix: str = "reports/") -> list[dict]:
    """List generated inventory reports stored in S3."""
    bucket = current_app.config["S3_BUCKET_NAME"]
    if not bucket:
        return []
    s3 = get_s3_client()
    try:
        response = s3.list_objects_v2(Bucket=bucket, Prefix=prefix)
        items = []
        for obj in response.get("Contents", []):
            key = obj["Key"]
            if key.endswith("/"):
                continue
            items.append(
                {
                    "s3_key": key,
                    "filename": os.path.basename(key),
                    "size_bytes": obj["Size"],
                    "last_modified": obj["LastModified"].strftime("%Y-%m-%d %H:%M UTC"),
                }
            )
        items.sort(key=lambda x: x["last_modified"], reverse=True)
        return items
    except (BotoCoreError, ClientError) as exc:
        current_app.logger.error("Failed to list S3 reports: %s", exc)
        return []


def delete_s3_object(s3_key: str) -> None:
    """Delete an object from S3 by key."""
    if not s3_key:
        return
    bucket = current_app.config["S3_BUCKET_NAME"]
    if not bucket:
        return
    s3 = get_s3_client()
    s3.delete_object(Bucket=bucket, Key=s3_key)
