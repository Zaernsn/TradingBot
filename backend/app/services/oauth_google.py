"""Google sign-in (OpenID Connect authorization-code flow with PKCE).

The browser is sent to Google with a random ``state`` and a PKCE challenge.
Both secrets travel back to us only in a short-lived, signed, HttpOnly cookie,
so a callback is accepted only in the browser that started it.
"""
import base64
import hashlib
import secrets
from datetime import timedelta
from typing import Optional
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import create_access_token, decode_token
from app.models.user import User
from app.services.oauth_accounts import OAuthError, user_for_profile

PROVIDER = "google"
AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
STATE_COOKIE = "oauth_google"
STATE_TTL = timedelta(minutes=10)


def enabled() -> bool:
    return bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)


def redirect_uri() -> str:
    return settings.GOOGLE_REDIRECT_URI or f"{settings.APP_PUBLIC_URL.rstrip('/')}/api/v1/auth/oauth/google/callback"


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def begin() -> tuple[str, str]:
    """Return (Google authorize URL, signed cookie value)."""
    if not enabled():
        raise HTTPException(status_code=404, detail="Google sign-in is not configured")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    cookie = create_access_token({"typ": "oauth_state", "prv": PROVIDER, "st": state, "cv": verifier}, expires_delta=STATE_TTL)
    query = urlencode({
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "code_challenge": _challenge(verifier),
        "code_challenge_method": "S256",
        "prompt": "select_account",
    })
    return f"{AUTHORIZE_URL}?{query}", cookie


def _verifier_for(state: Optional[str], cookie: Optional[str]) -> str:
    payload = decode_token(cookie) if cookie else None
    if not payload or payload.get("typ") != "oauth_state" or payload.get("prv") != PROVIDER:
        raise OAuthError("Sign-in session expired. Please try again.")
    if not state or not secrets.compare_digest(str(payload.get("st", "")), state):
        raise OAuthError("Sign-in could not be verified. Please try again.")
    return str(payload["cv"])


def fetch_profile(code: str, verifier: str) -> dict:
    """Exchange the code at Google and return the OpenID userinfo."""
    try:
        with httpx.Client(timeout=10) as client:
            token = client.post(TOKEN_URL, data={
                "code": code,
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "redirect_uri": redirect_uri(),
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            })
            if token.status_code != 200 or "access_token" not in token.json():
                raise OAuthError("Google rejected the sign-in. Please try again.")
            info = client.get(USERINFO_URL, headers={"Authorization": f"Bearer {token.json()['access_token']}"})
            if info.status_code != 200:
                raise OAuthError("Could not read your Google profile. Please try again.")
            return info.json()
    except httpx.HTTPError:
        raise OAuthError("Google could not be reached. Please try again.")


def complete(db: Session, code: Optional[str], state: Optional[str], cookie: Optional[str], error: Optional[str]) -> User:
    if not enabled():
        raise OAuthError("Google sign-in is not configured.")
    if error:
        raise OAuthError("Google sign-in was cancelled." if error == "access_denied" else "Google sign-in failed. Please try again.")
    verifier = _verifier_for(state, cookie)
    if not code:
        raise OAuthError("Google did not return a sign-in code.")
    return user_for_profile(db, PROVIDER, fetch_profile(code, verifier))
