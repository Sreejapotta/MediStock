"""Authentication routes: registration, login, logout with password hashing and session security."""

import re
from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from app.auth.security import validate_password_strength
from app.database.users_repo import create_user, get_user_by_email

auth_bp = Blueprint("auth", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate a user via hashed password verification and create a secure session."""
    if session.get("user_id"):
        return redirect(url_for("dashboard.index"))

    is_dev = current_app.config.get("FLASK_ENV") != "production"

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not email or not password:
            flash("Email and password are required.", "danger")
            return render_template("auth/login.html", email=email, is_dev=is_dev)

        user = get_user_by_email(email)
        if not user or not check_password_hash(user.get("password_hash", ""), password):
            flash("Invalid email address or password.", "danger")
            return render_template("auth/login.html", email=email, is_dev=is_dev)

        if user.get("status", "ACTIVE") != "ACTIVE":
            flash("Your account is deactivated. Please contact an administrator.", "danger")
            return render_template("auth/login.html", email=email, is_dev=is_dev)

        csrf_token = session.get("_csrf_token")
        session.clear()
        if csrf_token:
            session["_csrf_token"] = csrf_token
        session.permanent = True
        session["user_id"] = user["user_id"]
        session["user_role"] = user["role"]

        current_app.logger.info("User signed in: %s (%s)", user["email"], user["role"])
        flash(f"Welcome back, {user['name']}!", "success")

        next_url = request.args.get("next") or request.form.get("next")
        if next_url and next_url.startswith("/") and not next_url.startswith("//"):
            return redirect(next_url)
        return redirect(url_for("dashboard.index"))

    return render_template("auth/login.html", is_dev=is_dev)


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    """Register a new MediStock user (always assigned Staff role by default)."""
    if session.get("user_id"):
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
            return render_template("auth/register.html", **form_data)

        if len(name) < 2 or len(name) > 100:
            flash("Full name must be between 2 and 100 characters.", "danger")
            return render_template("auth/register.html", **form_data)

        if not EMAIL_RE.match(email):
            flash("Please enter a valid email address.", "danger")
            return render_template("auth/register.html", **form_data)

        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("auth/register.html", **form_data)

        valid_pw, pw_err = validate_password_strength(password)
        if not valid_pw:
            flash(pw_err, "danger")
            return render_template("auth/register.html", **form_data)

        try:
            pw_hash = generate_password_hash(password)
            # Server-enforced least-privilege default role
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

        return render_template("auth/register.html", **form_data)

    return render_template("auth/register.html")


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    """Clear the user session securely."""
    session.clear()
    flash("You have been logged out securely.", "info")
    return redirect(url_for("auth.login"))
