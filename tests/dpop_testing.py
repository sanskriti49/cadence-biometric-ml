"""Test-only DPoP client: a P-256 key that signs RFC 9449 proofs, and an ``httpx.Auth`` that uses it.

``DPoPAuth`` behaves like the browser client in ``frontend/src/lib/dpop.js``:
every request gets a fresh proof (new ``jti``) for its method and URL, with the
latest server nonce and, when a token is attached, its ``ath``. A
``use_dpop_nonce`` answer is retried once with the nonce from ``DPoP-Nonce``.

It works with FastAPI's ``TestClient`` and with a plain ``httpx.Client``
against a running server (scripts/e2e_*.py).
"""
from __future__ import annotations

import secrets
import time
from typing import Any, Dict, Optional

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec

from backend.app.auth.dpop import access_token_hash, b64url, jwk_thumbprint


class DPoPKey:
    """One client's key pair plus the latest server nonce it has seen."""

    def __init__(self) -> None:
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        numbers = self.private_key.public_key().public_numbers()
        self.jwk = {"kty": "EC", "crv": "P-256", "x": b64url(numbers.x.to_bytes(32, "big")),
                    "y": b64url(numbers.y.to_bytes(32, "big"))}
        self.jkt = jwk_thumbprint(self.jwk)
        self.nonce: Optional[str] = None

    def proof(self, method: str, url: str, token: Optional[str] = None, *, nonce: Any = "current",
              iat: Optional[int] = None, jti: Optional[str] = None, header: Optional[Dict[str, Any]] = None,
              claims: Optional[Dict[str, Any]] = None, drop: tuple = ()) -> str:
        """Sign a proof. Keyword overrides let tests build deliberately broken proofs."""
        payload: Dict[str, Any] = {"jti": jti or secrets.token_urlsafe(16), "htm": method, "htu": url,
                                   "iat": int(time.time()) if iat is None else iat}
        if token is not None:
            payload["ath"] = access_token_hash(token)
        chosen = self.nonce if nonce == "current" else nonce
        if chosen is not None:
            payload["nonce"] = chosen
        payload.update(claims or {})
        for name in drop:
            payload.pop(name, None)
        return jwt.encode(payload, self.private_key, algorithm="ES256",
                          headers={"typ": "dpop+jwt", "jwk": self.jwk, **(header or {})})


def needs_nonce(response: httpx.Response) -> bool:
    return "use_dpop_nonce" in response.headers.get("www-authenticate", "") or (
        response.status_code == 400 and b'"use_dpop_nonce"' in response.content)


class DPoPAuth(httpx.Auth):
    """Sign every request with ``key``; send ``token`` with the DPoP scheme when present."""

    requires_response_body = True

    def __init__(self, key: Optional[DPoPKey] = None, token: Optional[str] = None) -> None:
        self.key = key or DPoPKey()
        self.token = token

    def _sign(self, request: httpx.Request) -> None:
        request.headers["DPoP"] = self.key.proof(request.method, str(request.url), self.token)
        if self.token:
            request.headers["Authorization"] = "DPoP " + self.token

    def auth_flow(self, request: httpx.Request):
        self._sign(request)
        response = yield request
        if needs_nonce(response) and response.headers.get("dpop-nonce"):
            self.key.nonce = response.headers["dpop-nonce"]
            self._sign(request)
            response = yield request
        if response.headers.get("dpop-nonce"):
            self.key.nonce = response.headers["dpop-nonce"]


def sign_in(client: httpx.Client, username: str, password: str, *, path: str = "/api/v1/auth/login",
            key: Optional[DPoPKey] = None) -> DPoPAuth:
    """Log in with a fresh (or given) key; return the key-bound credentials (asserts 200)."""
    auth = DPoPAuth(key)
    response = client.post(path, json={"username": username, "password": password}, auth=auth)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "DPoP"
    auth.token = body["access_token"]
    return auth


__all__ = ["DPoPAuth", "DPoPKey", "needs_nonce", "sign_in"]
