"""Typed, validated application settings read from ``BBA_*`` environment variables.

Core
    ``BBA_ENVIRONMENT``            ``development`` | ``test`` | ``production``
    ``BBA_API_PREFIX``             API prefix (default ``/api/v1``)
    ``BBA_CORS_ORIGINS``           comma-separated allowed browser origins (never ``*``)
    ``BBA_LOG_LEVEL``              root log level (default ``INFO``)

Accounts
    ``BBA_DATABASE_URL``           PostgreSQL URL. Required for Cadence. Without it only
                                   health, registration and sign-in run (in memory, for tests).
    ``BBA_JWT_SECRET_KEY``         HMAC secret, at least 32 random characters.
    ``BBA_JWT_ACCESS_TOKEN_EXPIRE_MINUTES``  absolute session lifetime (default 480).
                                   Inactivity is handled separately by the idle restriction.
    ``BBA_LOGIN_MAX_FAILURES``     failed sign-ins per username before a pause (default 5)
    ``BBA_LOGIN_LOCKOUT_SECONDS``  length of that pause (default 900)

Cadence
    ``BBA_ORIGIN``                 exact browser origin used for passkeys (WebAuthn)
    ``BBA_API_ORIGIN``             exact origin browsers use to reach the API, for DPoP ``htu``
                                   checks (default: ``BBA_ORIGIN``, i.e. same-origin behind the proxy).
                                   Forwarded headers are never used to derive it.
    ``BBA_GOOGLE_CLIENT_ID`` / ``BBA_GOOGLE_CLIENT_SECRET``  optional; both turn on Google sign-in.
                                   Its redirect URI is ``<BBA_ORIGIN>/login/google``.
    ``BBA_ADMIN_USERNAMES``        comma-separated accounts that can read problem reports. Create the
                                   account before naming it here, so nobody else can take the name.
    ``BBA_PROFILE_KEY``            Fernet key that encrypts rhythms, notes and authenticator keys. To replace
                                   it, put the new key first and keep the old one after a comma
                                   (see docs/DEPLOYMENT.md)
    ``BBA_MODEL_PATH``             encoder directory (default ``models/browser-human-kmt``)
    ``BBA_POLICY_PATH``            optional JSON risk policy overriding the built-in defaults
    ``BBA_IDLE_TIMEOUT_SECONDS``   restrict a session after this long without evidence (default 600)
    ``BBA_EVIDENCE_MAX_AGE_SECONDS``  how long a good check is reported as fresh (default 180)
    ``BBA_INFERENCE_SLOTS`` / ``BBA_INFERENCE_TIMEOUT_MS``  scoring concurrency and timeout
    ``BBA_RESEARCH_MODE``          ``true`` exposes takeover-study tools (default off)

Secrets are masked in ``repr``. Production refuses to start unless the whole
Cadence configuration is present and the origin is HTTPS.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Tuple
from urllib.parse import urlsplit

DEFAULT_JWT_ALGORITHM = "HS256"
DEFAULT_JWT_ACCESS_TOKEN_EXPIRE_MINUTES = 480
DEFAULT_LOG_LEVEL = "INFO"
DEFAULT_MODEL_PATH = "models/browser-human-kmt"

_VALID_ENVIRONMENTS = frozenset({"development", "test", "production"})
_VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL", "NOTSET"})
_TRUE_LIKE = frozenset({"true", "1", "yes"})
_DATABASE_SCHEMES = ("postgres://", "postgresql://")
_VALID_JWT_ALGORITHMS = frozenset({DEFAULT_JWT_ALGORITHM})
_WEAK_JWT_SECRETS = frozenset({
    "s3cret", "secret", "password", "changeme", "change-me", "replace-me", "replace_me",
    "jwtsecret", "jwt-secret", "your-secret-key", "test-secret",
})
_MIN_JWT_SECRET_LENGTH = 32
_SECRET_FIELDS = ("database_url", "jwt_secret_key", "profile_key", "google_client_secret")


def _parse_bool(value: str) -> bool:
    return value.lower().strip() in _TRUE_LIKE


def _is_weak_jwt_secret(value: str) -> bool:
    if not value:
        return False
    return len(value) < _MIN_JWT_SECRET_LENGTH or value.strip().lower() in _WEAK_JWT_SECRETS


def _ranged(name, value, low, high):
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer between {low} and {high}")


@dataclass(frozen=True, repr=False)
class Settings:
    app_name: str = "Cadence API"
    app_version: str = "1.0.0"
    environment: str = "development"
    debug: bool = False
    api_prefix: str = "/api/v1"
    cors_origins: Tuple[str, ...] = ("http://localhost:5173",)
    log_level: str = DEFAULT_LOG_LEVEL

    database_url: str = ""
    jwt_secret_key: str = ""
    jwt_algorithm: str = DEFAULT_JWT_ALGORITHM
    jwt_access_token_expire_minutes: int = DEFAULT_JWT_ACCESS_TOKEN_EXPIRE_MINUTES
    login_max_failures: int = 5
    login_lockout_seconds: int = 900

    origin: str = ""
    api_origin: str = ""
    profile_key: str = ""
    model_path: str = DEFAULT_MODEL_PATH
    policy_path: str = ""
    idle_timeout_seconds: int = 600
    evidence_max_age_seconds: int = 180
    inference_slots: int = 4
    inference_queue_size: int = 32
    inference_timeout_ms: int = 2000
    eager_model_load: bool = True
    metrics_enabled: bool = False
    sketch_cache_size: int = 16_384
    db_pool_min_size: int = 1
    db_pool_max_size: int = 12
    db_pool_timeout_seconds: int = 5
    user_db_pool_max_size: int = 8
    research_mode: bool = False
    google_client_id: str = ""
    google_client_secret: str = ""
    admin_usernames: Tuple[str, ...] = ()

    @property
    def cadence_enabled(self) -> bool:
        return bool(self.origin or self.profile_key)

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @property
    def public_api_origin(self) -> str:
        """Scheme and authority of the API as browsers address it (DPoP ``htu``)."""
        return self.api_origin or self.origin

    def __post_init__(self) -> None:
        if not isinstance(self.app_name, str) or not self.app_name.strip():
            raise ValueError("app_name must be a non-empty string")
        if not isinstance(self.app_version, str) or not self.app_version.strip():
            raise ValueError("app_version must be a non-empty string")
        if self.environment not in _VALID_ENVIRONMENTS:
            raise ValueError("environment must be one of {}; got {!r}".format(
                sorted(_VALID_ENVIRONMENTS), self.environment))
        if not isinstance(self.api_prefix, str) or not self.api_prefix.startswith("/"):
            raise ValueError("api_prefix must start with /, got {!r}".format(self.api_prefix))
        if "*" in self.cors_origins:
            raise ValueError('cors_origins must not contain "*"; configure explicit origins instead of a wildcard')
        if not isinstance(self.database_url, str):
            raise ValueError("Settings.database_url must be a string")
        if self.database_url and not self.database_url.lower().startswith(_DATABASE_SCHEMES):
            raise ValueError("database_url must use the postgres:// or postgresql:// scheme")
        if not isinstance(self.jwt_secret_key, str):
            raise ValueError("Settings.jwt_secret_key must be a string")
        if self.jwt_algorithm not in _VALID_JWT_ALGORITHMS:
            raise ValueError("jwt_algorithm must be one of {}; got {!r}".format(
                sorted(_VALID_JWT_ALGORITHMS), self.jwt_algorithm))
        if (not isinstance(self.jwt_access_token_expire_minutes, int)
                or isinstance(self.jwt_access_token_expire_minutes, bool)
                or self.jwt_access_token_expire_minutes <= 0):
            raise ValueError("jwt_access_token_expire_minutes must be a positive integer")
        if _is_weak_jwt_secret(self.jwt_secret_key):
            raise ValueError("jwt_secret_key is too weak or a known placeholder; use a random "
                             "secret of at least {} characters".format(_MIN_JWT_SECRET_LENGTH))
        if not isinstance(self.log_level, str) or self.log_level.strip().upper() not in _VALID_LOG_LEVELS:
            raise ValueError("log_level must be one of {}; got {!r}".format(sorted(_VALID_LOG_LEVELS), self.log_level))
        _ranged("login_max_failures", self.login_max_failures, 1, 100)
        _ranged("login_lockout_seconds", self.login_lockout_seconds, 10, 86_400)
        _ranged("idle_timeout_seconds", self.idle_timeout_seconds, 60, 7_200)
        _ranged("evidence_max_age_seconds", self.evidence_max_age_seconds, 30, 1_800)
        _ranged("inference_slots", self.inference_slots, 1, 32)
        _ranged("inference_queue_size", self.inference_queue_size, 0, 256)
        _ranged("inference_timeout_ms", self.inference_timeout_ms, 50, 10_000)
        _ranged("sketch_cache_size", self.sketch_cache_size, 0, 65_536)
        _ranged("db_pool_min_size", self.db_pool_min_size, 0, 20)
        _ranged("db_pool_max_size", self.db_pool_max_size, 2, 100)
        _ranged("db_pool_timeout_seconds", self.db_pool_timeout_seconds, 1, 30)
        _ranged("user_db_pool_max_size", self.user_db_pool_max_size, 2, 100)
        if self.db_pool_min_size > self.db_pool_max_size:
            raise ValueError("db_pool_min_size must not exceed db_pool_max_size")
        if self.environment == "production" and self.debug:
            raise ValueError("debug mode must be disabled in production")
        if self.environment == "production" and not self.jwt_secret_key:
            raise ValueError("a production deployment must configure BBA_JWT_SECRET_KEY "
                             "(at least {} characters)".format(_MIN_JWT_SECRET_LENGTH))
        if self.environment == "production" and not self.cadence_enabled:
            raise ValueError("a production deployment must configure BBA_ORIGIN and BBA_PROFILE_KEY")
        if self.cadence_enabled:
            if not all((self.origin, self.profile_key, self.database_url, self.jwt_secret_key, self.model_path)):
                raise ValueError("Cadence requires origin, profile key, database, JWT secret and model path")
            origin = urlsplit(self.origin)
            if (not origin.hostname or origin.username is not None or origin.password is not None
                    or any((origin.path, origin.query, origin.fragment))
                    or self.origin not in self.cors_origins
                    or (origin.scheme != "https"
                        and not (origin.scheme == "http" and origin.hostname in ("localhost",)
                                 and self.environment != "production"))):
                raise ValueError("origin must be an allowed exact HTTPS origin, or http://localhost in development")
        if bool(self.google_client_id) != bool(self.google_client_secret):
            raise ValueError("Google sign-in needs both BBA_GOOGLE_CLIENT_ID and BBA_GOOGLE_CLIENT_SECRET")
        if self.api_origin:
            api = urlsplit(self.api_origin)
            if (not api.hostname or api.username is not None or api.password is not None
                    or any((api.path, api.query, api.fragment))
                    or api.scheme not in ("http", "https")
                    or (api.scheme != "https" and self.environment == "production")):
                raise ValueError("api_origin must be an exact origin (scheme://host[:port]); HTTPS in production")

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ.get
        fields = cls.__dataclass_fields__
        cors = tuple(origin.strip() for origin in env("BBA_CORS_ORIGINS", "").split(",") if origin.strip())

        def number(name, field_name):
            return int(env(name, str(fields[field_name].default)))

        return cls(
            app_name=env("BBA_APP_NAME", fields["app_name"].default),
            app_version=env("BBA_APP_VERSION", fields["app_version"].default),
            environment=env("BBA_ENVIRONMENT", fields["environment"].default),
            debug=_parse_bool(env("BBA_DEBUG", "false")),
            api_prefix=env("BBA_API_PREFIX", fields["api_prefix"].default),
            cors_origins=cors or fields["cors_origins"].default,
            log_level=env("BBA_LOG_LEVEL", "").strip().upper() or DEFAULT_LOG_LEVEL,
            database_url=env("BBA_DATABASE_URL", ""),
            jwt_secret_key=env("BBA_JWT_SECRET_KEY", ""),
            jwt_algorithm=env("BBA_JWT_ALGORITHM", DEFAULT_JWT_ALGORITHM),
            jwt_access_token_expire_minutes=number("BBA_JWT_ACCESS_TOKEN_EXPIRE_MINUTES",
                                                   "jwt_access_token_expire_minutes"),
            login_max_failures=number("BBA_LOGIN_MAX_FAILURES", "login_max_failures"),
            login_lockout_seconds=number("BBA_LOGIN_LOCKOUT_SECONDS", "login_lockout_seconds"),
            origin=env("BBA_ORIGIN", ""),
            api_origin=env("BBA_API_ORIGIN", "").strip().rstrip("/"),
            profile_key=env("BBA_PROFILE_KEY", ""),
            model_path=env("BBA_MODEL_PATH", DEFAULT_MODEL_PATH),
            policy_path=env("BBA_POLICY_PATH", ""),
            idle_timeout_seconds=number("BBA_IDLE_TIMEOUT_SECONDS", "idle_timeout_seconds"),
            evidence_max_age_seconds=number("BBA_EVIDENCE_MAX_AGE_SECONDS", "evidence_max_age_seconds"),
            inference_slots=number("BBA_INFERENCE_SLOTS", "inference_slots"),
            inference_queue_size=number("BBA_INFERENCE_QUEUE_SIZE", "inference_queue_size"),
            inference_timeout_ms=number("BBA_INFERENCE_TIMEOUT_MS", "inference_timeout_ms"),
            eager_model_load=_parse_bool(env("BBA_EAGER_MODEL_LOAD", "true")),
            metrics_enabled=_parse_bool(env("BBA_METRICS_ENABLED", "false")),
            sketch_cache_size=number("BBA_SKETCH_CACHE_SIZE", "sketch_cache_size"),
            db_pool_min_size=number("BBA_DB_POOL_MIN_SIZE", "db_pool_min_size"),
            db_pool_max_size=number("BBA_DB_POOL_MAX_SIZE", "db_pool_max_size"),
            db_pool_timeout_seconds=number("BBA_DB_POOL_TIMEOUT_SECONDS", "db_pool_timeout_seconds"),
            user_db_pool_max_size=number("BBA_USER_DB_POOL_MAX_SIZE", "user_db_pool_max_size"),
            research_mode=_parse_bool(env("BBA_RESEARCH_MODE", "false")),
            google_client_id=env("BBA_GOOGLE_CLIENT_ID", "").strip(),
            google_client_secret=env("BBA_GOOGLE_CLIENT_SECRET", "").strip(),
            admin_usernames=tuple(name.strip() for name in env("BBA_ADMIN_USERNAMES", "").split(",") if name.strip()),
        )

    def __repr__(self) -> str:
        parts = []
        for name in self.__dataclass_fields__:
            value = getattr(self, name)
            parts.append(f"{name}=<redacted>" if name in _SECRET_FIELDS and value else f"{name}={value!r}")
        return "{}({})".format(type(self).__name__, ", ".join(parts))

    __str__ = __repr__


__all__ = ["Settings"]
