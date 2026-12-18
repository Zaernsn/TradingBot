"""Linking external sign-in identities (Google, Apple) to local users."""
import secrets

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.user import OAuthAccount, User
from app.services.auth_service import create_user


class OAuthError(Exception):
    """A sign-in failure whose message is safe to show the user."""


def user_for_profile(db: Session, provider: str, profile: dict) -> User:
    """Find, link or create the user for a verified external identity."""
    subject = str(profile.get("sub") or "")
    email = str(profile.get("email") or "").strip().lower()
    if not subject:
        raise OAuthError("The sign-in provider did not return an account id.")
    link = db.query(OAuthAccount).filter(OAuthAccount.provider == provider, OAuthAccount.subject == subject).first()
    if link:
        user = db.get(User, link.user_id)
    else:
        if not email or profile.get("email_verified") not in (True, "true"):
            raise OAuthError("Your account has no verified email address.")
        user = db.query(User).filter(func.lower(User.email) == email).first()
        if user is None:
            # Random password: the account signs in through the provider until the
            # owner sets a password with "Forgot password?".
            user = create_user(db, email, secrets.token_urlsafe(48))
        db.add(OAuthAccount(provider=provider, subject=subject, user_id=user.id, email=email))
        db.commit()
    if user is None or not user.is_active:
        raise OAuthError("This account is disabled.")
    return user
