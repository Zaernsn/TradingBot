"""Sign in with Apple: form_post callback, nonce-checked id_token, client secret."""
import time
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from jose import jwk, jwt
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.db.base import Base
from app.db.session import get_db
from app.main import create_application
from app.models.user import OAuthAccount, User
from app.services import oauth_apple
from app.services.oauth_accounts import OAuthError

engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
EC_KEY = ec.generate_private_key(ec.SECP256R1())
RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def pem(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


def apple_keys():
    public = jwk.construct(RSA_KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode(), "RS256").to_dict()
    public.update({"kid": "apple-test", "use": "sig", "alg": "RS256"})
    return {"keys": [public]}


def id_token(nonce, **claims):
    body = {"iss": oauth_apple.ISSUER, "aud": "com.example.bot.web", "sub": "apple-001", "email": "relay@privaterelay.appleid.com",
            "email_verified": "true", "iat": int(time.time()), "exp": int(time.time()) + 600, "nonce": oauth_apple._nonce_hash(nonce)}
    body.update(claims)
    return jwt.encode(body, pem(RSA_KEY), algorithm="RS256", headers={"kid": "apple-test"})


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def apple(monkeypatch):
    monkeypatch.setattr(settings, "APPLE_CLIENT_ID", "com.example.bot.web")
    monkeypatch.setattr(settings, "APPLE_TEAM_ID", "TEAM123456")
    monkeypatch.setattr(settings, "APPLE_KEY_ID", "KEY1234567")
    monkeypatch.setattr(settings, "APPLE_PRIVATE_KEY", pem(EC_KEY).replace("\n", "\\n"))
    monkeypatch.setattr(settings, "APPLE_REDIRECT_URI", "")
    monkeypatch.setattr(settings, "APP_PUBLIC_URL", "https://bot.example.com")
    calls = []

    def fake_fetch(code, nonce):
        calls.append(code)
        return oauth_apple.verify_id_token(id_token(nonce), apple_keys(), nonce)

    monkeypatch.setattr(oauth_apple, "fetch_profile", fake_fetch)
    return calls


@pytest.fixture
def client():
    Base.metadata.create_all(bind=engine)
    app = create_application()
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, base_url="https://testserver", follow_redirects=False) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def start(client):
    res = client.get("/api/v1/auth/oauth/apple/start")
    assert res.status_code == 302
    return res


def test_hidden_when_not_configured(client):
    assert "apple" not in client.get("/api/v1/auth/oauth/providers").json()["providers"]
    assert client.get("/api/v1/auth/oauth/apple/start").status_code == 404


def test_start_uses_form_post_and_cross_site_cookie(client, apple):
    assert "apple" in client.get("/api/v1/auth/oauth/providers").json()["providers"]
    res = start(client)
    location = urlparse(res.headers["location"])
    query = parse_qs(location.query)
    assert location.netloc == "appleid.apple.com"
    assert query["response_mode"] == ["form_post"]
    assert query["redirect_uri"] == ["https://bot.example.com/api/v1/auth/oauth/apple/callback"]
    assert query["nonce"][0] and query["state"][0]
    cookie = res.headers["set-cookie"].lower()
    assert "oauth_apple=" in cookie and "samesite=none" in cookie and "secure" in cookie and "httponly" in cookie


def test_callback_creates_user_and_signs_in(client, apple):
    state = parse_qs(urlparse(start(client).headers["location"]).query)["state"][0]
    res = client.post("/api/v1/auth/oauth/apple/callback", data={"code": "apple-code", "state": state})
    assert res.status_code == 303
    location = res.headers["location"]
    assert location.startswith("https://bot.example.com/oauth/callback#token="), location
    token = location.split("#token=", 1)[1]
    assert client.get("/api/v1/portfolio/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    db = TestingSessionLocal()
    assert db.query(User).one().email == "relay@privaterelay.appleid.com"
    assert db.query(OAuthAccount).one().provider == "apple"
    db.close()


def test_callback_rejects_wrong_state(client, apple):
    start(client)
    res = client.post("/api/v1/auth/oauth/apple/callback", data={"code": "apple-code", "state": "forged"})
    assert "/login?oauth_error=" in res.headers["location"]
    assert apple == []


def test_cancel_shows_message(client, apple):
    res = client.post("/api/v1/auth/oauth/apple/callback", data={"error": "user_cancelled_authorize"})
    assert "cancelled" in res.headers["location"]


def test_id_token_with_wrong_nonce_is_rejected(apple):
    with pytest.raises(OAuthError):
        oauth_apple.verify_id_token(id_token("other-nonce"), apple_keys(), "expected-nonce")


def test_id_token_for_other_app_is_rejected(apple):
    with pytest.raises(OAuthError):
        oauth_apple.verify_id_token(id_token("n", aud="com.someone.else"), apple_keys(), "n")


def test_id_token_with_bad_signature_is_rejected(apple):
    forged = jwt.encode({"iss": oauth_apple.ISSUER, "aud": "com.example.bot.web", "sub": "x", "nonce": oauth_apple._nonce_hash("n"),
                         "exp": int(time.time()) + 600}, pem(rsa.generate_private_key(public_exponent=65537, key_size=2048)),
                        algorithm="RS256", headers={"kid": "apple-test"})
    with pytest.raises(OAuthError):
        oauth_apple.verify_id_token(forged, apple_keys(), "n")


def test_client_secret_is_es256_jwt_for_apple(apple):
    secret = oauth_apple.client_secret()
    assert jwt.get_unverified_header(secret)["kid"] == "KEY1234567"
    public = EC_KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    claims = jwt.decode(secret, public, algorithms=["ES256"], audience=oauth_apple.ISSUER)
    assert claims["iss"] == "TEAM123456" and claims["sub"] == "com.example.bot.web"
