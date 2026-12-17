"""Authentication routes supporting Amazon Cognito (AWS mode) and local hashed-password fallback."""

import re
from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
import jwt
from werkzeug.security import check_password_hash, generate_password_hash

from app.auth.cognito_service import (
    CognitoAuthError,
    authenticate_user,
    confirm_forgot_password,
    confirm_registration,
    initiate_forgot_password,
    is_cognito_active,
    register_user,
    resend_confirmation_code,
    sign_out_user,
)
from app.auth.security import validate_password_strength
from app.auth.token_verifier import verify_cognito_token
from app.database.users_repo import create_user, get_user_by_email, upsert_cognito_user

auth_bp = Blueprint("auth", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _preserve_csrf_reset_session() -> None:
    csrf_token = session.get("_csrf_token")
    session.clear()
    if csrf_token:
        session["_csrf_token"] = csrf_token
    session.permanent = True


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate a user via Amazon Cognito or local password hash and create a secure session."""
    cognito_mode = is_cognito_active()
    if (cognito_mode and session.get("id_token") and session.get("access_token")) or (
        not cognito_mode and session.get("user_id")
    ):
        return redirect(url_for("dashboard.index"))

    is_dev = current_app.config.get("FLASK_ENV") != "production" and not cognito_mode

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not email or not password:
            flash("Email and password are required.", "danger")
            return render_template("auth/login.html", email=email, is_dev=is_dev, cognito_active=cognito_mode)

        if cognito_mode:
            try:
                tokens = authenticate_user(email, password)
                id_claims = verify_cognito_token(tokens["IdToken"], expected_token_use="id")
                verify_cognito_token(tokens["AccessToken"], expected_token_use="access")

                user_sub = id_claims["sub"]
                name = id_claims.get("name") or email.split("@")[0]
                groups = id_claims.get("cognito:groups", [])
                if "Admin" in groups:
                    role = "Admin"
                elif "Inventory Manager" in groups:
                    role = "Inventory Manager"
                else:
                    role = "Staff"

                profile = upsert_cognito_user(user_id=user_sub, name=name, email=email, role=role)
                if profile.get("status", "ACTIVE") != "ACTIVE":
                    flash("Your account is deactivated. Please contact an administrator.", "danger")
                    return render_template("auth/login.html", email=email, is_dev=False, cognito_active=True)

                _preserve_csrf_reset_session()
                session["id_token"] = tokens["IdToken"]
                session["access_token"] = tokens["AccessToken"]
                if tokens.get("RefreshToken"):
                    session["refresh_token"] = tokens["RefreshToken"]
                session["user_sub"] = user_sub
                session["user_id"] = user_sub
                session["user_role"] = profile.get("role", role)

                current_app.logger.info("Cognito user signed in: %s (%s)", email, session["user_role"])
                flash(f"Welcome back, {profile.get('name', name)}!", "success")
                next_url = request.args.get("next") or request.form.get("next")
                if next_url and next_url.startswith("/") and not next_url.startswith("//"):
                    return redirect(next_url)
                return redirect(url_for("dashboard.index"))
            except CognitoAuthError as exc:
                if exc.code == "UserNotConfirmedException":
                    flash(str(exc), "warning")
                    return redirect(url_for("auth.verify_email", email=email))
                flash(str(exc), "danger")
            except jwt.InvalidTokenError as exc:
                current_app.logger.error("Token verification failed during login: %s", exc)
                flash("Security verification of Cognito token failed.", "danger")
            except Exception as exc:
                current_app.logger.error("Cognito login error: %s", exc)
                flash("Unable to sign in with Amazon Cognito. Check AWS configuration.", "danger")
            return render_template("auth/login.html", email=email, is_dev=False, cognito_active=True)

        user = get_user_by_email(email)
        if not user or not check_password_hash(user.get("password_hash", ""), password):
            flash("Invalid email address or password.", "danger")
            return render_template("auth/login.html", email=email, is_dev=is_dev, cognito_active=False)

        if user.get("status", "ACTIVE") != "ACTIVE":
            flash("Your account is deactivated. Please contact an administrator.", "danger")
            return render_template("auth/login.html", email=email, is_dev=is_dev, cognito_active=False)

        _preserve_csrf_reset_session()
        session["user_id"] = user["user_id"]
        session["user_role"] = user["role"]

        current_app.logger.info("User signed in: %s (%s)", user["email"], user["role"])
        flash(f"Welcome back, {user['name']}!", "success")

        next_url = request.args.get("next") or request.form.get("next")
        if next_url and next_url.startswith("/") and not next_url.startswith("//"):
            return redirect(next_url)
        return redirect(url_for("dashboard.index"))

    return render_template("auth/login.html", is_dev=is_dev, cognito_active=cognito_mode)


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    """Register a new MediStock user (Cognito User Pool in AWS mode, or local fallback)."""
    cognito_mode = is_cognito_active()
    if (cognito_mode and session.get("id_token")) or (not cognito_mode and session.get("user_id")):
        return redirect(url_for("dashboard.index"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        department = request.form.get("department", "Central Pharmacy").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        form_data = {"name": name, "email": email, "phone": phone, "department": department}

        if not name or not email or not password:
            flash("Full name, email address, and password are required.", "danger")
            return render_template("auth/register.html", cognito_active=cognito_mode, **form_data)

        if len(name) < 2 or len(name) > 100:
            flash("Full name must be between 2 and 100 characters.", "danger")
            return render_template("auth/register.html", cognito_active=cognito_mode, **form_data)

        if not EMAIL_RE.match(email):
            flash("Please enter a valid email address.", "danger")
            return render_template("auth/register.html", cognito_active=cognito_mode, **form_data)

        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("auth/register.html", cognito_active=cognito_mode, **form_data)

        valid_pw, pw_err = validate_password_strength(password)
        if not valid_pw:
            flash(pw_err, "danger")
            return render_template("auth/register.html", cognito_active=cognito_mode, **form_data)

        if cognito_mode:
            try:
                result = register_user(name=name, email=email, password=password)
                if result.get("user_sub"):
                    try:
                        upsert_cognito_user(
                            user_id=result["user_sub"],
                            name=name,
                            email=email,
                            role="Staff",
                            phone=phone,
                            department=department or "Central Pharmacy",
                            status="ACTIVE",
                        )
                    except Exception as db_exc:
                        current_app.logger.warning("Could not pre-create DynamoDB profile: %s", db_exc)

                if result.get("user_confirmed"):
                    flash("Registration complete! Please sign in.", "success")
                    return redirect(url_for("auth.login"))

                flash("Registration successful! Enter the verification code sent to your email.", "success")
                return redirect(url_for("auth.verify_email", email=email))
            except CognitoAuthError as exc:
                flash(str(exc), "danger")
            except Exception as exc:
                current_app.logger.error("Cognito registration failed: %s", exc)
                flash("Registration failed. Please verify AWS Cognito configuration.", "danger")
            return render_template("auth/register.html", cognito_active=cognito_mode, **form_data)

        try:
            pw_hash = generate_password_hash(password)
            create_user(
                name=name,
                email=email,
                password_hash=pw_hash,
                role="Staff",
                phone=phone,
                department=department or "Central Pharmacy",
                status="ACTIVE",
            )
            current_app.logger.info("New user registered: %s (Staff)", email)
            flash("Account created successfully! Please sign in.", "success")
            return redirect(url_for("auth.login"))
        except ValueError as exc:
            flash(str(exc), "danger")
        except Exception as exc:
            current_app.logger.error("Registration failed: %s", exc)
            flash("Unable to complete registration. Please try again.", "danger")

        return render_template("auth/register.html", cognito_active=cognito_mode, **form_data)

    return render_template("auth/register.html", cognito_active=cognito_mode)


@auth_bp.route("/verify-email", methods=["GET", "POST"])
def verify_email():
    """Verify email with the confirmation code sent by Amazon Cognito."""
    if not is_cognito_active():
        flash("Email verification is managed via Amazon Cognito when AWS Cognito is enabled.", "info")
        return redirect(url_for("auth.login"))

    email = request.values.get("email", "").strip().lower()
    if request.method == "POST":
        action = request.form.get("action", "verify")
        if not email:
            flash("Email address is required.", "danger")
            return render_template("auth/verify_email.html", email=email)

        if action == "resend":
            try:
                resend_confirmation_code(email)
                flash("A new verification code has been sent to your email.", "info")
            except CognitoAuthError as exc:
                flash(str(exc), "danger")
            return render_template("auth/verify_email.html", email=email)

        code = request.form.get("code", "").strip()
        if not code:
            flash("Please enter the verification code.", "danger")
            return render_template("auth/verify_email.html", email=email)

        try:
            confirm_registration(email, code)
            flash("Email verified successfully! You can now sign in.", "success")
            return redirect(url_for("auth.login"))
        except CognitoAuthError as exc:
            flash(str(exc), "danger")

    return render_template("auth/verify_email.html", email=email)


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    """Request a password reset verification code from Amazon Cognito."""
    if not is_cognito_active():
        flash("Self-service password reset requires Amazon Cognito. Contact your Admin in local mode.", "info")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if not email:
            flash("Please enter your registered email address.", "danger")
            return render_template("auth/forgot_password.html")

        try:
            initiate_forgot_password(email)
            flash("Password reset code sent to your email address.", "info")
            return redirect(url_for("auth.reset_password", email=email))
        except CognitoAuthError as exc:
            flash(str(exc), "danger")

    return render_template("auth/forgot_password.html")


@auth_bp.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    """Confirm forgot-password code and set a new password in Amazon Cognito."""
    if not is_cognito_active():
        flash("Password reset requires Amazon Cognito.", "info")
        return redirect(url_for("auth.login"))

    email = request.values.get("email", "").strip().lower()
    if request.method == "POST":
        code = request.form.get("code", "").strip()
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not email or not code or not new_password:
            flash("Email, verification code, and new password are required.", "danger")
            return render_template("auth/reset_password.html", email=email)

        if new_password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("auth/reset_password.html", email=email)

        try:
            confirm_forgot_password(email, code, new_password)
            flash("Password reset successful! Please sign in with your new password.", "success")
            return redirect(url_for("auth.login"))
        except CognitoAuthError as exc:
            flash(str(exc), "danger")

    return render_template("auth/reset_password.html", email=email)


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    """Sign out from Amazon Cognito (if active) and clear the session securely."""
    access_token = session.get("access_token", "")
    if access_token and is_cognito_active():
        sign_out_user(access_token)
    session.clear()
    flash("You have been logged out securely.", "info")
    return redirect(url_for("auth.login"))
