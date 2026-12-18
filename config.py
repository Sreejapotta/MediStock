"""Application configuration loaded from environment variables."""

import os
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:
    """Central configuration for MediStock Flask & AWS integrations."""

    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-medistock-secret-change-in-prod")
    FLASK_ENV = os.environ.get("FLASK_ENV", "development").lower()
    DEBUG = os.environ.get("FLASK_DEBUG", "0") == "1"
    TESTING = False

    # Cookie & Session Security
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "False").lower() == "true"
    PERMANENT_SESSION_LIFETIME = 3600  # 1 hour

    # CSRF Protection
    CSRF_ENABLED = os.environ.get("CSRF_ENABLED", "True").lower() == "true"

    # Authentication Backend: "auto" | "local" | "cognito"
    # In "auto" mode, Amazon Cognito is used whenever COGNITO_USER_POOL_ID and COGNITO_APP_CLIENT_ID are configured.
    AUTH_BACKEND = os.environ.get("AUTH_BACKEND", "auto").lower()
    COGNITO_USER_POOL_ID = os.environ.get("COGNITO_USER_POOL_ID", "")
    COGNITO_APP_CLIENT_ID = os.environ.get("COGNITO_APP_CLIENT_ID", "")
    COGNITO_APP_CLIENT_SECRET = os.environ.get("COGNITO_APP_CLIENT_SECRET", "")

    # Database Backend: "auto" | "sqlite" | "dynamodb"
    # In "auto" mode, DynamoDB is used when USE_AWS_DYNAMODB=true or DYNAMODB_ENDPOINT_URL is set;
    # otherwise SQLite local fallback is used so the app works without AWS credentials.
    DB_BACKEND = os.environ.get("DB_BACKEND", "auto").lower()
    USE_AWS_DYNAMODB = os.environ.get("USE_AWS_DYNAMODB", "False").lower() == "true"
    SQLITE_DB_PATH = os.environ.get(
        "SQLITE_DB_PATH",
        os.path.join(BASE_DIR, "instance", "medistock.db"),
    )
    DYNAMODB_ENDPOINT_URL = os.environ.get("DYNAMODB_ENDPOINT_URL") or None

    # Development Seeding (only active in development mode when enabled)
    ENABLE_DEV_SEED = os.environ.get("ENABLE_DEV_SEED", "True").lower() == "true"

    # Upload limits (10 MB max per document)
    MAX_CONTENT_LENGTH = 10 * 1024 * 1024
    ALLOWED_DOCUMENT_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "doc", "docx", "csv", "txt"}

    # AWS General
    AWS_REGION = os.environ.get("AWS_REGION", "ap-south-1")
    AWS_PROFILE = os.environ.get("AWS_PROFILE") or None

    # Amazon DynamoDB Table Names
    DYNAMODB_USERS_TABLE = os.environ.get("DYNAMODB_USERS_TABLE", "MediStock_Users")
    DYNAMODB_MEDICINES_TABLE = os.environ.get("DYNAMODB_MEDICINES_TABLE", "MediStock_Medicines")
    DYNAMODB_SUPPLIERS_TABLE = os.environ.get("DYNAMODB_SUPPLIERS_TABLE", "MediStock_Suppliers")
    DYNAMODB_MOVEMENTS_TABLE = (
        os.environ.get("DYNAMODB_TRANSACTIONS_TABLE")
        or os.environ.get("DYNAMODB_MOVEMENTS_TABLE")
        or "MediStock_InventoryTransactions"
    )
    DYNAMODB_TRANSACTIONS_TABLE = DYNAMODB_MOVEMENTS_TABLE
    DYNAMODB_ACTIVITIES_TABLE = DYNAMODB_MOVEMENTS_TABLE
    DYNAMODB_NOTIFICATIONS_TABLE = os.environ.get("DYNAMODB_NOTIFICATIONS_TABLE", "MediStock_Notifications")

    # Amazon SNS (Optional email/SMS alerts)
    SNS_TOPIC_ARN = os.environ.get("SNS_TOPIC_ARN", "")
    SNS_SMS_PHONE = os.environ.get("SNS_SMS_PHONE", "")

    # Amazon S3 (Optional report/document storage)
    S3_BUCKET_NAME = os.environ.get("S3_BUCKET_NAME", "")

    # Amazon CloudWatch Logs (Optional on EC2)
    CLOUDWATCH_LOG_GROUP = os.environ.get("CLOUDWATCH_LOG_GROUP", "/medistock/application")
    CLOUDWATCH_LOG_STREAM = os.environ.get("CLOUDWATCH_LOG_STREAM", "flask-web-app")
    ENABLE_CLOUDWATCH_LOGGING = os.environ.get("ENABLE_CLOUDWATCH_LOGGING", "False").lower() == "true"

    @classmethod
    def is_development(cls) -> bool:
        return cls.FLASK_ENV != "production"

    @classmethod
    def is_dynamodb_active(cls) -> bool:
        if cls.DB_BACKEND == "dynamodb":
            return True
        if cls.DB_BACKEND == "sqlite":
            return False
        return bool(cls.USE_AWS_DYNAMODB or cls.DYNAMODB_ENDPOINT_URL)

    @classmethod
    def is_sns_configured(cls) -> bool:
        arn = (cls.SNS_TOPIC_ARN or "").strip()
        return bool(arn and "123456789012" not in arn and arn.startswith("arn:aws:sns:"))

    @classmethod
    def is_cognito_active(cls) -> bool:
        if cls.AUTH_BACKEND == "cognito":
            return True
        if cls.AUTH_BACKEND == "local":
            return False
        pool = (cls.COGNITO_USER_POOL_ID or "").strip()
        client = (cls.COGNITO_APP_CLIENT_ID or "").strip()
        return bool(pool and client and "XXXXXXXXX" not in pool)

    @classmethod
    def is_s3_configured(cls) -> bool:
        bucket = (cls.S3_BUCKET_NAME or "").strip()
        return bool(bucket and "yourname" not in bucket)
