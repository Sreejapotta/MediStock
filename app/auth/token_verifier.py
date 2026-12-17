"""Cryptographic verification of Amazon Cognito JWT ID and Access tokens."""

from functools import lru_cache
import jwt
from jwt import PyJWKClient
from flask import current_app


@lru_cache(maxsize=8)
def _get_jwk_client(jwks_url: str) -> PyJWKClient:
    """Cache JWKS client per Cognito User Pool URL."""
    return PyJWKClient(jwks_url, cache_keys=True, lifespan=3600)


def get_cognito_issuer(region: str, user_pool_id: str) -> str:
    """Build expected Cognito JWT issuer URL."""
    return f"https://cognito-idp.{region}.amazonaws.com/{user_pool_id}"


def verify_cognito_token(token: str, expected_token_use: str = "id") -> dict:
    """Verify Cognito JWT signature, issuer, audience/client_id, expiration, and token_use."""
    if not token:
        raise jwt.InvalidTokenError("Missing token.")

    region = current_app.config["AWS_REGION"]
    user_pool_id = current_app.config["COGNITO_USER_POOL_ID"]
    client_id = current_app.config["COGNITO_APP_CLIENT_ID"]

    if not region or not user_pool_id or not client_id:
        raise jwt.InvalidTokenError("Cognito configuration is incomplete.")

    issuer = get_cognito_issuer(region, user_pool_id)
    jwks_url = f"{issuer}/.well-known/jwks.json"
    jwk_client = _get_jwk_client(jwks_url)
    signing_key = jwk_client.get_signing_key_from_jwt(token)

    decode_options = {"verify_aud": expected_token_use == "id"}
    kwargs = {
        "algorithms": ["RS256"],
        "issuer": issuer,
        "options": decode_options,
    }
    if expected_token_use == "id":
        kwargs["audience"] = client_id

    claims = jwt.decode(token, signing_key.key, **kwargs)

    if claims.get("token_use") != expected_token_use:
        raise jwt.InvalidTokenError(f"Expected token_use={expected_token_use}")

    if expected_token_use == "access" and claims.get("client_id") != client_id:
        raise jwt.InvalidTokenError("Access token client_id mismatch.")

    return claims
