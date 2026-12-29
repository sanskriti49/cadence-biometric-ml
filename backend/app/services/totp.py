"""Six-digit codes from an authenticator app (TOTP, RFC 6238), with the settings every app supports."""
from base64 import b32encode
from hmac import compare_digest, digest
from secrets import token_bytes
from urllib.parse import quote, urlencode

STEP_SECONDS = 30
DIGITS = 6
# One step either side covers a phone clock that is slightly off and a code typed as it changes.
DRIFT_STEPS = 1


def new_secret() -> bytes:
    return token_bytes(20)


def code_at(secret: bytes, step: int) -> str:
    mac = digest(secret, step.to_bytes(8, "big"), "sha1")
    offset = mac[-1] & 15
    return str((int.from_bytes(mac[offset:offset + 4], "big") & 0x7FFFFFFF) % 10**DIGITS).zfill(DIGITS)


def matching_steps(secret: bytes, code: str, now: float) -> list[int]:
    """The time steps this code is right for. Every candidate is compared, so timing says nothing."""
    current = int(now) // STEP_SECONDS
    steps = range(max(0, current - DRIFT_STEPS), current + DRIFT_STEPS + 1)
    return [step for step in steps if compare_digest(code_at(secret, step).encode(), code.encode())]


def base32(secret: bytes) -> str:
    return b32encode(secret).decode().rstrip("=")


def setup_uri(secret: bytes, account: str, issuer: str = "Cadence") -> str:
    return f"otpauth://totp/{quote(issuer)}:{quote(account)}?" + urlencode(
        {"secret": base32(secret), "issuer": issuer, "algorithm": "SHA1", "digits": DIGITS, "period": STEP_SECONDS})
