"""Cadence API: passkeys, enrollment, live behavioral checks and the protected note.

Mounted at ``<api_prefix>/cadence``. Every route requires a signed-in session.
Behavior only decides *when* to ask for the passkey. The passkey is the proof.
"""
from collections import OrderedDict
from hashlib import sha256
import json
import logging
from pathlib import Path
from secrets import choice, token_bytes
from threading import BoundedSemaphore, Lock
from time import perf_counter, time
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, Query
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout
from pydantic import Field, SecretStr
from webauthn import (
    generate_authentication_options, generate_registration_options, options_to_json,
    verify_authentication_response, verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor, ResidentKeyRequirement, UserVerificationRequirement,
)

from backend.app.auth.dependencies import CurrentUser, get_current_user
from backend.app.auth.security import verify_password
from backend.app.dependencies import get_user_repository
from backend.app.errors import AppError, error_response
from backend.app.repositories.cadence import CadenceRepository
from backend.app.routes.password import Authenticators, install_password
from backend.app.routes.reports import install_reports
from backend.app.services.scoring import ScoringService
from backend.app.services.vault import ProfileVault, canonical
from ml.cadence.events import Recording, StrictModel
from ml.cadence.liveness import (
    assess, mutual_replay, parse_sketch, prepare_history, prepare_parsed_history, scripted_flags, sketch,
)
from ml.cadence.policy import WINDOW_SECONDS
from ml.cadence.scoring import (
    MAX_ENROLL_WINDOWS, MIN_ENROLL_WINDOWS, InsufficientEnrollment, Profile, candidate, commit, enroll, quality, score,
)

logger = logging.getLogger(__name__)
Token = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_\-]{43}$")]
Purpose = Literal["profile_write", "profile_delete", "passkey_rotate", "note_write"]
BOUND_PURPOSES = {"note_write"}
Authenticated = Annotated[CurrentUser, Depends(get_current_user)]
RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
RECOVERY_CODES = 8
MAX_BODY_BYTES = 2_000_000
FRESH_SIGN_IN_SECONDS = 600


class Password(StrictModel):
    password: SecretStr | None = Field(default=None, min_length=1, max_length=128)


class Recovery(Password):
    code: str = Field(min_length=8, max_length=32, pattern=r"^[A-Za-z0-9\- ]+$")


class Ceremony(StrictModel):
    ticket: Token
    credential: dict


class Grant(StrictModel):
    grant: Token


class Ticket(StrictModel):
    ticket: Token


class StepUp(StrictModel):
    operation: Token | None = None


class Enrollment(Grant):
    consent: Literal[True]
    expected_revision: int | None = Field(default=None, ge=1, le=2**53 - 1)
    recordings: list[Recording] = Field(min_length=MIN_ENROLL_WINDOWS, max_length=MAX_ENROLL_WINDOWS)


class Sample(StrictModel):
    consent: Literal[True]
    recording: Recording


class Window(StrictModel):
    consent: Literal[True]
    ticket: Token
    recording: Recording


class Removal(Password):
    username: str = Field(min_length=1, max_length=64)


class RemovalProof(StrictModel):
    ticket: Token
    credential: dict | None = None


class Note(StrictModel):
    note: str = Field(max_length=2000, pattern=r"^[^\x00]*$")
    grant: Token | None = None


def relying_party(origin):
    return urlsplit(origin).hostname


def check_assertion(origin, user_id, credential, challenge, key):
    """Verify a passkey answer against the account's stored key. Raises on any mismatch."""
    handle = credential.get("response", {}).get("userHandle")
    if handle is not None and base64url_to_bytes(handle) != UUID(user_id).bytes:
        raise ValueError("wrong user handle")
    verified = verify_authentication_response(
        credential=credential, expected_challenge=challenge, expected_origin=origin,
        expected_rp_id=relying_party(origin), require_user_verification=True,
        credential_public_key=key[1], credential_current_sign_count=key[2])
    if verified.credential_id != key[0]:
        raise ValueError("wrong credential id")
    return verified


def recovery_codes():
    return ["".join(choice(RECOVERY_ALPHABET) for _ in range(10)) for _ in range(RECOVERY_CODES)]


def normalize_code(code):
    return code.replace("-", "").replace(" ", "").upper()


def digests(recordings):
    return [sha256(canonical(recording.model_dump())).digest()
            for recording in recordings if recording.keyboard or recording.pointer]


def active_seconds(recording):
    times = [key.end_ms for key in recording.keyboard] + [point.at_ms for point in recording.pointer]
    return len({min(int(at / 1000), WINDOW_SECONDS - 1) for at in times})


class BoundedBody:
    """Cap request bytes (including chunked bodies) before JSON parsing."""

    def __init__(self, app, prefix, max_bytes=MAX_BODY_BYTES):
        self.app = app
        self.prefix = prefix + "/"
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith(self.prefix) or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        for name, value in scope.get("headers") or ():
            if name == b"content-length":
                try:
                    if int(value) > self.max_bytes:
                        await error_response(413, "body_too_large", "The request is too large.")(scope, receive, send)
                        return
                except ValueError:
                    pass
                break
        data = bytearray()
        chunks = []
        try:
            with anyio.fail_after(8):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    chunks.append(chunk)
                    if len(data) + len(chunk) > self.max_bytes:
                        await error_response(413, "body_too_large", "The request is too large.")(scope, receive, send)
                        return
                    data.extend(chunk)
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            await error_response(408, "body_timeout", "The request body timed out.")(scope, receive, send)
            return
        body = chunks[0] if len(chunks) == 1 else bytes(data)
        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)


class _SketchCache:
    """Bounded, key-scoped LRU cache for immutable decrypted replay sketches."""

    def __init__(self, max_entries: int, max_prepared: int = 32) -> None:
        self._max_entries = max(0, int(max_entries))
        self._lock = Lock()
        self._entries: OrderedDict = OrderedDict()
        self._parsed: OrderedDict = OrderedDict()

    def get_many(self, scope: str, sealed_list, opener):
        """Return ``(sketches, hits, misses)`` preserving order, skipping invalid items."""
        if self._max_entries == 0 or not sealed_list:
            out = []
            for item in sealed_list:
                try:
                    out.append(opener(item))
                except AppError:
                    continue
            return out, 0, len(sealed_list)
        result = []
        hits = 0
        misses = 0
        digest_keys = []
        for item in sealed_list:
            raw = bytes(item)
            digest = sha256(raw).digest()
            key = (scope, digest)
            with self._lock:
                cached = self._entries.get(key)
                if cached is not None:
                    self._entries.move_to_end(key)
            if cached is not None:
                hits += 1
                result.append(cached)
                digest_keys.append(digest)
                continue
            misses += 1
            try:
                decoded = opener(raw)
            except AppError:
                continue
            with self._lock:
                self._entries[key] = decoded
                self._entries.move_to_end(key)
                while len(self._entries) > self._max_entries:
                    self._entries.popitem(last=False)
            result.append(decoded)
            digest_keys.append(digest)
        return result, hits, misses

    def prepare(self, scope: str, sealed_list, opener):
        """Return ``(prepared_history, hits, misses)`` using cached parsed numpy arrays per sketch."""
        if not sealed_list:
            return (), 0, 0
        if self._max_entries == 0:
            history, hits, misses = self.get_many(scope, sealed_list, opener)
            return prepare_history(history) if history else (), hits, misses
        parsed = []
        hits = 0
        misses = 0
        for item in sealed_list:
            raw = bytes(item)
            digest = sha256(raw).digest()
            key = (scope, digest)
            with self._lock:
                cached = self._parsed.get(key)
                if cached is not None:
                    self._parsed.move_to_end(key)
            if cached is not None:
                hits += 1
                parsed.append(cached)
                continue
            misses += 1
            try:
                decoded = opener(raw)
            except AppError:
                continue
            arrays = parse_sketch(decoded)
            with self._lock:
                self._parsed[key] = arrays
                self._parsed.move_to_end(key)
                while len(self._parsed) > self._max_entries:
                    self._parsed.popitem(last=False)
            parsed.append(arrays)
        return (prepare_parsed_history(parsed) if parsed else ()), hits, misses

    def evict_user(self, scope_prefix: str) -> None:
        with self._lock:
            for key in [k for k in self._entries if k[0].startswith(scope_prefix)]:
                del self._entries[key]
            for key in [k for k in self._parsed if k[0].startswith(scope_prefix)]:
                del self._parsed[key]


class Cadence:
    """Long-lived services for one application instance."""

    def __init__(self, settings, metrics=None):
        self.settings = settings
        self.metrics = metrics
        manifest = Path(settings.model_path) / "manifest.json"
        self.model_id = sha256(manifest.read_bytes()).hexdigest()
        self.scoring = ScoringService(settings, metrics=metrics)
        self.policy = self.scoring.policy
        self.vault = ProfileVault(settings.profile_key)
        self._key_id = sha256(settings.profile_key.encode("utf-8")).hexdigest()[:16]
        self._sketch_cache = _SketchCache(getattr(settings, "sketch_cache_size", 4096))
        self.store = CadenceRepository(settings.database_url, settings)
        self.store.model_id = self.model_id
        self.authenticators = Authenticators(self)

    def binding(self, user):
        return f"{user.id}:{self.model_id}"

    def _sketch_scope(self, user):
        return f"{user.id}:{self._key_id}"

    def open_sketches(self, user, sealed):
        history, hits, misses = self._sketch_cache.get_many(
            self._sketch_scope(user), sealed, lambda item: self.vault.open(item, f"{user.id}:sketch"))
        if self.metrics is not None:
            self.metrics.record_sketch_cache(hits=hits, misses=misses)
        return history

    def prepare_sketches(self, user, sealed):
        prepared, hits, misses = self._sketch_cache.prepare(
            self._sketch_scope(user), sealed, lambda item: self.vault.open(item, f"{user.id}:sketch"))
        if self.metrics is not None:
            self.metrics.record_sketch_cache(hits=hits, misses=misses)
        return prepared

    def evict_user_cache(self, user):
        self._sketch_cache.evict_user(f"{user.id}:")

    def seal_sketch(self, user, recording_or_sketch):
        payload = recording_or_sketch if isinstance(recording_or_sketch, dict) else sketch(recording_or_sketch)
        return self.vault.seal(f"{user.id}:sketch", payload)

    def seal_candidate(self, user, vectors):
        return self.vault.seal(f"{self.binding(user)}:candidate", vectors)

    def committer(self, user):
        """Callback for the repository: apply staged candidates to the sealed profile after a passkey check."""
        def apply(sealed_profile, sealed_candidates):
            profile = self.open_profile(user, sealed_profile)
            candidates = []
            for item in sealed_candidates:
                try:
                    candidates.append(self.vault.open(item, f"{self.binding(user)}:candidate"))
                except AppError:
                    continue
            updated, changed = commit(profile, candidates)
            return self.seal_profile(user, updated) if changed else None
        return apply

    def open_profile(self, user, sealed):
        try:
            return Profile.from_dict(self.vault.open(sealed, self.binding(user)))
        except (ValueError, KeyError, TypeError):
            raise AppError("profile_unavailable", "Your saved rhythm could not be opened. Set it up again.", 409) from None

    def seal_profile(self, user, profile):
        return self.vault.seal(self.binding(user), profile.to_dict())

    def close(self):
        self.scoring.close()
        self.store.close()


def build_router(settings, cadence):
    api = APIRouter(prefix=settings.api_prefix + "/cadence", tags=["cadence"])
    origin = settings.origin
    rp_id = relying_party(origin)
    store = cadence.store
    uv = UserVerificationRequirement.REQUIRED
    password_slots = BoundedSemaphore(2)

    def setting_up(user, state):
        """A brand-new account, minutes after signing in: nothing is protected yet, so nothing to confirm again."""
        return (not state["has_passkey"] and state["revision"] is None and not state["restricted"]
                and time() - user.issued_at <= FRESH_SIGN_IN_SECONDS)

    def check_password(user, users, password):
        if not user.has_password:
            # A Google-only account has no password to repeat, so the sign-in itself must be recent.
            if time() - user.issued_at > FRESH_SIGN_IN_SECONDS:
                raise AppError("fresh_sign_in_required", "Sign out, continue with Google again, then retry.", 403)
            return
        if password is None:
            raise AppError("password_required", "Enter your account password to continue.", 403)
        if not password_slots.acquire(timeout=1.5):
            raise AppError("auth_busy", "Try again in a moment.", 503, headers={"Retry-After": "1"})
        try:
            account = users.get_by_id(user.id)
            ok = account and verify_password(password.get_secret_value(), account.password_hash)
        finally:
            password_slots.release()
        if not ok:
            raise AppError("invalid_confirmation_password", "That password is not correct.", 401)

    def verify_assertion(user, credential, challenge, key):
        return check_assertion(origin, user.id, credential, challenge, key)

    def authentication_options(key, operation=None):
        challenge = token_bytes(32) if operation is None else sha256(token_bytes(32) + operation).digest()
        return generate_authentication_options(
            rp_id=rp_id, user_verification=uv, timeout=60_000, challenge=challenge,
            allow_credentials=[PublicKeyCredentialDescriptor(id=key[0])])

    def registration_options(user, resident):
        return generate_registration_options(
            rp_id=rp_id, rp_name="Cadence", user_name=user.username, user_id=UUID(user.id).bytes,
            challenge=token_bytes(32), timeout=60_000,
            authenticator_selection=AuthenticatorSelectionCriteria(user_verification=uv, resident_key=resident))


    report_summary = install_reports(api, settings, cadence)
    install_password(api, settings, cadence, check_password, authentication_options, verify_assertion, password_slots)

    @api.get("/status")
    def status(user: Authenticated):
        state = store.status(user, cadence.policy)
        return {**state, "model_ready": cadence.scoring.loaded, "window_seconds": WINDOW_SECONDS,
                "has_password": user.has_password,
                "needs_password": user.has_password and not setting_up(user, state),
                "enrollment_windows": {"minimum_per_input": MIN_ENROLL_WINDOWS, "maximum": MAX_ENROLL_WINDOWS},
                "idle_timeout_seconds": settings.idle_timeout_seconds,
                "evidence_max_age_seconds": settings.evidence_max_age_seconds,
                "research_mode": settings.research_mode,
                "reports": report_summary(user)}

    def without_scores(body):
        """Outside research mode the client sees only coarse observations.

        Exact scores would give someone at the keyboard an oracle to tune
        synthetic or imitated input against the owner's profile.
        """
        if settings.research_mode:
            return body
        return {key: value for key, value in body.items() if key not in ("score", "modalities")}

    @api.get("/activity")
    def activity(user: Authenticated):
        body = store.activity(user)
        return {**body, "checks": [without_scores(item) for item in body["checks"]]}

    @api.get("/activity/history")
    def activity_history(
        user: Authenticated,
        period: Annotated[Literal["7d", "30d", "all"], Query(alias="range")] = "7d",
        session: Literal["all", "current"] = "all",
        outcome: Literal["genuine_like", "uncertain", "suspicious", "insufficient"] | None = None,
        before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
        limit: Annotated[int, Query(ge=1, le=60)] = 20,
    ):
        return store.activity_history(user, {"7d": 7, "30d": 30, "all": None}[period],
                                      session == "current", outcome, before, limit)


    @api.post("/passkey/options")
    def passkey_options(body: Password, user: Authenticated, users=Depends(get_user_repository)):
        store.rate(user, "passkey-registration", 4, 600)
        if store.passkey(user) is not None:
            raise AppError("passkey_exists", "A passkey is already registered.", 409)
        if body.password is not None or not setting_up(user, store.status(user, cadence.policy)):
            check_password(user, users, body.password)
        options = registration_options(user, ResidentKeyRequirement.PREFERRED)
        ticket = store.issue(user, "register-passkey", 90, options.challenge)
        return {"ticket": ticket, "options": json.loads(options_to_json(options))}

    @api.post("/passkey/verify")
    def passkey_verify(body: Ceremony, user: Authenticated):
        challenge = store.consume(user, "register-passkey", body.ticket)
        try:
            verified = verify_registration_response(
                credential=body.credential, expected_challenge=challenge, expected_origin=origin,
                expected_rp_id=rp_id, require_user_verification=True)
        except (WebAuthnException, ValueError, TypeError, KeyError):
            raise AppError("invalid_passkey", "The passkey could not be verified.", 403) from None
        codes = recovery_codes()
        store.add_passkey(user, verified, codes)
        return {"registered": True, "recovery_codes": codes}

    @api.post("/passkey/recover")
    def passkey_recover(body: Recovery, user: Authenticated, users=Depends(get_user_repository)):
        store.rate(user, "passkey-recovery", 5, 900)
        check_password(user, users, body.password)
        store.recover(user, normalize_code(body.code))
        return {"recovered": True}

    @api.post("/step-up/{purpose}/options")
    def step_up_options(purpose: Purpose, user: Authenticated, body: StepUp | None = None):
        if purpose == "note_write":
            store.rate(user, "note-confirmation", 30, 60, per_session=True)
        else:
            store.rate(user, "step-up", 12, 300, per_session=True)
        operation = base64url_to_bytes(body.operation) if body and body.operation else None
        if (purpose in BOUND_PURPOSES) != (operation is not None):
            raise AppError("operation_required" if operation is None else "operation_unexpected",
                           "That confirmation must name the change it is for." if operation is None
                           else "That confirmation does not take an operation.", 422)
        key = store.passkey(user)
        if key is None:
            raise AppError("passkey_required", "Create a passkey first.", 403)
        options = authentication_options(key, operation)
        ticket = store.issue(user, f"webauthn:{purpose}", 90, options.challenge + key[0], expected_key=key[0],
                             operation=operation)
        return {"ticket": ticket, "options": json.loads(options_to_json(options))}

    @api.post("/step-up/{purpose}/verify")
    def step_up_verify(purpose: Purpose, body: Ceremony, user: Authenticated):
        proof, operation = store.consume(user, f"webauthn:{purpose}", body.ticket, with_operation=True)
        key = store.passkey(user)
        if key is None or proof is None or key[0] != proof[32:]:
            raise AppError("passkey_changed", "Your passkey changed. Verify it again.", 409)
        try:
            verified = verify_assertion(user, body.credential, proof[:32], key)
        except (WebAuthnException, ValueError, TypeError, KeyError, AttributeError):
            raise AppError("invalid_passkey", "The passkey could not be verified.", 403) from None
        return {"grant": store.authorize_passkey_action(user, key[0], key[2], verified.new_sign_count, purpose,
                                                        operation, cadence.committer(user))}

    @api.post("/passkey/rotate/options")
    def rotate_options(body: Grant, user: Authenticated):
        previous = store.consume_grant(user, "passkey_rotate", body.grant)
        store.rate(user, "passkey-rotation", 4, 600)
        options = registration_options(user, ResidentKeyRequirement.DISCOURAGED)
        ticket = store.issue(user, "rotate-passkey", 90, options.challenge + previous, expected_key=previous)
        return {"ticket": ticket, "options": json.loads(options_to_json(options))}

    @api.post("/passkey/rotate/verify")
    def rotate_verify(body: Ceremony, user: Authenticated):
        proof = store.consume(user, "rotate-passkey", body.ticket)
        try:
            verified = verify_registration_response(
                credential=body.credential, expected_challenge=proof[:32], expected_origin=origin,
                expected_rp_id=rp_id, require_user_verification=True)
        except (WebAuthnException, ValueError, TypeError, KeyError):
            raise AppError("invalid_passkey", "The passkey could not be verified.", 403) from None
        codes = recovery_codes()
        store.rotate_passkey(user, proof[32:], verified, codes)
        return {"rotated": True, "recovery_codes": codes}


    @api.post("/session/lock")
    def lock_session(user: Authenticated):
        store.rate(user, "manual-lock", 20, 300, per_session=True)
        store.lock(user)
        return {"locked": True}

    @api.post("/session-check/options")
    def session_check_options(user: Authenticated):
        store.rate(user, "session-check", 12, 300, per_session=True)
        key = store.passkey(user)
        if key is None:
            raise AppError("passkey_required", "Create a passkey first.", 403)
        options = authentication_options(key)
        return {"ticket": store.issue_session_check(user, options.challenge, key[0]),
                "options": json.loads(options_to_json(options))}

    @api.post("/session-check/verify")
    def session_check_verify(body: Ceremony, user: Authenticated):
        proof = store.consume_session_check(user, body.ticket)
        key = store.passkey(user)
        if key is None or key[0] != proof[32:]:
            store.finish_session_check(user)
            raise AppError("passkey_changed", "Your passkey changed. Verify it again.", 409)
        try:
            verified = verify_assertion(user, body.credential, proof[:32], key)
        except (WebAuthnException, ValueError, TypeError, KeyError, AttributeError):
            store.finish_session_check(user)
            raise AppError("invalid_passkey", "The passkey could not be verified.", 403) from None
        restored = store.finish_session_check(user, (key[0], key[2], verified.new_sign_count),
                                              cadence.committer(user))
        return {"verified": True, "restored": restored}

    @api.post("/session-check/abandon")
    def session_check_abandon(body: Ticket, user: Authenticated):
        store.consume_session_check(user, body.ticket, abandon=True)
        return {"abandoned": True}


    @api.post("/enrollment/sample")
    def enrollment_sample(body: Sample, user: Authenticated):
        store.rate(user, "enrollment-sample", 40, 300)
        flags = scripted_flags(body.recording, body.recording.untrusted_events)
        return {**cadence.scoring.run(lambda model: quality(model, body.recording)),
                "liveness": "fail" if set(flags) - {"untrusted_events"} else "suspect" if flags else "pass"}

    @api.post("/profile")
    def save_profile(body: Enrollment, user: Authenticated):
        key = store.consume_grant(user, "profile_write", body.grant)
        store.rate(user, "profile-write", 5, 600)
        if any(item.verdict in ("fail", "suspect") for item in mutual_replay(body.recordings)):
            raise AppError("enrollment_rejected",
                           "Some of that activity did not look like live typing. Write a little more and try again.",
                           422)
        try:
            profile = cadence.scoring.run(lambda model: enroll(model, body.recordings))
        except InsufficientEnrollment as exc:
            raise AppError("insufficient_evidence",
                           "Cadence needs a little more typing to learn your rhythm. Keep writing and try again.",
                           422) from exc
        revision = store.save_profile(user, cadence.seal_profile(user, profile), len(body.recordings),
                                      body.expected_revision, digests(body.recordings), key,
                                      [cadence.seal_sketch(user, recording) for recording in body.recordings])
        return {"revision": revision, "inputs": profile.enrolled()}

    @api.post("/profile/delete")
    def delete_profile(body: Grant, user: Authenticated):
        key = store.consume_grant(user, "profile_delete", body.grant)
        store.delete_profiles(user, key)
        cadence.evict_user_cache(user)
        return {"deleted": True}


    def refuse_admin(user):
        # Admins are recognised by name. Freeing the name would hand the inbox to whoever registers it next.
        if user.username in settings.admin_usernames:
            raise AppError("admin_account", "This account reads problem reports. Take it off the admin list first.", 409)

    @api.post("/account/delete/options")
    def delete_account_options(body: Removal, user: Authenticated, users=Depends(get_user_repository)):
        """First half: an open session, the typed username and the password. The passkey comes next."""
        store.rate(user, "account-delete", 5, 900)
        refuse_admin(user)
        if body.username != user.username:
            raise AppError("username_mismatch", "That is not this account's username.", 422)
        check_password(user, users, body.password)
        key = store.passkey(user)
        if key is None:
            return {"ticket": store.issue(user, "webauthn:account_delete", 90), "options": None}
        options = authentication_options(key)
        ticket = store.issue(user, "webauthn:account_delete", 90, options.challenge + key[0], expected_key=key[0])
        return {"ticket": ticket, "options": json.loads(options_to_json(options))}

    @api.post("/account/delete/verify")
    def delete_account(body: RemovalProof, user: Authenticated):
        """Second half: burn the ticket, check the passkey, then delete everything in one transaction."""
        refuse_admin(user)
        proof = store.consume(user, "webauthn:account_delete", body.ticket)
        key = store.passkey(user)
        if (key is None) != (proof is None) or (key is not None and key[0] != proof[32:]):
            raise AppError("passkey_changed", "Your passkey changed. Verify it again.", 409)
        used = None
        if key is not None:
            try:
                verified = verify_assertion(user, body.credential or {}, proof[:32], key)
            except (WebAuthnException, ValueError, TypeError, KeyError, AttributeError):
                raise AppError("invalid_passkey", "The passkey could not be verified.", 403) from None
            used = (key[0], key[2], verified.new_sign_count)
        store.delete_account(user, used)
        cadence.evict_user_cache(user)
        logger.info("account_deleted")
        return {"deleted": True}


    @api.post("/window/options")
    def window_options(user: Authenticated):
        store.rate(user, "capture-ticket", 20, 60, per_session=True)
        return {"ticket": store.issue_capture(user)}

    @api.post("/window")
    def window(body: Window, user: Authenticated):
        started_req = perf_counter()
        recording = body.recording
        span = recording.span_ms()
        if span > WINDOW_SECONDS * 1000 + 250:
            raise AppError("capture_timing", "That check ran longer than a check window.", 422)
        revision, sealed, started, finished, sketches = store.consume_capture(user, body.ticket, span)
        profile = cadence.open_profile(user, sealed)
        history = cadence.prepare_sketches(user, sketches)
        probe_sketch = sketch(recording)
        result, live = cadence.scoring.run(
            lambda model: (
                score(model, profile, recording),
                assess(recording, history, recording.untrusted_events, precomputed_sketch=probe_sketch),
            ))
        observation = cadence.policy.observation(result.score)
        if live.verdict == "fail":
            observation = "spoof"
        elif live.verdict == "suspect":
            observation = "suspicious"
        elif live.verdict == "doubt":
            observation = "insufficient"
        staged = candidate(profile, result) if live.verdict == "pass" else None
        response = store.observe(
            user, revision, result, observation, active_seconds(recording), started, finished, cadence.policy,
            digests([recording]), live.public(), cadence.seal_sketch(user, probe_sketch),
            cadence.seal_candidate(user, staged) if staged else None)
        if cadence.metrics is not None:
            cadence.metrics.record_window(
                observation, (perf_counter() - started_req) * 1000,
                restriction_reason=response.get("restriction_reason"),
            )
        return without_scores(response)


    @api.get("/note")
    def read_note(user: Authenticated):
        return store.note(user)

    @api.post("/note")
    def save_note(body: Note, user: Authenticated):
        return store.note(user, body.note, body.grant)

    if settings.research_mode:
        from backend.app.routes.study import install_study

        install_study(api, settings, cadence)
    return api


def install(app, settings):
    cadence = Cadence(settings, metrics=getattr(app.state, "metrics", None))
    app.state.cadence = cadence
    app.add_middleware(BoundedBody, prefix=settings.api_prefix + "/cadence", max_bytes=MAX_BODY_BYTES)
    app.add_middleware(BoundedBody, prefix=settings.api_prefix + "/auth", max_bytes=16_384)
    app.include_router(build_router(settings, cadence))
    from backend.app.routes import account

    app.include_router(account.build_router(settings, cadence))

    async def unavailable(request, exc):
        logger.warning("database_operation_failed error_type=%s", type(exc).__name__)
        response = error_response(503, "database_unavailable", "Cadence could not reach its database.")
        response.headers["Retry-After"] = "1"
        return response

    app.add_exception_handler(DatabaseError, unavailable)
    app.add_exception_handler(PoolTimeout, unavailable)


__all__ = ["Cadence", "build_router", "install"]
