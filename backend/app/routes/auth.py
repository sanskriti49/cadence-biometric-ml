"""
Phase 11 — authentication routes.

``build_versioned_router(prefix)`` registers two endpoints under the API
prefix (e.g. ``/api/v1/auth/...``):

* ``POST <prefix>/auth/register`` — create an account; returns 201 with safe
  user information only (id, username, created_at). Duplicate usernames are
  rejected by the repository (database unique constraint) with 409.
* ``POST <prefix>/auth/login`` — verify credentials and return a signed access
  token bound to the client's DPoP key. The request must carry a ``DPoP`` proof
  (RFC 9449) from the browser's freshly generated key pair; the token's
  ``cnf.jkt`` is that key's thumbprint and ``token_type`` is ``DPoP``. A login
  without a valid proof is refused before the password is checked, so an
  unbound (bearer) token is never issued. A wrong password and an unknown
  username both produce the identical 401 ``invalid_credentials`` response, so
  account existence is never disclosed.

Key binding happens only here, together with the password. No endpoint lets an
existing token register or replace its key: a lost key means signing in again,
which starts a new session that inherits every account-level restriction.

Neither endpoint ever returns or logs the password or its Argon2id hash, and
neither places sensitive data in the token (only ``sub``/``iat``/``exp``/``cnf``).

These endpoints are public by necessity (a client cannot authenticate before
it has credentials). The protected resources are enrollment and verification.
"""

from __future__ import annotations

from threading import BoundedSemaphore
import uuid

from fastapi import APIRouter, Depends, Request, Response

from backend.app.auth.dependencies import CurrentUser, claim_sign_in_proof, get_current_user, require_dpop_proof

from backend.app.auth.errors import InvalidCredentialsError
from backend.app.auth.schemas import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from backend.app.auth.security import create_access_token, hash_password, verify_password
from backend.app.dependencies import get_settings, get_user_repository
from backend.app.errors import AppError
from backend.app.repositories.user_repository import UserRecord, UserRepository
from backend.app.repositories.errors import utc_now


# Fixed dummy verifier, generated from random input. A login with no user
# always fails even if password verification against this value succeeds.
_DUMMY_HASH = "$argon2id$v=19$m=65536,t=3,p=4$iQvErpbpTEqmAh2axv1bPg$oues9llxLbaX40KpLES0NDEavBj7QCcOgzpOVQCy8jI"


def build_versioned_router(prefix: str) -> APIRouter:
    """Build the authentication router under ``prefix`` (e.g. ``/api/v1``)."""
    api = APIRouter(prefix=prefix, tags=["auth"])
    password_slots = BoundedSemaphore(4)

    def acquire_password_slot():
        if not password_slots.acquire(timeout=1.5):
            raise AppError("auth_busy", "Try the authentication request again.", 503, headers={"Retry-After": "1"})


    @api.post(
        "/auth/register",
        response_model=UserResponse,
        status_code=201,
        summary="Register a new user account",
        operation_id="register_user",
    )
    def _register(
        payload: RegisterRequest,
        repository: UserRepository = Depends(get_user_repository),  # noqa: B008
    ) -> UserResponse:
        acquire_password_slot()
        try:
            password_hash = hash_password(payload.password)
        finally:
            password_slots.release()
        timestamp = utc_now()
        user = UserRecord(
            id=str(uuid.uuid4()),
            username=payload.username,
            password_hash=password_hash,
            created_at=timestamp,
            updated_at=timestamp,
        )
        # The repository's unique constraint is the duplicate guard; no
        # pre-check is performed here.
        repository.create(user)
        return UserResponse(
            id=user.id,
            username=user.username,
            created_at=user.created_at,
        )

    @api.post(
        "/auth/login",
        response_model=TokenResponse,
        summary="Log in and obtain an access token bound to the request's DPoP key",
        operation_id="login_user",
    )
    def _login(
        request: Request,
        payload: LoginRequest,
        repository: UserRepository = Depends(get_user_repository),  # noqa: B008
        settings=Depends(get_settings),  # noqa: B008
    ) -> TokenResponse:
        retry_after = repository.login_retry_after(payload.username)
        if retry_after:
            raise AppError("too_many_attempts", "Too many sign-in attempts. Wait a few minutes and try again.",
                           429, headers={"Retry-After": str(retry_after)})
        proof = require_dpop_proof(request)
        claim_sign_in_proof(request, proof)
        user = repository.get_by_username(payload.username)
        acquire_password_slot()
        try:
            valid = verify_password(payload.password, user.password_hash if user else _DUMMY_HASH)
        finally:
            password_slots.release()
        if user is None or not valid:
            repository.record_login_failure(payload.username, settings.login_max_failures,
                                            settings.login_lockout_seconds)
            raise InvalidCredentialsError()
        repository.clear_login_failures(payload.username)
        token = create_access_token(settings, subject=user.id, jkt=proof.jkt)
        return TokenResponse(access_token=token, token_type="DPoP")

    @api.get("/auth/me", summary="Return the signed-in account")
    def _me(user: CurrentUser = Depends(get_current_user)) -> dict:
        return {"id": user.id, "username": user.username}

    @api.post("/auth/logout", status_code=204, response_class=Response,
              summary="Revoke the current session")
    def _logout(
        user: CurrentUser = Depends(get_current_user),
        repository: UserRepository = Depends(get_user_repository),
    ) -> Response:
        repository.revoke_session(user.id, user.session_id, user.expires_at)
        return Response(status_code=204)

    return api


__all__ = ["build_versioned_router"]