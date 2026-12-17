"""CSRF protection and password validation helpers."""

import hmac
import re
import secrets
from flask import abort, current_app, request, session


def get_csrf_token() -> str:
    """Return or generate a per-session CSRF token."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def verify_csrf_request() -> None:
    """Validate CSRF token on state-changing HTTP requests when enabled."""
    if not current_app.config.get("CSRF_ENABLED", True):
        return
    if request.method in ("GET", "HEAD", "OPTIONS", "TRACE"):
        return

    expected = session.get("_csrf_token", "")
    provided = request.form.get("csrf_token") or request.headers.get("X-CSRFToken", "")
    if not expected or not provided or not hmac.compare_digest(expected, provided):
        current_app.logger.warning("CSRF verification failed for %s %s", request.method, request.path)
        abort(400, description="Invalid or missing CSRF security token. Please refresh and try again.")


def validate_password_strength(password: str) -> tuple[bool, str | None]:
    """Enforce strong password rules (min 8 chars, at least one letter and one digit)."""
    if len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not re.search(r"[A-Za-z]", password):
        return False, "Password must include at least one letter."
    if not re.search(r"\d", password):
        return False, "Password must include at least one number."
    return True, None
