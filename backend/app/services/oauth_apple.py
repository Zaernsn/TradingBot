"""Sign in with Apple (web, authorization-code flow).

Apple posts the result back to us (response_mode=form_post), so the state
cookie must be SameSite=None and Secure: Apple only accepts HTTPS redirect URIs
on a real domain anyway. The client secret is a short-lived ES256 JWT signed
with the .p8 key from the Apple Developer account. The returned id_token is
verified against Apple's published keys and must carry our nonce.
"""
import hashlib
import secrets
import time
from datetime import timedelta
from typing import Optional
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException
import jwt
from jwt import PyJWTError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import create_access_token, decode_token
from app.models.user import User
from app.services.oauth_accounts import OAuthError, user_for_profile

PROVIDER = "apple"
ISSUER = "https://appleid.apple.com"
AUTHORIZE_URL = f"{ISSUER}/auth/authorize"
TOKEN_URL = f"{ISSUER}/auth/token"
KEYS_URL = f"{ISSUER}/auth/keys"
STATE_COOKIE = "oauth_apple"
STATE_TTL = timedelta(minutes=10)


def enabled() -> bool:
    return bool(settings.APPLE_CLIENT_ID and settings.APPLE_TEAM_ID and settings.APPLE_KEY_ID and settings.APPLE_PRIVATE_KEY)


def redirect_uri() -> str:
    return settings.APPLE_REDIRECT_URI or f"{settings.APP_PUBLIC_URL.rstrip('/')}/api/v1/auth/oauth/apple/callback"


def _nonce_hash(nonce: str) -> str:
    return hashlib.sha256(nonce.encode("ascii")).hexdigest()


def client_secret(now: Optional[int] = None) -> str:
    now = int(now or time.time())
    key = settings.APPLE_PRIVATE_KEY.replace("\\n", "\n")
    return jwt.encode(
        {"iss": settings.APPLE_TEAM_ID, "iat": now, "exp": now + 300, "aud": ISSUER, "sub": settings.APPLE_CLIENT_ID},
        key, algorithm="ES256", headers={"kid": settings.APPLE_KEY_ID},
    )


def begin() -> tuple[str, str]:
    """Return (Apple authorize URL, signed cookie value)."""
    if not enabled():
        raise HTTPException(status_code=404, detail="Sign in with Apple is not configured")
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    cookie = create_access_token({"typ": "oauth_state", "prv": PROVIDER, "st": state, "nc": nonce}, expires_delta=STATE_TTL)
    query = urlencode({
        "client_id": settings.APPLE_CLIENT_ID,
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "response_mode": "form_post",
        "scope": "name email",
        "state": state,
        "nonce": _nonce_hash(nonce),
    })
    return f"{AUTHORIZE_URL}?{query}", cookie


def _nonce_for(state: Optional[str], cookie: Optional[str]) -> str:
    payload = decode_token(cookie) if cookie else None
    if not payload or payload.get("typ") != "oauth_state" or payload.get("prv") != PROVIDER:
        raise OAuthError("Sign-in session expired. Please try again.")
    if not state or not secrets.compare_digest(str(payload.get("st", "")), state):
        raise OAuthError("Sign-in could not be verified. Please try again.")
    return str(payload["nc"])


def verify_id_token(id_token: str, keys: dict, nonce: str) -> dict:
    try:
        kid = jwt.get_unverified_header(id_token).get("kid")
        key = next((k for k in jwt.PyJWKSet.from_dict(keys).keys if k.key_id == kid), None)
        if key is None:
            raise OAuthError("Apple's sign-in response could not be verified. Please try again.")
        claims = jwt.decode(id_token, key, algorithms=["RS256"], audience=settings.APPLE_CLIENT_ID, issuer=ISSUER)
    except PyJWTError:
        raise OAuthError("Apple's sign-in response could not be verified. Please try again.")
    if not secrets.compare_digest(str(claims.get("nonce", "")), _nonce_hash(nonce)):
        raise OAuthError("Apple's sign-in response could not be verified. Please try again.")
    return claims


def fetch_profile(code: str, nonce: str) -> dict:
    """Exchange the code at Apple and return the verified id_token claims."""
    try:
        with httpx.Client(timeout=10) as client:
            token = client.post(TOKEN_URL, data={
                "client_id": settings.APPLE_CLIENT_ID,
                "client_secret": client_secret(),
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri(),
            })
            if token.status_code != 200 or "id_token" not in token.json():
                raise OAuthError("Apple rejected the sign-in. Please try again.")
            keys = client.get(KEYS_URL)
            if keys.status_code != 200:
                raise OAuthError("Apple could not be reached. Please try again.")
            return verify_id_token(token.json()["id_token"], keys.json(), nonce)
    except httpx.HTTPError:
        raise OAuthError("Apple could not be reached. Please try again.")


def complete(db: Session, code: Optional[str], state: Optional[str], cookie: Optional[str], error: Optional[str]) -> User:
    if not enabled():
        raise OAuthError("Sign in with Apple is not configured.")
    if error:
        raise OAuthError("Sign in with Apple was cancelled." if error == "user_cancelled_authorize" else "Sign in with Apple failed. Please try again.")
    nonce = _nonce_for(state, cookie)
    if not code:
        raise OAuthError("Apple did not return a sign-in code.")
    return user_for_profile(db, PROVIDER, fetch_profile(code, nonce))
