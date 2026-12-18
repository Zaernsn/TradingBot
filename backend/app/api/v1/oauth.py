from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Cookie, Depends, Form
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.services import oauth_apple, oauth_google
from app.services.auth_service import generate_token
from app.services.oauth_accounts import OAuthError

router = APIRouter(prefix="/auth/oauth", tags=["auth"])
COOKIE_PATH = "/api/v1/auth/oauth"


def _frontend(path: str) -> str:
    return settings.APP_PUBLIC_URL.rstrip("/") + path


@router.get("/providers")
def providers():
    return {"providers": [name for name, module in (("google", oauth_google), ("apple", oauth_apple)) if module.enabled()]}


def _signed_in(user) -> RedirectResponse:
    # The token goes in the fragment so it never reaches server or proxy logs.
    return RedirectResponse(_frontend(f"/oauth/callback#token={quote(generate_token(user))}"), status_code=302)


def _failed(exc: OAuthError) -> RedirectResponse:
    return RedirectResponse(_frontend(f"/login?oauth_error={quote(str(exc))}"), status_code=302)


@router.get("/google/start")
def google_start():
    url, cookie = oauth_google.begin()
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(
        oauth_google.STATE_COOKIE, cookie,
        max_age=int(oauth_google.STATE_TTL.total_seconds()), path=COOKIE_PATH,
        httponly=True, samesite="lax", secure=settings.APP_PUBLIC_URL.startswith("https://"),
    )
    return response


@router.get("/google/callback")
def google_callback(
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    oauth_google_cookie: Optional[str] = Cookie(default=None, alias=oauth_google.STATE_COOKIE),
    db: Session = Depends(get_db),
):
    try:
        response = _signed_in(oauth_google.complete(db, code, state, oauth_google_cookie, error))
    except OAuthError as exc:
        response = _failed(exc)
    response.delete_cookie(oauth_google.STATE_COOKIE, path=COOKIE_PATH)
    return response


@router.get("/apple/start")
def apple_start():
    url, cookie = oauth_apple.begin()
    response = RedirectResponse(url, status_code=302)
    # Apple returns with a cross-site POST, which only carries SameSite=None cookies.
    response.set_cookie(
        oauth_apple.STATE_COOKIE, cookie,
        max_age=int(oauth_apple.STATE_TTL.total_seconds()), path=COOKIE_PATH,
        httponly=True, samesite="none", secure=True,
    )
    return response


@router.post("/apple/callback")
def apple_callback(
    code: Optional[str] = Form(default=None),
    state: Optional[str] = Form(default=None),
    error: Optional[str] = Form(default=None),
    oauth_apple_cookie: Optional[str] = Cookie(default=None, alias=oauth_apple.STATE_COOKIE),
    db: Session = Depends(get_db),
):
    try:
        response = _signed_in(oauth_apple.complete(db, code, state, oauth_apple_cookie, error))
    except OAuthError as exc:
        response = _failed(exc)
    # 303 turns Apple's POST into a GET on the frontend.
    response.status_code = 303
    response.delete_cookie(oauth_apple.STATE_COOKIE, path=COOKIE_PATH, secure=True, samesite="none")
    return response
