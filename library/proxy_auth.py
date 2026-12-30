"""Trusted-header auth when library runs behind the dashboard nginx."""

import hmac

from flask import current_app, request

from .models import User, db


def is_proxy_mode() -> bool:
    return bool(current_app.config.get("AUTH_PROXY_HEADER"))


def load_user_from_proxy_header() -> User | None:
    """Resolve the user from the trusted proxy header, auto-provisioning on first sight."""
    header = current_app.config.get("AUTH_PROXY_HEADER")
    if not header:
        return None
    username = request.headers.get(header)
    if not username or not from_the_proxy():
        return None
    return get_or_create_proxy_user(username)


def from_the_proxy() -> bool:
    """Whether the request carries INTERNAL_AUTH_SECRET as X-Internal-Auth (never, when unset)."""
    secret = current_app.config.get("INTERNAL_AUTH_SECRET")
    return bool(secret) and hmac.compare_digest(request.headers.get("X-Internal-Auth", "").encode(), secret.encode())


def get_or_create_proxy_user(username: str) -> User:
    user = User.query.filter_by(username=username).first()
    if user is None:
        user = User(username=username, password_hash=None)
        db.session.add(user)
        db.session.commit()
    return user
