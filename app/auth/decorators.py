"""Session/Cognito authentication and role-based access control decorators."""

from functools import wraps
from flask import current_app, flash, g, jsonify, redirect, request, session, url_for
import jwt

from app.auth.cognito_service import CognitoAuthError, is_cognito_active, refresh_tokens
from app.auth.token_verifier import verify_cognito_token
from app.database.users_repo import get_user_by_id, upsert_cognito_user


def _unauthorized_response():
    if request.path.startswith("/api/"):
        return jsonify({"error": "Authentication required."}), 401
    flash("Please sign in to access MediStock.", "warning")
    return redirect(url_for("auth.login", next=request.path))


def _load_cognito_user() -> dict | None:
    id_token = session.get("id_token")
    access_token = session.get("access_token")
    if not id_token or not access_token:
        return None

    try:
        id_claims = verify_cognito_token(id_token, expected_token_use="id")
        access_claims = verify_cognito_token(access_token, expected_token_use="access")
    except jwt.ExpiredSignatureError:
        refresh_token = session.get("refresh_token")
        sub = session.get("user_sub", "")
        if not refresh_token:
            session.clear()
            return None
        try:
            refreshed = refresh_tokens(refresh_token, sub)
            if not refreshed.get("IdToken") or not refreshed.get("AccessToken"):
                session.clear()
                return None
            session["id_token"] = refreshed["IdToken"]
            session["access_token"] = refreshed["AccessToken"]
            id_claims = verify_cognito_token(session["id_token"], expected_token_use="id")
            access_claims = verify_cognito_token(session["access_token"], expected_token_use="access")
        except (CognitoAuthError, jwt.InvalidTokenError):
            session.clear()
            return None
    except jwt.InvalidTokenError as exc:
        current_app.logger.warning("Invalid Cognito token rejected: %s", exc)
        session.clear()
        return None

    user_id = id_claims.get("sub")
    if not user_id or user_id != access_claims.get("sub"):
        session.clear()
        return None

    groups = id_claims.get("cognito:groups", [])
    if "Admin" in groups:
        default_role = "Admin"
    elif "Inventory Manager" in groups:
        default_role = "Inventory Manager"
    else:
        default_role = "Staff"

    name = id_claims.get("name") or id_claims.get("email", "User")
    email = id_claims.get("email", "")

    profile = get_user_by_id(user_id)
    if not profile:
        profile = upsert_cognito_user(user_id=user_id, name=name, email=email, role=default_role)
    elif "Admin" in groups and profile.get("role") != "Admin":
        profile["role"] = "Admin"

    if profile.get("status", "ACTIVE") != "ACTIVE":
        session.clear()
        return None

    safe_user = dict(profile)
    safe_user.pop("password_hash", None)
    return safe_user


def _load_authenticated_user() -> dict | None:
    if is_cognito_active():
        return _load_cognito_user()

    user_id = session.get("user_id")
    if not user_id:
        return None
    user = get_user_by_id(user_id)
    if not user or user.get("status", "ACTIVE") != "ACTIVE":
        session.clear()
        return None
    safe_user = dict(user)
    safe_user.pop("password_hash", None)
    return safe_user


def login_required(view_func):
    """Protect a route by verifying an active authenticated session or Cognito JWTs."""

    @wraps(view_func)
    def wrapped(*args, **kwargs):
        user = _load_authenticated_user()
        if not user:
            return _unauthorized_response()
        g.current_user = user
        return view_func(*args, **kwargs)

    return wrapped


def roles_required(*allowed_roles: str):
    """Restrict access to users whose role is in allowed_roles."""

    def decorator(view_func):
        @wraps(view_func)
        @login_required
        def wrapped(*args, **kwargs):
            if g.current_user.get("role") not in allowed_roles:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Insufficient permissions for this action."}), 403
                flash(
                    f"Access denied: Requires {', '.join(allowed_roles)} privileges.",
                    "danger",
                )
                return redirect(url_for("dashboard.index"))
            return view_func(*args, **kwargs)

        return wrapped

    return decorator


def admin_required(view_func):
    """Restrict access to Admin users."""
    return roles_required("Admin")(view_func)


def manager_or_admin_required(view_func):
    """Restrict access to Admin or Inventory Manager users."""
    return roles_required("Admin", "Inventory Manager")(view_func)
