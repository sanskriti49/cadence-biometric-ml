"""Ways into an account besides its password: a passkey-confirmed reset and Google sign-in.

Neither one can be used to walk around the passkey:

* a password reset is confirmed by the account's passkey, plus a code if the account has an
  authenticator app, and ends every existing session;
* Google sign-in to an account with a passkey starts locked until that passkey is verified,
  because a browser left signed in to Google would otherwise let anyone at the desk back in.
"""
from hashlib import sha256
from hmac import compare_digest, digest as hmac_digest
import json
from secrets import token_hex, token_urlsafe
from threading import BoundedSemaphore
from time import time
import uuid

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field
from webauthn import generate_authentication_options, options_to_json
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import PublicKeyCredentialDescriptor, UserVerificationRequirement

from backend.app.auth.dependencies import (
    CurrentUser, _session_id_from_token, claim_sign_in_proof, get_current_user, require_dpop_proof,
)
from backend.app.auth.schemas import (
    MAX_PASSWORD_LENGTH, MAX_USERNAME_LENGTH, MIN_PASSWORD_LENGTH, TokenResponse,
)
from backend.app.auth.security import create_access_token, decode_access_token, hash_password
from backend.app.dependencies import get_user_repository
from backend.app.errors import AppError
from backend.app.repositories.errors import utc_now
from backend.app.repositories.user_repository import UserRecord, UsernameExistsError
from backend.app.routes import cadence as cadence_routes
from backend.app.services import google
from ml.cadence.events import StrictModel

RESET_SECONDS = 120
GOOGLE_SECONDS = 600


class ResetStart(StrictModel):
    username: str = Field(min_length=1, max_length=MAX_USERNAME_LENGTH)


class ResetFinish(StrictModel):
    ticket: str = Field(min_length=1, max_length=2000)
    credential: dict
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)
    code: str | None = Field(default=None, min_length=6, max_length=32, pattern=r"^[A-Za-z0-9\- ]+$")


class GoogleFinish(StrictModel):
    code: str = Field(min_length=1, max_length=2000)
    state: str = Field(min_length=1, max_length=2000)


class GoogleToken(TokenResponse):
    username: str


def build_router(settings, cadence):
    api = APIRouter(prefix=settings.api_prefix + "/auth", tags=["auth"])
    store = cadence.store
    rp_id = cadence_routes.relying_party(settings.origin)
    password_slots = BoundedSemaphore(2)

    def seal(purpose, seconds, **values):
        return cadence.vault.seal(purpose, {**values, "exp": time() + seconds}).decode()

    def unseal(purpose, ticket, users):
        """Open a ticket this server issued. Each one works once."""
        expired = AppError("fresh_proof_required", "That request expired. Please try again.", 403)
        try:
            values = cadence.vault.open(ticket.encode(), purpose)
        except (AppError, UnicodeError):
            raise expired from None
        # Fernet accepts more than one spelling of the same token, so the claim uses its contents.
        spent = sha256(f"cadence-ticket:{purpose}:{values['id']}".encode()).digest()
        if values["exp"] <= time() or not users.claim_dpop_proof(spent, int(values["exp"]) + 60):
            raise expired
        return values

    @api.get("/methods", summary="Which ways to sign in are set up")
    def methods() -> dict:
        return {"google": settings.google_enabled}

    @api.post("/password/reset/options", summary="Start a password reset confirmed by the account's passkey")
    def reset_options(body: ResetStart, users=Depends(get_user_repository)) -> dict:
        user = users.get_by_username(body.username)
        key = store.passkey(user) if user else None
        # Unknown names and accounts without a passkey get a made-up key id, so the answer looks the same.
        key_id = key[0] if key else hmac_digest(
            settings.jwt_secret_key.encode(), b"cadence-reset:" + body.username.encode(), "sha256")
        options = generate_authentication_options(
            rp_id=rp_id, user_verification=UserVerificationRequirement.REQUIRED, timeout=60_000,
            allow_credentials=[PublicKeyCredentialDescriptor(id=key_id)])
        ticket = seal("password-reset", RESET_SECONDS, id=token_hex(16), user=user.id if key else None,
                      challenge=bytes_to_base64url(options.challenge))
        return {"ticket": ticket, "options": json.loads(options_to_json(options))}

    @api.post("/password/reset/verify", status_code=204, response_class=Response,
              summary="Set a new password and end every existing session")
    def reset_verify(body: ResetFinish, users=Depends(get_user_repository)) -> Response:
        ticket = unseal("password-reset", body.ticket, users)
        rejected = AppError("invalid_passkey", "The passkey could not be verified.", 403)
        user = users.get_by_id(ticket["user"]) if ticket["user"] else None
        key = store.passkey(user) if user else None
        if key is None:
            raise rejected
        try:
            verified = cadence_routes.check_assertion(
                settings.origin, user.id, body.credential, base64url_to_bytes(ticket["challenge"]), key)
        except (WebAuthnException, ValueError, TypeError, KeyError, AttributeError):
            raise rejected from None
        store.record_passkey_use(user, key[0], key[2], verified.new_sign_count)
        # Only the passkey's holder gets this far, so asking for a code tells a stranger nothing.
        factor = cadence.authenticators.check(user, body.code)
        if not password_slots.acquire(timeout=1.5):
            raise AppError("auth_busy", "Try again in a moment.", 503, headers={"Retry-After": "1"})
        try:
            password_hash = hash_password(body.password)
        except ValueError:
            raise AppError("invalid_password", "Choose a different password.", 422) from None
        finally:
            password_slots.release()
        cadence.authenticators.records.reset_password(user, factor, password_hash)
        return Response(status_code=204)

    @api.post("/sessions/end", status_code=204, response_class=Response,
              summary="Sign out everywhere, this session included")
    def end_sessions(user: CurrentUser = Depends(get_current_user), users=Depends(get_user_repository)) -> Response:
        users.end_sessions(user.id)
        return Response(status_code=204)

    def require_google():
        if not settings.google_enabled:
            raise AppError("google_not_configured", "Google sign-in is not set up here.", 404)

    @api.post("/google/start", summary="Get the Google page to open, tied to this browser's key")
    def google_start(request: Request) -> dict:
        require_google()
        proof = require_dpop_proof(request)
        claim_sign_in_proof(request, proof)
        nonce, verifier = token_urlsafe(24), token_urlsafe(48)
        state = seal("google-sign-in", GOOGLE_SECONDS, id=token_hex(16), jkt=proof.jkt, nonce=nonce, verifier=verifier)
        return {"url": google.authorize_url(settings.google_client_id, settings.origin, state, nonce, verifier)}

    def google_account(users, identity):
        found = users.get_by_google(identity.subject)
        now = utc_now()
        for attempt in range(6):
            if found:
                return found
            suffix = f"-{token_hex(3)}" if attempt else ""
            try:
                return users.create_google(UserRecord(
                    id=str(uuid.uuid4()), username=identity.suggested_username + suffix, password_hash="",
                    created_at=now, updated_at=now), identity.subject)
            except UsernameExistsError:
                # Either the name is taken, or another tab just created this same account.
                found = users.get_by_google(identity.subject)
        raise AppError("google_sign_in_failed", "Google sign-in did not finish. Please try again.", 503)

    @api.post("/google/finish", response_model=GoogleToken, summary="Finish Google sign-in in the browser that started it")
    def google_finish(body: GoogleFinish, request: Request, users=Depends(get_user_repository)) -> GoogleToken:
        require_google()
        proof = require_dpop_proof(request)
        claim_sign_in_proof(request, proof)
        state = unseal("google-sign-in", body.state, users)
        if not compare_digest(state["jkt"], proof.jkt):
            raise AppError("google_sign_in_failed", "Start Google sign-in again in this browser.", 403)
        identity = google.fetch_identity(settings.google_client_id, settings.google_client_secret, settings.origin,
                                         body.code, state["verifier"], state["nonce"])
        user = google_account(users, identity)
        token = create_access_token(settings, subject=user.id, jkt=proof.jkt, epoch=user.session_epoch)
        claims = decode_access_token(settings, token)
        store.hold_sign_in(CurrentUser(id=user.id, username=user.username, session_id=_session_id_from_token(token),
                                       expires_at=int(claims["exp"]), issued_at=int(claims["iat"]), jkt=proof.jkt))
        return GoogleToken(access_token=token, token_type="DPoP", username=user.username)

    return api
