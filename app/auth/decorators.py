"""Session authentication and role-based access control decorators."""

from functools import wraps
from flask import flash, g, jsonify, redirect, request, session, url_for

from app.database.users_repo import get_user_by_id


def _unauthorized_response():
    if request.path.startswith("/api/"):
        return jsonify({"error": "Authentication required."}), 401
    flash("Please sign in to access MediStock.", "warning")
    return redirect(url_for("auth.login", next=request.path))


def _load_authenticated_user() -> dict | None:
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
    """Protect a route by verifying an active authenticated session."""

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
