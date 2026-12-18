"""MediStock Flask application factory."""

from flask import Flask, g, jsonify, render_template, request, session
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from config import Config
from app.auth.cognito_service import is_cognito_active
from app.auth.security import get_csrf_token, verify_csrf_request
from app.aws_services.cloudwatch_logger import configure_logging
from app.database.dynamodb_service import is_dynamodb_active
from app.database.notifications_repo import list_recent_notifications
from app.database.sqlite_service import init_database
from app.notifications.sns_service import is_sns_configured
from app.routes.auth_routes import auth_bp
from app.routes.dashboard_routes import dashboard_bp
from app.routes.main_routes import main_bp
from app.routes.medicine_routes import medicine_bp
from app.routes.monitoring_routes import monitoring_bp
from app.routes.report_routes import report_bp
from app.routes.supplier_routes import supplier_bp
from app.routes.user_routes import user_bp


def create_app(config_class=Config) -> Flask:
    """Create and configure the MediStock Flask application."""
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.config.from_object(config_class)

    configure_logging(app)
    init_database(app)

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(medicine_bp)
    app.register_blueprint(supplier_bp)
    app.register_blueprint(monitoring_bp)
    app.register_blueprint(report_bp)
    app.register_blueprint(user_bp)

    app.jinja_env.globals["csrf_token"] = get_csrf_token

    @app.before_request
    def _protect_csrf():
        verify_csrf_request()

    @app.context_processor
    def inject_template_globals():
        unread_count = 0
        user = getattr(g, "current_user", None)
        if user:
            try:
                unread_count = sum(
                    1
                    for n in list_recent_notifications(limit=100)
                    if n.get("status", "UNREAD") == "UNREAD"
                )
            except Exception:
                unread_count = 0

        return {
            "current_user": user,
            "is_logged_in": bool(session.get("id_token") or session.get("user_id")),
            "db_backend_label": "AWS DynamoDB" if is_dynamodb_active() else "Local SQLite Mode",
            "is_aws_ddb": is_dynamodb_active(),
            "cognito_active": is_cognito_active(),
            "s3_configured": bool(app.config.get("S3_BUCKET_NAME")),
            "sns_configured": is_sns_configured(),
            "is_dev_mode": app.config.get("FLASK_ENV") != "production",
            "unread_alert_count": unread_count,
        }

    @app.errorhandler(400)
    def bad_request(err):
        if request.path.startswith("/api/"):
            return jsonify({"error": str(err)}), 400
        return render_template("errors/404.html", error_title="400 Bad Request", error_message=str(err)), 400

    @app.errorhandler(404)
    def not_found(_err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Resource not found."}), 404
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def server_error(err):
        app.logger.error("Unhandled 500 error: %s", err)
        if request.path.startswith("/api/"):
            return jsonify({"error": "Internal server error."}), 500
        return render_template("errors/500.html"), 500

    @app.errorhandler(NoCredentialsError)
    @app.errorhandler(BotoCoreError)
    @app.errorhandler(ClientError)
    def aws_connection_error(err):
        app.logger.error("AWS service error: %s", err)
        msg = (
            "AWS service connection failed. Check your AWS credentials (`aws login` / `aws configure`), "
            f"region ({app.config.get('AWS_REGION')}), and provisioned resources: {err}"
        )
        if request.path.startswith("/api/"):
            return jsonify({"error": msg}), 503
        return render_template("errors/404.html", error_title="AWS Connection Error", error_message=msg), 503

    return app
