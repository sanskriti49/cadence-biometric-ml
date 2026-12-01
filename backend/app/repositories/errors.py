"""Storage errors and helpers. Messages never contain SQL, URLs, credentials or behavioral data."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.app.errors import AppError


class DatabaseUnavailableError(AppError):
    """The database cannot be reached or is not configured."""

    def __init__(self, message: str = "Storage is temporarily unavailable.") -> None:
        super().__init__(code="database_unavailable", message=message, status_code=503)


class DatabaseOperationError(AppError):
    """A database operation failed for an unknown reason."""

    def __init__(self, message: str = "Storage failed.") -> None:
        super().__init__(code="database_error", message=message, status_code=500)


def iso_timestamp(value: Any) -> str:
    """Render timestamps consistently (UTC ISO-8601) across database time zones."""
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(timezone.utc).isoformat()
    iso = getattr(value, "isoformat", None)
    return iso() if iso else str(value)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_unique_violation(exc: BaseException) -> bool:
    from psycopg.errors import UniqueViolation  # lazy

    return isinstance(exc, UniqueViolation)


def raise_for_database_error(exc: BaseException) -> None:
    """Translate a driver exception into a structured domain error."""
    import psycopg  # lazy

    if isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError)):
        raise DatabaseUnavailableError() from None
    raise DatabaseOperationError() from None


__all__ = ["DatabaseOperationError", "DatabaseUnavailableError", "is_unique_violation", "iso_timestamp",
           "raise_for_database_error", "utc_now"]
