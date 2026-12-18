"""User management (Admin only) and user profile/settings routes."""

import re
from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from app.auth.cognito_service import (
    CognitoAuthError,
    change_user_password,
    is_cognito_active,
    register_user,
)
from app.auth.decorators import admin_required, login_required
from app.auth.security import validate_password_strength
from app.database.dynamodb_service import is_dynamodb_active
from aws_connection_test import run_real_aws_checks
from app.database.users_repo import (
    VALID_ROLES,
    create_user,
    get_user_by_id,
    list_all_users,
    update_user_password,
    update_user_profile,
    update_user_role,
    update_user_status,
    upsert_cognito_user,
)
from app.notifications.sns_service import is_sns_configured, list_topic_subscriptions, subscribe_email_to_topic

user_bp = Blueprint("users", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@user_bp.route("/users")
@admin_required
def manage_users():
    """Admin-only User Management page."""
    users = list_all_users()
    for u in users:
        u.pop("password_hash", None)
    subscriptions = list_topic_subscriptions()
    return render_template(
        "users/manage.html",
        users=users,
        valid_roles=VALID_ROLES,
        subscriptions=subscriptions,
        sns_configured=is_sns_configured(),
    )


@user_bp.route("/users/create", methods=["POST"])
@admin_required
def create_managed_user():
    """Admin action to add a new staff, manager, or admin account."""
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    role = request.form.get("role", "Staff").strip()
    phone = request.form.get("phone", "").strip()
    department = request.form.get("department", "Central Pharmacy").strip()
    password = request.form.get("password", "")

    if not name or not email or not password:
        flash("Name, email, and initial password are required.", "danger")
        return redirect(url_for("users.manage_users"))
    if not EMAIL_RE.match(email):
        flash("Invalid email address.", "danger")
        return redirect(url_for("users.manage_users"))
    if role not in VALID_ROLES:
        flash("Invalid role selected.", "danger")
        return redirect(url_for("users.manage_users"))
    valid_pw, pw_err = validate_password_strength(password)
    if not valid_pw:
        flash(pw_err, "danger")
        return redirect(url_for("users.manage_users"))

    if is_cognito_active():
        try:
            reg = register_user(name=name, email=email, password=password)
            sub = reg.get("user_sub")
            if sub:
                upsert_cognito_user(
                    user_id=sub,
                    name=name,
                    email=email,
                    role=role,
                    phone=phone,
                    department=department,
                    status="ACTIVE",
                )
            flash(
                f"User '{email}' registered in Amazon Cognito with role '{role}'. "
                "They must verify their email code before signing in.",
                "success",
            )
        except CognitoAuthError as exc:
            flash(str(exc), "danger")
        except Exception as exc:
            flash(f"Failed to create Cognito user: {exc}", "danger")
        return redirect(url_for("users.manage_users"))

    try:
        create_user(
            name=name,
            email=email,
            password_hash=generate_password_hash(password),
            role=role,
            phone=phone,
            department=department,
        )
        flash(f"User '{email}' created with role '{role}'.", "success")
    except ValueError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("users.manage_users"))


@user_bp.route("/users/<user_id>/role", methods=["POST"])
@admin_required
def change_role(user_id: str):
    """Update a user's role ('Admin', 'Inventory Manager', or 'Staff')."""
    new_role = request.form.get("role", "Staff")
    if new_role not in VALID_ROLES:
        flash("Invalid role specified.", "danger")
        return redirect(url_for("users.manage_users"))

    if user_id == g.current_user["user_id"] and new_role != "Admin":
        flash("You cannot demote your own active Admin account.", "warning")
        return redirect(url_for("users.manage_users"))

    updated = update_user_role(user_id, new_role)
    if updated:
        current_app.logger.info(
            "Role updated for user %s -> %s by %s", user_id, new_role, g.current_user["email"]
        )
        flash(f"Updated role for {updated.get('email')} to {new_role}.", "success")
    else:
        flash("User record not found.", "danger")
    return redirect(url_for("users.manage_users"))


@user_bp.route("/users/<user_id>/status", methods=["POST"])
@admin_required
def toggle_status(user_id: str):
    """Activate or deactivate a user account."""
    new_status = request.form.get("status", "ACTIVE").strip().upper()
    if new_status not in ("ACTIVE", "INACTIVE"):
        flash("Invalid status.", "danger")
        return redirect(url_for("users.manage_users"))

    if user_id == g.current_user["user_id"] and new_status != "ACTIVE":
        flash("You cannot deactivate your own active Admin account.", "warning")
        return redirect(url_for("users.manage_users"))

    updated = update_user_status(user_id, new_status)
    if updated:
        flash(f"Account {updated.get('email')} is now {new_status}.", "info")
    else:
        flash("User not found.", "danger")
    return redirect(url_for("users.manage_users"))


@user_bp.route("/users/subscribe-sns", methods=["POST"])
@admin_required
def subscribe_sns():
    """Subscribe an email address to the AWS SNS alert topic."""
    email = request.form.get("email", "").strip().lower()
    if not email or not EMAIL_RE.match(email):
        flash("Please enter a valid email address.", "danger")
        return redirect(url_for("users.manage_users"))
    try:
        subscribe_email_to_topic(email)
        flash(
            f"SNS subscription request sent to {email}. Check inbox to confirm.",
            "success",
        )
    except Exception as exc:
        flash(f"SNS subscription note: {exc}", "warning")
    return redirect(url_for("users.manage_users"))


@user_bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    """User Profile and Settings page."""
    if request.method == "POST":
        form_action = request.form.get("form_action", "profile")

        if form_action == "password":
            current_pw = request.form.get("current_password", "")
            new_pw = request.form.get("new_password", "")
            confirm_pw = request.form.get("confirm_password", "")

            if not current_pw or not new_pw:
                flash("Current and new passwords are required.", "danger")
                return redirect(url_for("users.profile"))
            if new_pw != confirm_pw:
                flash("New passwords do not match.", "danger")
                return redirect(url_for("users.profile"))

            valid_pw, pw_err = validate_password_strength(new_pw)
            if not valid_pw:
                flash(pw_err, "danger")
                return redirect(url_for("users.profile"))

            if is_cognito_active():
                try:
                    change_user_password(session.get("access_token", ""), current_pw, new_pw)
                    flash("Cognito password updated successfully.", "success")
                except CognitoAuthError as exc:
                    flash(str(exc), "danger")
                return redirect(url_for("users.profile"))

            full_user = get_user_by_id(g.current_user["user_id"])
            if not full_user or not check_password_hash(full_user.get("password_hash", ""), current_pw):
                flash("Current password is incorrect.", "danger")
                return redirect(url_for("users.profile"))

            update_user_password(g.current_user["user_id"], generate_password_hash(new_pw))
            flash("Password updated successfully.", "success")
            return redirect(url_for("users.profile"))

        # Update profile details and alert settings
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        department = request.form.get("department", "Central Pharmacy").strip()
        notify_email = request.form.get("notify_email") == "on"
        notify_low_stock = request.form.get("notify_low_stock") == "on"
        notify_expiry = request.form.get("notify_expiry") == "on"

        if len(name) < 2:
            flash("Name must be at least 2 characters.", "danger")
            return redirect(url_for("users.profile"))

        updated = update_user_profile(
            user_id=g.current_user["user_id"],
            name=name,
            phone=phone,
            department=department,
            notify_email=notify_email,
            notify_low_stock=notify_low_stock,
            notify_expiry=notify_expiry,
        )
        if updated:
            flash("Profile & notification settings saved.", "success")
        return redirect(url_for("users.profile"))

    aws_report = run_real_aws_checks(verify_rw=False)
    return render_template(
        "users/profile.html",
        user=g.current_user,
        db_backend="AWS DynamoDB" if is_dynamodb_active() else "SQLite Local Fallback",
        sns_configured=is_sns_configured(),
        cognito_active=is_cognito_active(),
        s3_configured=bool(current_app.config.get("S3_BUCKET_NAME")),
        aws_report=aws_report,
    )
