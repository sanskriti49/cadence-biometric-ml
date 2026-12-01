"""Encrypt behavioral profiles at rest, bound to the account and model they belong to."""
import json

from cryptography.fernet import Fernet, InvalidToken

from backend.app.errors import AppError


def canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


class ProfileVault:
    def __init__(self, key):
        self._cipher = Fernet(key)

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
