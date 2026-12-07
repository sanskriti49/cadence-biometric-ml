"""
Phase 11 — structured authentication/authorization errors.

All errors are :class:`~backend.app.errors.AppError` subclasses, so the
centralized FastAPI handler renders them as the standard envelope:

    {"error": {"code": "...", "message": "..."}}

Every message is deliberately generic and static. In particular the login
failure is identical for "unknown username" and "wrong password" so the API
never reveals whether an account exists. No SQL, connection strings,
credentials, password hashes, JWT secrets, stack traces or internal database
details ever appear here.
"""

from __future__ import annotations

from backend.app.errors import AppError

# RFC 9449 section 7.1: resource responses advertise the DPoP scheme and the accepted algorithm.
DPOP_CHALLENGE = 'DPoP algs="ES256"'


def dpop_challenge(error: str = "") -> dict:
    return {"WWW-Authenticate": DPOP_CHALLENGE + (f', error="{error}"' if error else "")}


class AuthenticationRequiredError(AppError):
    """No ``Authorization: DPoP`` credentials were supplied."""

    def __init__(self, message: str = "Authentication is required.") -> None:
        super().__init__(code="authentication_required", message=message, status_code=401,
                         headers=dpop_challenge())


class InvalidTokenError(AppError):
    """The access token is not a DPoP-bound token presented with the DPoP scheme.

    Covers ``Authorization: Bearer``, unbound legacy tokens issued before DPoP,
    malformed headers, and a missing or repeated ``DPoP`` proof header.
    """

    def __init__(self, message: str = "Sign in again to continue.") -> None:
        super().__init__(code="invalid_token", message=message, status_code=401,
                         headers=dpop_challenge("invalid_token"))


class InvalidDPoPProofError(AppError):
    """The DPoP proof is invalid, replayed, or signed by a key the token is not bound to.

    401 at a protected resource; 400 at the sign-in (token) endpoint, as in RFC 9449.
    The message is deliberately generic: which check failed is logged, never returned.
    """

    def __init__(self, status_code: int = 401) -> None:
        super().__init__(code="invalid_dpop_proof", message="The request's proof of possession is not valid.",
                         status_code=status_code,
                         headers=dpop_challenge("invalid_dpop_proof") if status_code == 401 else {})


class UseDPoPNonceError(AppError):
    """The proof needs a current server nonce; the response carries one in ``DPoP-Nonce``."""

    def __init__(self, nonce: str, status_code: int = 401) -> None:
        headers = {"DPoP-Nonce": nonce}
        if status_code == 401:
            headers.update(dpop_challenge("use_dpop_nonce"))
        super().__init__(code="use_dpop_nonce", message="Retry the request with the server nonce.",
                         status_code=status_code, headers=headers)


class InvalidCredentialsError(AppError):
    """Credentials/token are invalid, expired or otherwise unusable."""

    def __init__(self, message: str = "Invalid credentials.") -> None:
        super().__init__(code="invalid_credentials", message=message, status_code=401)


class ForbiddenError(AppError):
    """Authenticated, but not authorized to access the requested resource."""

    def __init__(
        self, message: str = "You are not authorized to access this profile."
    ) -> None:
        super().__init__(code="forbidden", message=message, status_code=403)


class ReverificationRequiredError(AppError):
    """The login session's behavioral state requires re-verification.

    Raised (403, ``reverification_required``) by the Phase 14B fail-closed gate
    on protected actions when the session is not currently VERIFIED by a
    continuous-verification window. The continuous-verification endpoint itself
    stays available so the user can re-verify and clear the gate — this is a
    per-session, behavior-driven block, not an account lockout.
    """

    def __init__(
        self,
        message: str = "Behavioral re-verification is required before this action.",
    ) -> None:
        super().__init__(
            code="reverification_required", message=message, status_code=403
        )


class AuthUnavailableError(AppError):
    """Authentication is not configured (no strong JWT secret available)."""

    def __init__(self, message: str = "Authentication is not configured.") -> None:
        super().__init__(code="auth_unavailable", message=message, status_code=503)


__all__ = [
    "DPOP_CHALLENGE",
    "AuthenticationRequiredError",
    "InvalidDPoPProofError",
    "InvalidTokenError",
    "UseDPoPNonceError",
    "dpop_challenge",
    "AuthUnavailableError",
    "ForbiddenError",
    "InvalidCredentialsError",
    "ReverificationRequiredError",
]