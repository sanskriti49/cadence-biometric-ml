"""DPoP proof-of-possession for Cadence access tokens (after RFC 9449).

Every access token is bound at sign-in to the public key of an ECDSA P-256
key pair that the browser generated and cannot export. The token carries the
key's RFC 7638 thumbprint as ``cnf.jkt``. Each authenticated request must
then carry a fresh *DPoP proof*: a JWS signed by that private key over the
request method, the request URL, a server-issued nonce and the hash of the
access token. A token copied out of the browser is useless without the key.

This module is framework-agnostic. It only parses and verifies proofs; the
FastAPI wiring (which status code, which repository records replay) lives in
``backend.app.auth.dependencies``.

Cryptography is delegated to PyJWT (JWS ES256 verification) and
``cryptography`` (P-256 point validation). Nothing here implements a
primitive. Inputs are length-bounded before any parsing, the algorithm
allowlist is exactly ``ES256``, and every failure raises; there is no
"accept with warning" path.

Freshness
---------
Proofs must carry a server-issued ``nonce`` (RFC 9449 section 8). A nonce is
``base64url(issued_at || HMAC-SHA256(k, issued_at)[:16])`` with ``k`` derived
from the JWT secret, so it is stateless, works across workers, and does not
depend on the client's clock. A proof is accepted only while its nonce is at
most :data:`NONCE_TTL_SECONDS` old, so the replay cache needs to remember a
proof only until that nonce expires (plus a margin for clock differences
between the API and PostgreSQL). ``iat`` is still checked, within
:data:`IAT_SKEW_SECONDS` either way, as a sanity bound.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import struct
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import ec

ALGORITHM = "ES256"
PROOF_TYPE = "dpop+jwt"
NONCE_TTL_SECONDS = 300
NONCE_FUTURE_SKEW_SECONDS = 5
IAT_SKEW_SECONDS = 300
REPLAY_MARGIN_SECONDS = 60

MAX_PROOF_LENGTH = 2048
MAX_TOKEN_LENGTH = 4096
MAX_URI_LENGTH = 1024
MAX_NONCE_LENGTH = 64

JKT_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
JTI_PATTERN = re.compile(r"[A-Za-z0-9._~-]{16,128}")
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_BASE64URL = re.compile(r"[A-Za-z0-9_-]*")
_HEADER_MEMBERS = frozenset({"typ", "alg", "jwk"})
_JWK_MEMBERS = frozenset({"kty", "crv", "x", "y"})
_NONCE_CONTEXT = b"cadence/dpop-nonce/v1"
_JWS = jwt.PyJWS(algorithms=[ALGORITHM])


class DPoPProofError(Exception):
    """The proof is missing, malformed, mis-signed, stale, replayed or for another request."""


class DPoPNonceError(DPoPProofError):
    """The proof is otherwise valid but lacks a current server nonce (``use_dpop_nonce``)."""


@dataclass(frozen=True)
class VerifiedProof:
    """A proof whose signature and claims checked out. ``replay_key`` still has to be claimed."""

    jkt: str
    replay_key: bytes
    replay_until: int


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: Any) -> bytes:
    """Strict, canonical base64url (no padding, no alternative encodings of the same bytes)."""
    if not isinstance(value, str) or not _BASE64URL.fullmatch(value) or len(value) % 4 == 1:
        raise ValueError("not base64url")
    data = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if b64url(data) != value:
        raise ValueError("non-canonical base64url")
    return data


def access_token_hash(token: str) -> str:
    """The ``ath`` value: base64url(SHA-256(ASCII access token))."""
    return b64url(hashlib.sha256(token.encode("ascii")).digest())


def jwk_thumbprint(jwk: Dict[str, str]) -> str:
    """RFC 7638 SHA-256 thumbprint of an EC public JWK (required members, lexicographic order)."""
    canonical = json.dumps({name: jwk[name] for name in ("crv", "kty", "x", "y")},
                           separators=(",", ":"), sort_keys=True)
    return b64url(hashlib.sha256(canonical.encode("ascii")).digest())


def public_key_from_jwk(jwk: Any) -> ec.EllipticCurvePublicKey:
    """Load a P-256 public JWK. Private members, other curves and off-curve points are rejected."""
    if not isinstance(jwk, dict) or set(jwk) != _JWK_MEMBERS:
        raise DPoPProofError("jwk must contain exactly kty, crv, x and y")
    if jwk["kty"] != "EC" or jwk["crv"] != "P-256":
        raise DPoPProofError("jwk must be an EC P-256 key")
    try:
        x, y = b64url_decode(jwk["x"]), b64url_decode(jwk["y"])
        if len(x) != 32 or len(y) != 32:
            raise ValueError("coordinate length")
        return ec.EllipticCurvePublicNumbers(
            int.from_bytes(x, "big"), int.from_bytes(y, "big"), ec.SECP256R1()).public_key()
    except ValueError:
        raise DPoPProofError("jwk is not a valid P-256 point") from None


def normalize_uri(value: Any) -> str:
    """``scheme://host[:port]/path`` with case, default port, query and fragment normalized away."""
    if not isinstance(value, str) or not value or len(value) > MAX_URI_LENGTH:
        raise DPoPProofError("htu is missing or too long")
    try:
        parts = urlsplit(value)
        scheme, host, port = parts.scheme.lower(), parts.hostname, parts.port
    except ValueError:
        raise DPoPProofError("htu is not a URI") from None
    if scheme not in ("http", "https") or not host or parts.username is not None or parts.password is not None:
        raise DPoPProofError("htu must be an absolute http(s) URI")
    host = f"[{host}]" if ":" in host else host.lower()
    netloc = host if port in (None, {"http": 80, "https": 443}[scheme]) else f"{host}:{port}"
    return f"{scheme}://{netloc}{parts.path or '/'}"


class NonceIssuer:
    """Stateless, HMAC-authenticated server nonces (RFC 9449 section 8)."""

    def __init__(self, secret: str) -> None:
        if not isinstance(secret, str) or not secret:
            raise ValueError("a secret is required to issue DPoP nonces")
        self._key = hmac.new(secret.encode("utf-8"), _NONCE_CONTEXT, hashlib.sha256).digest()

    def _mac(self, stamp: bytes) -> bytes:
        return hmac.new(self._key, stamp, hashlib.sha256).digest()[:16]

    def issue(self, now: Optional[float] = None) -> str:
        stamp = struct.pack(">Q", int(time.time() if now is None else now))
        return b64url(stamp + self._mac(stamp))

    def expiry(self, nonce: Any, now: int) -> Optional[int]:
        """Epoch second at which ``nonce`` stops being accepted, or ``None`` if it is not current."""
        if not isinstance(nonce, str) or len(nonce) > MAX_NONCE_LENGTH:
            return None
        try:
            raw = b64url_decode(nonce)
        except ValueError:
            return None
        if len(raw) != 24 or not hmac.compare_digest(raw[8:], self._mac(raw[:8])):
            return None
        issued, = struct.unpack(">Q", raw[:8])
        if issued > now + NONCE_FUTURE_SKEW_SECONDS or now - issued > NONCE_TTL_SECONDS:
            return None
        return issued + NONCE_TTL_SECONDS


def _reject_duplicates(pairs):
    claims = {}
    for name, value in pairs:
        if name in claims:
            raise ValueError("duplicate member")
        claims[name] = value
    return claims


def _claims(payload: bytes) -> Dict[str, Any]:
    try:
        claims = json.loads(payload.decode("utf-8"), object_pairs_hook=_reject_duplicates)
    except (UnicodeDecodeError, ValueError):
        raise DPoPProofError("proof payload is not a JSON object") from None
    if not isinstance(claims, dict):
        raise DPoPProofError("proof payload is not a JSON object")
    return claims


def verify_proof(proof: Any, *, method: str, url: str, nonces: NonceIssuer,
                 access_token: Optional[str] = None, now: Optional[int] = None) -> VerifiedProof:
    """Verify one DPoP proof for one request (RFC 9449 section 4.3).

    ``url`` is the server's own view of the target URI, built from configuration,
    never from forwarded headers. ``access_token`` is given for resource requests
    (the proof must then carry its ``ath``) and omitted at sign-in (the proof must
    then carry no ``ath``). Raises :class:`DPoPNonceError` when only the nonce is
    missing or stale, so the caller can answer ``use_dpop_nonce``.
    """
    now = int(time.time()) if now is None else int(now)
    if not isinstance(proof, str) or not 0 < len(proof) <= MAX_PROOF_LENGTH or not TOKEN_PATTERN.fullmatch(proof):
        raise DPoPProofError("proof is not a compact JWS")
    try:
        header = jwt.get_unverified_header(proof)
    except jwt.exceptions.PyJWTError:
        raise DPoPProofError("proof header is not valid JSON") from None
    if set(header) != _HEADER_MEMBERS or header["typ"] != PROOF_TYPE or header["alg"] != ALGORITHM:
        raise DPoPProofError("proof header must be exactly typ=dpop+jwt, alg=ES256 and jwk")
    key = public_key_from_jwk(header["jwk"])
    try:
        payload = _JWS.decode_complete(proof, key=key, algorithms=[ALGORITHM])["payload"]
    except (jwt.exceptions.PyJWTError, ValueError, TypeError):
        raise DPoPProofError("proof signature is invalid") from None
    claims = _claims(payload)

    jti = claims.get("jti")
    if not isinstance(jti, str) or not JTI_PATTERN.fullmatch(jti):
        raise DPoPProofError("jti is missing or malformed")
    if claims.get("htm") != method:
        raise DPoPProofError("htm does not match the request method")
    if normalize_uri(claims.get("htu")) != normalize_uri(url):
        raise DPoPProofError("htu does not match the request URI")
    issued = claims.get("iat")
    if not isinstance(issued, int) or isinstance(issued, bool) or abs(now - issued) > IAT_SKEW_SECONDS:
        raise DPoPProofError("iat is missing or outside the accepted window")
    ath = claims.get("ath")
    if access_token is None:
        if ath is not None:
            raise DPoPProofError("ath is not expected here")
    elif not isinstance(ath, str) or not hmac.compare_digest(ath, access_token_hash(access_token)):
        raise DPoPProofError("ath does not match the access token")
    expires = nonces.expiry(claims.get("nonce"), now)
    if expires is None:
        raise DPoPNonceError("a current server nonce is required")

    jkt = jwk_thumbprint(header["jwk"])
    replay_key = hashlib.sha256(f"{jkt}.{jti}".encode("ascii")).digest()
    return VerifiedProof(jkt=jkt, replay_key=replay_key, replay_until=expires + REPLAY_MARGIN_SECONDS)


__all__ = [
    "ALGORITHM", "DPoPNonceError", "DPoPProofError", "IAT_SKEW_SECONDS", "JKT_PATTERN", "MAX_TOKEN_LENGTH",
    "NONCE_TTL_SECONDS", "NonceIssuer", "PROOF_TYPE", "TOKEN_PATTERN", "VerifiedProof", "access_token_hash",
    "b64url", "jwk_thumbprint", "normalize_uri", "public_key_from_jwk", "verify_proof",
]
