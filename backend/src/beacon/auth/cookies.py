"""The signed login cookie.

The cookie carries its own expiry and an HMAC signature. Value format:
``<expires>.<nonce>.<signature>``. The nonce names this one login: logout
revokes it on the server (``auth/logins.py``), so a copy of the cookie stops
working too.

The signing key is derived from *both* ``BEACON_SECRET_KEY`` and the password
hash, so changing the password invalidates every existing login for free.
"""

import hmac
import secrets
from dataclasses import dataclass
from hashlib import sha256

from beacon.auth.compare import constant_time_equals

COOKIE_NAME = "beacon_login"


@dataclass(frozen=True)
class Login:
    """A login whose cookie has a valid signature and has not expired."""

    id: str  # the cookie's nonce
    expires_at: int  # Unix seconds


def signing_key(secret_key: str, password_hash: str) -> bytes:
    return hmac.new(secret_key.encode(), f"login|{password_hash}".encode(), sha256).digest()


def _sign(key: bytes, body: str) -> str:
    return hmac.new(key, body.encode(), sha256).hexdigest()


def issue(key: bytes, expires_at: int) -> str:
    body = f"{expires_at}.{secrets.token_hex(8)}"
    return f"{body}.{_sign(key, body)}"


def verify(key: bytes, value: str, now: int) -> Login | None:
    """The login ``value`` stands for, or None. Whether it was revoked is the
    database's to say (``auth/logins.py``)."""
    expires_text, _, rest = value.partition(".")
    nonce, _, signature = rest.partition(".")
    if not (expires_text and nonce and signature):
        return None
    if not constant_time_equals(_sign(key, f"{expires_text}.{nonce}"), signature):
        return None
    try:
        expires_at = int(expires_text)
    except ValueError:
        return None
    return Login(id=nonce, expires_at=expires_at) if expires_at > now else None
