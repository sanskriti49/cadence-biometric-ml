"""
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
from starlette.datastructures import MutableHeaders

from backend.app.auth.dpop import NonceIssuer
from backend.app.config import Settings
from backend.app.errors import install_exception_handlers
from backend.app.observability import MetricsRegistry, RequestIdMiddleware, configure_logging
from backend.app.routes import auth, health, root

logger = logging.getLogger("backend.app.main")

_DESCRIPTION = (
    "Cadence keeps checking a signed-in session after the password. Typing and pointer rhythm are "
    "scored against the owner's enrolled profile; sustained mismatch or long inactivity restricts the "
    "session until the owner's passkey is verified. See docs/THREAT_MODEL.md for scope and limits."
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = app.state.settings
    logger.info("%s v%s starting (environment=%s)", app.title, app.version, settings.environment)
    cadence = getattr(app.state, "cadence", None)
    if cadence is not None and hasattr(cadence, "encrypt_saved_notes"):
        cadence.encrypt_saved_notes()
    if cadence is not None and getattr(settings, "eager_model_load", True):
        warmup = getattr(cadence.scoring, "warmup", None)
        if callable(warmup):
            warmup()
    try:
        yield
    finally:
        cadence = getattr(app.state, "cadence", None)
        if cadence is not None:
            cadence.close()
        user_repo = getattr(app.state, "user_repository", None)
        if user_repo is not None and hasattr(user_repo, "close"):
            user_repo.close()
    logger.info("%s v%s stopped", app.title, app.version)


class DPoPNonceMiddleware:
    """Attach a fresh server nonce (``DPoP-Nonce``) to every API response.

    Clients put the latest nonce into their next proof (RFC 9449 section 8), so
    proofs are fresh by the server's clock rather than the browser's. Nonces are
    stateless HMAC values, so issuing one costs a single hash.
    """

    def __init__(self, app, issuer: NonceIssuer, prefix: str) -> None:
        self.app = app
        self.issuer = issuer
        self.prefix = prefix.rstrip("/") + "/"

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith(self.prefix):
            await self.app(scope, receive, send)
            return

        async def send_with_nonce(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if "dpop-nonce" not in headers:
                    headers.append("DPoP-Nonce", self.issuer.issue())
            await send(message)

        await self.app(scope, receive, send_with_nonce)


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings if isinstance(settings, Settings) else Settings.from_env()
    configure_logging(settings.log_level, json_format=settings.environment != "development")
    app = FastAPI(title=settings.app_name, version=settings.app_version, description=_DESCRIPTION,
                  docs_url="/docs", redoc_url="/redoc", openapi_url="/openapi.json", lifespan=lifespan)
    app.state.settings = settings
    app.state.metrics = MetricsRegistry()
    app.state.dpop_nonces = NonceIssuer(settings.jwt_secret_key) if settings.jwt_secret_key else None
    if app.state.dpop_nonces is not None:
        app.add_middleware(DPoPNonceMiddleware, issuer=app.state.dpop_nonces, prefix=settings.api_prefix)
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"],
                       expose_headers=["Retry-After", "DPoP-Nonce", "WWW-Authenticate"])
    app.add_middleware(RequestIdMiddleware, metrics=app.state.metrics)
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

__all__ = ["DPoPNonceMiddleware", "create_app", "lifespan"]
