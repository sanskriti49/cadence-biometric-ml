"""
Authentication dependencies.

:func:`get_current_user` is the single source of authorization for protected
routes. Every authenticated endpoint (account, notes, behavioral telemetry,
profile management, passkeys, research tools) goes through it. It:

1. reads exactly one ``Authorization: DPoP <JWT>`` header (``Bearer`` is refused);
2. validates the JWT signature, expiration and ``sub``, and requires the
   ``cnf.jkt`` key binding (unbound tokens from before DPoP are refused);
3. verifies exactly one ``DPoP`` proof for this method, this URL and this token,
   signed by the key whose thumbprint is ``cnf.jkt``, with a current server nonce;
4. loads the user, refusing a revoked (signed-out) session;
5. atomically records the proof as used, refusing a replay;
6. returns a hash-free :class:`CurrentUser`.

Every failure is a structured 401 and changes no session state, so a client
sending a bad proof cannot get the legitimate session revoked. Database
failures propagate (503), so validation never completes "open".
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from dataclasses import dataclass
from typing import Optional

from fastapi import Request

from backend.app.auth.dpop import (
    JKT_PATTERN, MAX_TOKEN_LENGTH, TOKEN_PATTERN, DPoPNonceError, DPoPProofError, NonceIssuer, VerifiedProof,
    verify_proof,
)
from backend.app.auth.errors import (
    AuthUnavailableError,
    AuthenticationRequiredError,
    InvalidCredentialsError,
    InvalidDPoPProofError,
    InvalidTokenError,
    UseDPoPNonceError,
)
from backend.app.auth.security import decode_access_token
from backend.app.dependencies import get_settings, get_user_repository

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CurrentUser:
    """Safe authenticated identity (no password hash, no raw data).

    ``session_id`` is a stable per-login id derived ONLY from the validated
    access token itself (a SHA-256 digest). It is never returned by the API and
    never contains behavioural data — it only keys the server-authoritative,
    per-session behavioral verification state. ``jkt`` is the thumbprint of the
    key the session is bound to.
    """

    id: str
    username: str
    session_id: str = ""
    expires_at: int = 0
    issued_at: int = 0
    jkt: str = ""


def _session_id_from_token(raw_token: str) -> str:
    """Derive a stable per-login session id from the validated access token.

    A SHA-256 digest of the raw token bytes: the same token always maps to the
    same session state, and each sign-in (new token, new key binding) maps to a
    new session. The digest is never returned by the API.
    """
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def get_nonce_issuer(request: Request) -> NonceIssuer:
    issuer = getattr(request.app.state, "dpop_nonces", None)
    if isinstance(issuer, NonceIssuer):
        return issuer
    secret = get_settings(request).jwt_secret_key
    if not secret:
        raise AuthUnavailableError()  # fail closed: proofs cannot be checked without a nonce key
    return NonceIssuer(secret)


def request_uri(request: Request) -> str:
    """The target URI as the browser addressed it, without trusting forwarded headers.

    The scheme and authority come from configuration (``BBA_API_ORIGIN``, else
    ``BBA_ORIGIN``). Only test and development deployments without either fall back
    to the Host the request arrived with.
    """
    settings = get_settings(request)
    raw_path = request.scope.get("raw_path")
    path = raw_path.decode("latin-1") if isinstance(raw_path, bytes) and raw_path else request.url.path
    base = settings.public_api_origin
    if not base:
        if settings.environment == "production":
            raise InvalidDPoPProofError()  # unreachable: production settings require an origin
        base = "{}://{}".format(request.url.scheme, request.url.netloc)
    return base + path


def _single_header(request: Request, name: str) -> Optional[str]:
    values = request.headers.getlist(name)
    if len(values) > 1:
        raise InvalidTokenError()
    return values[0] if values else None


def _metrics(request: Request):
    return getattr(request.app.state, "metrics", None)


def require_dpop_proof(request: Request, access_token: Optional[str] = None) -> VerifiedProof:
    """Verify the request's single ``DPoP`` header and burn its ``jti``.

    Without ``access_token`` this is the sign-in (token endpoint) variant, which
    answers 400 as RFC 9449 section 5 does; with one, the resource variant (401).
    """
    status = 401 if access_token is not None else 400
    nonces = get_nonce_issuer(request)
    proof = _single_header(request, "dpop")
    if proof is None:
        m = _metrics(request)
        if m is not None:
            m.record_dpop_failure()
        raise InvalidDPoPProofError(status)
    try:
        verified = verify_proof(proof, method=request.method, url=request_uri(request), nonces=nonces,
                                access_token=access_token)
    except DPoPNonceError:
        raise UseDPoPNonceError(nonces.issue(), status) from None
    except DPoPProofError as exc:
        logger.info("dpop_proof_rejected reason=%s", exc)
        m = _metrics(request)
        if m is not None:
            m.record_dpop_failure()
        raise InvalidDPoPProofError(status) from None
    return verified


def _claim(request: Request, verified: VerifiedProof, status: int) -> None:
    if not get_user_repository(request).claim_dpop_proof(verified.replay_key, verified.replay_until):
        logger.info("dpop_proof_rejected reason=replayed jti")
        m = _metrics(request)
        if m is not None:
            m.record_dpop_failure()
        raise InvalidDPoPProofError(status)


def claim_sign_in_proof(request: Request, verified: VerifiedProof) -> None:
    _claim(request, verified, 400)


def _access_token(request: Request) -> str:
    authorization = _single_header(request, "authorization")
    if authorization is None:
        raise AuthenticationRequiredError()
    scheme, _, token = authorization.partition(" ")
    token = token.strip()
    # A DPoP-bound token presented as a bearer token MUST be refused (RFC 9449 section 7.2).
    if scheme.lower() != "dpop" or not token or len(token) > MAX_TOKEN_LENGTH or not TOKEN_PATTERN.fullmatch(token):
        raise InvalidTokenError()
    return token


def get_current_user(request: Request) -> CurrentUser:
    """Resolve the authenticated, key-bound user or raise a structured 401."""
    metrics = _metrics(request)
    try:
        token = _access_token(request)
        try:
            claims = decode_access_token(get_settings(request), token)
        except InvalidCredentialsError:
            raise InvalidTokenError() from None
        confirmation = claims.get("cnf")
        bound = confirmation.get("jkt") if isinstance(confirmation, dict) else None
        if not isinstance(bound, str) or not JKT_PATTERN.fullmatch(bound):
            raise InvalidTokenError()  # issued before DPoP: never usable as a bearer token
        verified = require_dpop_proof(request, token)
        if not hmac.compare_digest(verified.jkt, bound):
            logger.info("dpop_proof_rejected reason=key not bound to token")
            if metrics is not None:
                metrics.record_dpop_failure()
            raise InvalidDPoPProofError()

        session_id = _session_id_from_token(token)
        repository = get_user_repository(request)
        combined = getattr(repository, "get_session_user_and_claim_dpop", None)
        if callable(combined):
            user, claimed = combined(claims["sub"], session_id, verified.replay_key, verified.replay_until)
            if user is None:
                raise InvalidTokenError()
            if not claimed:
                logger.info("dpop_proof_rejected reason=replayed jti")
                if metrics is not None:
                    metrics.record_dpop_failure()
                raise InvalidDPoPProofError(401)
        else:
            user = repository.get_session_user(claims["sub"], session_id)
            if user is None:
                # Unknown subject or a signed-out session.
                raise InvalidTokenError()
            _claim(request, verified, 401)
    except (AuthenticationRequiredError, InvalidTokenError, InvalidDPoPProofError):
        if metrics is not None:
            metrics.record_auth_failure()
        raise

    return CurrentUser(
        id=user.id,
        username=user.username,
        session_id=session_id,
        expires_at=int(claims["exp"]),
        issued_at=int(claims["iat"]),
        jkt=bound,
    )


__all__ = ["CurrentUser", "claim_sign_in_proof", "get_current_user", "get_nonce_issuer", "request_uri",
           "require_dpop_proof"]
