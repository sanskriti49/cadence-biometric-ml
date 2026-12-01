"""FastAPI application factory.

``create_app`` wires settings, CORS, request logging, structured errors,
health, account routes and, when configured, the Cadence routes. Nothing
here loads the model or opens a database connection eagerly.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.config import Settings
from backend.app.errors import install_exception_handlers
from backend.app.observability import RequestIdMiddleware, configure_logging
from backend.app.routes import auth, health, root

logger = logging.getLogger("backend.app.main")

_DESCRIPTION = (
    "Cadence keeps checking a signed-in session after the password. Typing and pointer rhythm are "
    "scored against the owner's enrolled profile; sustained mismatch or long inactivity restricts the "
    "session until the owner's passkey is verified. See docs/THREAT_MODEL.md for scope and limits."
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logger.info("%s v%s starting (environment=%s)", app.title, app.version, app.state.settings.environment)
    try:
        yield
    finally:
        cadence = getattr(app.state, "cadence", None)
        if cadence is not None:
            cadence.close()
    logger.info("%s v%s stopped", app.title, app.version)


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings if isinstance(settings, Settings) else Settings.from_env()
    configure_logging(settings.log_level, json_format=settings.environment != "development")
    app = FastAPI(title=settings.app_name, version=settings.app_version, description=_DESCRIPTION,
                  docs_url="/docs", redoc_url="/redoc", openapi_url="/openapi.json", lifespan=lifespan)
    app.state.settings = settings
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"], expose_headers=["Retry-After"])
    app.add_middleware(RequestIdMiddleware)
    install_exception_handlers(app)
    app.include_router(root.router)
    app.include_router(health.router)
    app.include_router(root.build_versioned_router(settings.api_prefix))
    app.include_router(health.build_versioned_router(settings.api_prefix))
    app.include_router(auth.build_versioned_router(settings.api_prefix))
    if settings.cadence_enabled:
        from backend.app.routes.cadence import install

        install(app, settings)
    return app


app = create_app()

__all__ = ["create_app", "lifespan"]
