"""Public landing page and health check routes."""

from flask import Blueprint, jsonify, render_template, session, current_app
from app.auth.cognito_service import is_cognito_active
from app.auth.decorators import login_required
from app.database.dynamodb_service import is_dynamodb_active
from app.notifications.sns_service import is_sns_configured
from aws_connection_test import run_real_aws_checks

main_bp = Blueprint("main", __name__)


@main_bp.route("/")
def home():
    """Render the public MediStock Landing Page."""
    is_authenticated = bool(session.get("id_token") or session.get("user_id"))
    return render_template("home.html", is_authenticated=is_authenticated)


@main_bp.route("/health")
def health():
    """Health check endpoint for EC2/load-balancer monitoring."""
    return (
        jsonify(
            {
                "status": "healthy",
                "service": "MediStock",
                "auth_backend": "cognito" if is_cognito_active() else "local",
                "database_backend": "dynamodb" if is_dynamodb_active() else "sqlite",
                "s3_configured": bool(current_app.config.get("S3_BUCKET_NAME")),
                "sns_configured": is_sns_configured(),
                "cloudwatch_enabled": bool(current_app.config.get("ENABLE_CLOUDWATCH_LOGGING")),
                "environment": current_app.config.get("FLASK_ENV", "development"),
            }
        ),
        200,
    )


@main_bp.route("/api/aws-status")
@login_required
def aws_status():
    """Run real AWS API checks (STS, DynamoDB, S3, SNS) — never fakes CONNECTED."""
    report = run_real_aws_checks(verify_rw=False)
    return jsonify(report), (200 if report["overall_connected"] else 503)
