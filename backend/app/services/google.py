"""Sign in with Google: authorization code flow with PKCE, handled entirely by the server.

No Google script runs in the page. Only the ``openid email`` scopes are requested. The email
is used once, to suggest a username, and is not stored.
"""
from __future__ import annotations

from base64 import urlsafe_b64encode
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
import logging
import re
from urllib.parse import urlencode

import httpx
import jwt

from backend.app.errors import AppError

logger = logging.getLogger(__name__)

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
CALLBACK_PATH = "/login/google"


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str
    suggested_username: str


def suggest_username(email) -> str:
    local = re.sub(r"[^A-Za-z0-9._-]+", "-", str(email or "").partition("@")[0]).strip("._-")[:48]
    return local if len(local) >= 3 else "member"


def authorize_url(client_id: str, origin: str, state: str, nonce: str, verifier: str) -> str:
    challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return AUTHORIZE_URL + "?" + urlencode({
        "client_id": client_id, "redirect_uri": origin + CALLBACK_PATH, "response_type": "code",
        "scope": "openid email", "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account"})


def fetch_identity(client_id: str, client_secret: str, origin: str, code: str, verifier: str, nonce: str) -> GoogleIdentity:
    """Exchange ``code`` and check the ID token's audience, issuer, expiry and nonce.

    The token comes straight from Google over TLS, so its signature needs no separate check
    (OpenID Connect Core, section 3.1.3.7).
    """
    try:
        response = httpx.post(TOKEN_URL, timeout=8, data={
            "client_id": client_id, "client_secret": client_secret, "code": code, "code_verifier": verifier,
            "grant_type": "authorization_code", "redirect_uri": origin + CALLBACK_PATH})
    except httpx.HTTPError as exc:
        logger.warning("google_exchange_failed error_type=%s", type(exc).__name__)
        raise AppError("google_unavailable", "Google could not be reached. Try again in a moment.", 503) from None
    if response.status_code != 200:
        logger.warning("google_exchange_failed status=%s", response.status_code)
        raise AppError("google_sign_in_failed", "Google sign-in did not finish. Please try again.", 403)
    try:
        claims = jwt.decode(response.json()["id_token"], algorithms=["RS256"], audience=client_id, leeway=30, options={
            "verify_signature": False, "verify_aud": True, "verify_exp": True, "verify_iat": True,
            "require": ["aud", "exp", "iss", "sub"]})
        subject = claims["sub"]
        if claims["iss"] not in ISSUERS or not isinstance(subject, str) or not subject:
            raise ValueError("unexpected issuer or subject")
        if not compare_digest(str(claims.get("nonce", "")), nonce):
            raise ValueError("nonce mismatch")
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError) as exc:
        logger.warning("google_identity_rejected error_type=%s", type(exc).__name__)
        raise AppError("google_sign_in_failed", "Google sign-in did not finish. Please try again.", 403) from None
    return GoogleIdentity(subject, suggest_username(claims.get("email")))
