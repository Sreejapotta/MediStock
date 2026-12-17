"""Amazon Cognito User Pool operations via Boto3."""

import base64
import hashlib
import hmac
from flask import current_app
from botocore.exceptions import BotoCoreError, ClientError

from app.aws_services.clients import get_cognito_client


class CognitoAuthError(Exception):
    """Domain error wrapping Cognito client errors with user-friendly messages."""

    def __init__(self, message: str, code: str = "CognitoError"):
        super().__init__(message)
        self.code = code


def is_cognito_active() -> bool:
    """Return True when Amazon Cognito authentication should be used."""
    backend = (current_app.config.get("AUTH_BACKEND") or "auto").lower()
    if backend == "cognito":
        return True
    if backend == "local":
        return False
    pool_id = (current_app.config.get("COGNITO_USER_POOL_ID") or "").strip()
    client_id = (current_app.config.get("COGNITO_APP_CLIENT_ID") or "").strip()
    return bool(pool_id and client_id and "XXXXXXXXX" not in pool_id)


def _require_cognito_config() -> str:
    """Ensure Cognito Pool ID and App Client ID are configured in .env before calling AWS."""
    pool_id = current_app.config.get("COGNITO_USER_POOL_ID", "")
    client_id = current_app.config.get("COGNITO_APP_CLIENT_ID", "")
    if not pool_id or not client_id or pool_id.endswith("XXXXXXXXX"):
        raise CognitoAuthError(
            "Amazon Cognito is not configured yet (.env is missing COGNITO_USER_POOL_ID and COGNITO_APP_CLIENT_ID). "
            "Sign in with AWS CLI (`aws login` or `aws configure`) and run infrastructure/provision_aws.py first.",
            code="CognitoNotConfigured",
        )
    return client_id


def _secret_hash(username: str) -> str | None:
    """Compute Cognito SECRET_HASH if an app client secret is configured."""
    client_secret = current_app.config.get("COGNITO_APP_CLIENT_SECRET")
    if not client_secret:
        return None
    client_id = current_app.config["COGNITO_APP_CLIENT_ID"]
    message = (username + client_id).encode("utf-8")
    digest = hmac.new(client_secret.encode("utf-8"), message, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def _friendly_error(exc: ClientError) -> CognitoAuthError:
    code = exc.response["Error"].get("Code", "ClientError")
    msg = exc.response["Error"].get("Message", "Authentication error occurred.")
    mapping = {
        "UsernameExistsException": "An account with this email already exists.",
        "InvalidPasswordException": "Password does not meet security requirements (min 8 chars, uppercase, lowercase, number, symbol).",
        "CodeMismatchException": "The verification code you entered is invalid.",
        "ExpiredCodeException": "The verification code has expired. Please request a new one.",
        "UserNotConfirmedException": "Your email is not verified yet. Please verify your email first.",
        "NotAuthorizedException": "Invalid email or password.",
        "UserNotFoundException": "No account found with that email address.",
        "LimitExceededException": "Too many attempts. Please wait a few minutes and try again.",
    }
    return CognitoAuthError(mapping.get(code, msg), code=code)


def register_user(name: str, email: str, password: str) -> dict:
    """Register a new user in Amazon Cognito User Pool."""
    client_id = _require_cognito_config()
    client = get_cognito_client()
    email_clean = email.strip().lower()
    kwargs = {
        "ClientId": client_id,
        "Username": email_clean,
        "Password": password,
        "UserAttributes": [
            {"Name": "email", "Value": email_clean},
            {"Name": "name", "Value": name.strip()},
        ],
    }
    sec_hash = _secret_hash(email_clean)
    if sec_hash:
        kwargs["SecretHash"] = sec_hash
    try:
        resp = client.sign_up(**kwargs)
        return {
            "user_sub": resp.get("UserSub", ""),
            "user_confirmed": resp.get("UserConfirmed", False),
        }
    except ClientError as exc:
        raise _friendly_error(exc) from exc
    except BotoCoreError as exc:
        raise CognitoAuthError(f"AWS Cognito connection error: {exc}") from exc


def confirm_registration(email: str, code: str) -> None:
    """Confirm user registration with the email verification code."""
    client_id = _require_cognito_config()
    client = get_cognito_client()
    email_clean = email.strip().lower()
    kwargs = {
        "ClientId": client_id,
        "Username": email_clean,
        "ConfirmationCode": code.strip(),
    }
    sec_hash = _secret_hash(email_clean)
    if sec_hash:
        kwargs["SecretHash"] = sec_hash
    try:
        client.confirm_sign_up(**kwargs)
    except ClientError as exc:
        raise _friendly_error(exc) from exc


def resend_confirmation_code(email: str) -> None:
    """Resend email verification code to the user."""
    client_id = _require_cognito_config()
    client = get_cognito_client()
    email_clean = email.strip().lower()
    kwargs = {
        "ClientId": client_id,
        "Username": email_clean,
    }
    sec_hash = _secret_hash(email_clean)
    if sec_hash:
        kwargs["SecretHash"] = sec_hash
    try:
        client.resend_confirmation_code(**kwargs)
    except ClientError as exc:
        raise _friendly_error(exc) from exc


def authenticate_user(email: str, password: str) -> dict:
    """Authenticate user via Cognito USER_PASSWORD_AUTH and return tokens."""
    client_id = _require_cognito_config()
    client = get_cognito_client()
    email_clean = email.strip().lower()
    auth_params = {"USERNAME": email_clean, "PASSWORD": password}
    sec_hash = _secret_hash(email_clean)
    if sec_hash:
        auth_params["SECRET_HASH"] = sec_hash
    try:
        resp = client.initiate_auth(
            ClientId=client_id,
            AuthFlow="USER_PASSWORD_AUTH",
            AuthParameters=auth_params,
        )
        result = resp.get("AuthenticationResult", {})
        if not result.get("IdToken") or not result.get("AccessToken"):
            raise CognitoAuthError("Incomplete authentication response from Cognito.")
        return result
    except ClientError as exc:
        raise _friendly_error(exc) from exc
    except BotoCoreError as exc:
        raise CognitoAuthError(f"AWS Cognito connection error: {exc}") from exc


def refresh_tokens(refresh_token: str, username_or_sub: str = "") -> dict:
    """Refresh Cognito ID and Access tokens using a refresh token."""
    client = get_cognito_client()
    auth_params = {"REFRESH_TOKEN": refresh_token}
    sec_hash = _secret_hash(username_or_sub) if username_or_sub else None
    if sec_hash:
        auth_params["SECRET_HASH"] = sec_hash
    try:
        resp = client.initiate_auth(
            ClientId=current_app.config["COGNITO_APP_CLIENT_ID"],
            AuthFlow="REFRESH_TOKEN_AUTH",
            AuthParameters=auth_params,
        )
        return resp.get("AuthenticationResult", {})
    except ClientError as exc:
        raise _friendly_error(exc) from exc


def initiate_forgot_password(email: str) -> None:
    """Trigger Cognito forgot-password verification email."""
    client_id = _require_cognito_config()
    client = get_cognito_client()
    email_clean = email.strip().lower()
    kwargs = {
        "ClientId": client_id,
        "Username": email_clean,
    }
    sec_hash = _secret_hash(email_clean)
    if sec_hash:
        kwargs["SecretHash"] = sec_hash
    try:
        client.forgot_password(**kwargs)
    except ClientError as exc:
        raise _friendly_error(exc) from exc


def confirm_forgot_password(email: str, code: str, new_password: str) -> None:
    """Complete password reset using the verification code from Cognito."""
    client_id = _require_cognito_config()
    client = get_cognito_client()
    email_clean = email.strip().lower()
    kwargs = {
        "ClientId": client_id,
        "Username": email_clean,
        "ConfirmationCode": code.strip(),
        "Password": new_password,
    }
    sec_hash = _secret_hash(email_clean)
    if sec_hash:
        kwargs["SecretHash"] = sec_hash
    try:
        client.confirm_forgot_password(**kwargs)
    except ClientError as exc:
        raise _friendly_error(exc) from exc


def change_user_password(access_token: str, previous_password: str, proposed_password: str) -> None:
    """Change the signed-in user's password via Cognito."""
    client = get_cognito_client()
    try:
        client.change_password(
            PreviousPassword=previous_password,
            ProposedPassword=proposed_password,
            AccessToken=access_token,
        )
    except ClientError as exc:
        raise _friendly_error(exc) from exc


def sign_out_user(access_token: str) -> None:
    """Sign the user out globally across Cognito sessions."""
    if not access_token:
        return
    client = get_cognito_client()
    try:
        client.global_sign_out(AccessToken=access_token)
    except (ClientError, BotoCoreError):
        pass
