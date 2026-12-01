"""Request-scoped dependencies. Each ``create_app()`` gets its own repositories on ``app.state``."""

from __future__ import annotations

from threading import Lock
from typing import Any

from fastapi import Request

from backend.app.config import Settings
from backend.app.repositories.memory_user_repository import InMemoryUserRepository
from backend.app.repositories.postgres_user_repository import PostgresUserRepository
from backend.app.repositories.user_repository import UserRepository

_user_init_lock = Lock()


def get_settings(request: Request) -> Settings:
    settings: Any = getattr(request.app.state, "settings", None)
    return settings if isinstance(settings, Settings) else Settings()


def get_user_repository(request: Request) -> UserRepository:
    """PostgreSQL when ``BBA_DATABASE_URL`` is set, otherwise in memory (tests only). Never connects eagerly."""
    repository = getattr(request.app.state, "user_repository", None)
    if repository is None:
        with _user_init_lock:
            repository = getattr(request.app.state, "user_repository", None)
            if repository is None:
                settings = get_settings(request)
                repository = (PostgresUserRepository.from_settings(settings)
                              if settings.database_url else InMemoryUserRepository())
                request.app.state.user_repository = repository
    return repository


__all__ = ["get_settings", "get_user_repository"]
