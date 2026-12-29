"""Change the password from Settings, confirmed by an authenticator app and the passkey.

The order is deliberate: password and code first, so mistakes show before the passkey prompt; then the
passkey; then everything is checked again in the transaction that makes the change. A code is only used
up by the change itself, so closing the passkey prompt doesn't cost one.
"""
from base64 import b64decode, b64encode
import json
from hashlib import sha256
import logging
from secrets import choice
from time import time
from typing import Annotated

from fastapi import Depends
from pydantic import Field, SecretStr
from webauthn import options_to_json
from webauthn.helpers.exceptions import WebAuthnException

from backend.app.auth.dependencies import CurrentUser, get_current_user
from backend.app.auth.schemas import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH
from backend.app.auth.security import hash_password, verify_password
from backend.app.dependencies import get_user_repository
from backend.app.errors import AppError
from backend.app.repositories.errors import iso_timestamp
from backend.app.repositories.authenticator import CODE_USED, CODE_WRONG, AuthenticatorRepository
from backend.app.services import totp
from ml.cadence.events import StrictModel

logger = logging.getLogger(__name__)
Authenticated = Annotated[CurrentUser, Depends(get_current_user)]
Token = Annotated[str, Field(min_length=40, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
Code = Annotated[str, Field(min_length=6, max_length=32, pattern=r"^[A-Za-z0-9\- ]+$")]
TICKET_SECONDS = 90
BACKUP_CODES = 8
BACKUP_LENGTH = 10
BACKUP_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class Start(StrictModel):
    password: SecretStr | None = Field(default=None, min_length=1, max_length=MAX_PASSWORD_LENGTH)
    code: Code | None = None


class Lost(StrictModel):
    password: SecretStr | None = Field(default=None, min_length=1, max_length=MAX_PASSWORD_LENGTH)
    code: None = None


class Proof(StrictModel):
    ticket: Token
    credential: dict


class NewPassword(Proof):
    new_password: SecretStr = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)


class FirstCode(StrictModel):
    code: Code


def backup_digest(code):
    return sha256(b"cadence-authenticator-backup:" + code.encode()).digest()


class Authenticators:
    """Checks codes. Used by Settings and by the forgotten-password route."""

    def __init__(self, cadence):
        self.store = cadence.store
        self.vault = cadence.vault
        self.records = AuthenticatorRepository(cadence.store)

    def seal(self, user, secret):
        return self.vault.seal(f"{user.id}:authenticator", b64encode(secret).decode())

    def open(self, user, sealed):
        try:
            return b64decode(self.vault.open(sealed, f"{user.id}:authenticator"))
        except AppError:
            raise AppError("authenticator_unavailable", "Your authenticator could not be read.", 503) from None

    def check(self, user, code):
        """Check a code without using it up. Returns what to spend, or None if the account has no authenticator."""
        record = self.records.get(user.id)
        if record is None:
            return None
        if code is None:
            raise AppError("authenticator_required", "Enter a code from your authenticator app.", 403)
        self.store.rate(user, "authenticator-code", 5, 900)
        sealed, last_step, backups = bytes(record[0]), record[1], [bytes(item) for item in record[2]]
        code = code.replace("-", "").replace(" ", "").upper()
        if len(code) == totp.DIGITS and code.isdigit():
            steps = totp.matching_steps(self.open(user, sealed), code, time())
            if not steps:
                raise AppError(*CODE_WRONG)
            if steps[-1] <= last_step:
                raise AppError(*CODE_USED)
            return "step", steps[-1], sealed
        if backup_digest(code) not in backups:
            raise AppError(*CODE_WRONG)
        return "backup", backup_digest(code), sealed


def pack(factor):
    """The checked code's identity, kept beside the ticket. Only digests and a step number, never the code."""
    if factor is None:
        return b""
    kind, value, sealed = factor
    return (b"s" + value.to_bytes(8, "big") if kind == "step" else b"b" + value) + sha256(sealed).digest()


def install_password(api, settings, cadence, check_password, authentication_options, verify_assertion, password_slots):
    store = cadence.store
    authenticators = cadence.authenticators
    records = authenticators.records

    def begin(user, users, body, purpose, *, app):
        """``app`` says what a missing authenticator means: "optional", "required", or "lost" (no code to give)."""
        store.rate(user, "password-change", 5, 900)
        key = store.passkey(user)
        if key is None:
            raise AppError("passkey_required", "Create a passkey first.", 403)
        check_password(user, users, body.password)
        factor = None if app == "lost" else authenticators.check(user, body.code)
        if (factor is None and app == "required") or (app == "lost" and records.get(user.id) is None):
            raise AppError("authenticator_missing", "Set up an authenticator app first.", 409)
        options = authentication_options(key)
        # A password change deletes every ticket, so this one can't outlive the password just checked.
        ticket = store.issue(user, "webauthn:" + purpose, TICKET_SECONDS, options.challenge + key[0],
                             expected_key=key[0], operation=pack(factor))
        return {"ticket": ticket, "options": json.loads(options_to_json(options))}

    def confirm(user, body, purpose):
        proof, packed = store.consume(user, "webauthn:" + purpose, body.ticket, with_operation=True)
        key = store.passkey(user)
        if key is None or proof is None or key[0] != proof[32:]:
            raise AppError("passkey_changed", "Your passkey changed. Verify it again.", 409)
        try:
            verified = verify_assertion(user, body.credential, proof[:32], key)
        except (WebAuthnException, ValueError, TypeError, KeyError, AttributeError):
            raise AppError("invalid_passkey", "The passkey could not be verified.", 403) from None
        factor = None
        if packed:
            packed = bytes(packed)
            record = records.get(user.id)
            if record is None or sha256(bytes(record[0])).digest() != packed[-32:]:
                raise AppError(*CODE_USED)
            value = packed[1:-32]
            factor = (("step", int.from_bytes(value, "big")) if packed[:1] == b"s" else ("backup", value)) + (bytes(record[0]),)
        return (key[0], key[2], verified.new_sign_count), factor

    @api.post("/authenticator/options")
    def authenticator_options(body: Start, user: Authenticated, users=Depends(get_user_repository)):
        """Add an authenticator app, or replace one. Replacing needs a code from the current app or a backup code."""
        return begin(user, users, body, "authenticator", app="optional")

    @api.post("/authenticator/verify")
    def authenticator_verify(body: Proof, user: Authenticated):
        key, factor = confirm(user, body, "authenticator")
        secret = totp.new_secret()
        records.start(user, key, factor, authenticators.seal(user, secret))
        return {"key": totp.base32(secret), "uri": totp.setup_uri(secret, user.username)}

    @api.post("/authenticator/confirm")
    def authenticator_confirm(body: FirstCode, user: Authenticated):
        """The new app counts only once it has produced a right code."""
        store.rate(user, "authenticator-first-code", 10, 900)
        code = body.code.replace("-", "").replace(" ", "")

        def match(sealed):
            steps = totp.matching_steps(authenticators.open(user, sealed), code, time())
            return steps[-1] if steps else None

        backups = ["".join(choice(BACKUP_ALPHABET) for _ in range(BACKUP_LENGTH)) for _ in range(BACKUP_CODES)]
        records.finish(user, match, [backup_digest(item) for item in backups])
        logger.info("authenticator_added")
        return {"backup_codes": backups}

    @api.post("/authenticator/removal/options")
    def removal_options(body: Lost, user: Authenticated, users=Depends(get_user_repository)):
        """For someone who lost the phone and the backup codes. The password and passkey only start a wait."""
        return begin(user, users, body, "authenticator_removal", app="lost")

    @api.post("/authenticator/removal/verify")
    def removal_verify(body: Proof, user: Authenticated):
        key, _ = confirm(user, body, "authenticator_removal")
        removal_at = records.request_removal(user, key)
        logger.info("authenticator_removal_requested")
        return {"removal_at": iso_timestamp(removal_at)}

    @api.post("/authenticator/removal/cancel")
    def removal_cancel(user: Authenticated):
        """Any unlocked session can stop it. Stopping keeps the account as safe as it was, so no proof is asked."""
        records.cancel_removal(user)
        logger.info("authenticator_removal_cancelled")
        return {"cancelled": True}

    @api.post("/password/options")
    def password_options(body: Start, user: Authenticated, users=Depends(get_user_repository)):
        return begin(user, users, body, "password", app="required")

    @api.post("/password/verify")
    def password_verify(body: NewPassword, user: Authenticated, users=Depends(get_user_repository)):
        key, factor = confirm(user, body, "password")
        account = users.get_by_id(user.id)
        new_password = body.new_password.get_secret_value()
        if not password_slots.acquire(timeout=1.5):
            raise AppError("auth_busy", "Try again in a moment.", 503, headers={"Retry-After": "1"})
        try:
            # Only after the passkey, so this can't be used to test guesses at the current password.
            if account and account.password_hash and verify_password(new_password, account.password_hash):
                raise AppError("password_unchanged", "That is already your password. Choose a new one.", 422)
            new_hash = hash_password(new_password)
        except ValueError:
            raise AppError("invalid_password", "Choose a different password.", 422) from None
        finally:
            password_slots.release()
        records.change_password(user, key, factor, account.password_hash if account else "", new_hash)
        logger.info("password_changed")
        return {"changed": True}
