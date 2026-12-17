"""Public landing page and health check routes."""

from flask import Blueprint, jsonify, render_template, session, current_app
from app.database.dynamodb_service import is_dynamodb_active
from app.notifications.sns_service import is_sns_configured

main_bp = Blueprint("main", __name__)


@main_bp.route("/")
def home():
    """Render the public MediStock Landing Page."""
    is_authenticated = bool(session.get("user_id"))
    return render_template("home.html", is_authenticated=is_authenticated)


@main_bp.route("/health")
def health():
    """Health check endpoint for EC2/load-balancer monitoring."""
    return (
        jsonify(
            {
                "status": "healthy",
                "service": "MediStock",
                "database_backend": "dynamodb" if is_dynamodb_active() else "sqlite",
                "sns_configured": is_sns_configured(),
                "environment": current_app.config.get("FLASK_ENV", "development"),
            }
        ),
        200,
    )
