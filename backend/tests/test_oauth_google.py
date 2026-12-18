"""Google OAuth sign-in: state/PKCE handling, account creation and linking."""
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.db.base import Base
from app.db.session import get_db
from app.main import create_application
from app.models.user import OAuthAccount, User
from app.services import oauth_google

engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "client-id.apps.googleusercontent.com")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "client-secret")
    monkeypatch.setattr(settings, "GOOGLE_REDIRECT_URI", "")
    monkeypatch.setattr(settings, "APP_PUBLIC_URL", "http://localhost:3000")
    profile = {"sub": "google-123", "email": "Trader@Example.com", "email_verified": True}
    calls = []

    def fake_fetch(code, verifier):
        calls.append((code, verifier))
        return dict(profile)

    monkeypatch.setattr(oauth_google, "fetch_profile", fake_fetch)
    return {"profile": profile, "calls": calls}


@pytest.fixture
def client():
    Base.metadata.create_all(bind=engine)
    app = create_application()
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, follow_redirects=False) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def start(client):
    res = client.get("/api/v1/auth/oauth/google/start")
    assert res.status_code == 302
    return parse_qs(urlparse(res.headers["location"]).query)


def finish(client, state, code="auth-code"):
    return client.get("/api/v1/auth/oauth/google/callback", params={"code": code, "state": state})


def token_from(res):
    location = res.headers["location"]
    assert location.startswith("http://localhost:3000/oauth/callback#token="), location
    return location.split("#token=", 1)[1]


def test_providers_empty_when_not_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "")
    assert client.get("/api/v1/auth/oauth/providers").json() == {"providers": []}
    assert client.get("/api/v1/auth/oauth/google/start").status_code == 404


def test_start_redirects_to_google_with_pkce(client, google):
    assert client.get("/api/v1/auth/oauth/providers").json() == {"providers": ["google"]}
    res = client.get("/api/v1/auth/oauth/google/start")
    location = urlparse(res.headers["location"])
    query = parse_qs(location.query)
    assert location.netloc == "accounts.google.com"
    assert query["client_id"] == ["client-id.apps.googleusercontent.com"]
    assert query["redirect_uri"] == ["http://localhost:3000/api/v1/auth/oauth/google/callback"]
    assert query["code_challenge_method"] == ["S256"]
    assert "openid" in query["scope"][0] and "email" in query["scope"][0]
    cookie = res.headers["set-cookie"]
    assert "oauth_google=" in cookie and "HttpOnly" in cookie and "Path=/api/v1/auth/oauth" in cookie


def test_callback_creates_user_and_signs_in(client, google):
    state = start(client)["state"][0]
    res = finish(client, state)
    token = token_from(res)
    me = client.get("/api/v1/portfolio/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200, me.text
    db = TestingSessionLocal()
    user = db.query(User).one()
    assert user.email == "trader@example.com"
    assert db.query(OAuthAccount).one().subject == "google-123"
    db.close()
    code, verifier = google["calls"][0]
    assert code == "auth-code" and len(verifier) >= 43


def test_second_sign_in_reuses_account(client, google):
    token_from(finish(client, start(client)["state"][0]))
    token_from(finish(client, start(client)["state"][0]))
    db = TestingSessionLocal()
    assert db.query(User).count() == 1 and db.query(OAuthAccount).count() == 1
    db.close()


def test_links_existing_password_account_and_keeps_password(client, google):
    client.post("/api/v1/auth/register", json={"email": "trader@example.com", "password": "secret-password"})
    token_from(finish(client, start(client)["state"][0]))
    db = TestingSessionLocal()
    assert db.query(User).count() == 1
    assert db.query(OAuthAccount).one().user_id == db.query(User).one().id
    db.close()
    res = client.post("/api/v1/auth/login", json={"email": "trader@example.com", "password": "secret-password"})
    assert res.status_code == 200


def test_rejects_unverified_email(client, google):
    google["profile"]["email_verified"] = False
    res = finish(client, start(client)["state"][0])
    assert "/login?oauth_error=" in res.headers["location"]
    db = TestingSessionLocal()
    assert db.query(User).count() == 0
    db.close()


def test_rejects_wrong_state(client, google):
    start(client)
    res = finish(client, "attacker-state")
    assert "/login?oauth_error=" in res.headers["location"]
    assert google["calls"] == []


def test_rejects_callback_without_start_cookie(client, google):
    state = start(client)["state"][0]
    client.cookies.clear()
    res = finish(client, state)
    assert "/login?oauth_error=" in res.headers["location"]
    assert google["calls"] == []


def test_state_cookie_is_not_an_access_token(client, google):
    client.get("/api/v1/auth/oauth/google/start")
    cookie = client.cookies.get("oauth_google")
    res = client.get("/api/v1/portfolio/me", headers={"Authorization": f"Bearer {cookie}"})
    assert res.status_code == 401


def test_user_cancel_redirects_with_message(client, google):
    res = client.get("/api/v1/auth/oauth/google/callback", params={"error": "access_denied"})
    assert "cancelled" in res.headers["location"]


def test_email_match_is_exact_not_a_pattern(client, google):
    client.post("/api/v1/auth/register", json={"email": "axb@example.com", "password": "secret-password"})
    google["profile"]["email"] = "a_b@example.com"
    token_from(finish(client, start(client)["state"][0]))
    db = TestingSessionLocal()
    assert db.query(User).count() == 2
    db.close()
