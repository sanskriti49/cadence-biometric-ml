"""Encrypt rhythms, notes and authenticator keys at rest, bound to the account they belong to."""
import json

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from backend.app.errors import AppError


def canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


class ProfileVault:
    """``key`` may list several keys separated by commas: the first encrypts, and all of them can decrypt."""

    def __init__(self, key):
        self._cipher = MultiFernet([Fernet(item.strip()) for item in key.split(",")])

    def rekey(self, sealed):
        """The same contents, encrypted with the first key."""
        return self._cipher.rotate(bytes(sealed))

    def seal(self, binding, payload):
        return self._cipher.encrypt(canonical({"binding": binding, "data": payload}))

    def open(self, sealed, binding):
        """Decrypt and check the binding, so a row copied to another account or model cannot be used."""
        try:
            decoded = json.loads(self._cipher.decrypt(bytes(sealed)))
            if decoded["binding"] != binding:
                raise ValueError("binding mismatch")
            return decoded["data"]
        except (InvalidToken, ValueError, KeyError, TypeError):
            raise AppError("profile_unavailable", "Your saved rhythm could not be opened. Set it up again.",
                           409) from None
