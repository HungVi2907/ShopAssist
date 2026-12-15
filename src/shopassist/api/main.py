"""FastAPI application factory and lifecycle management for ShopAssist V3."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from typing import AsyncGenerator
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from shopassist.api.config import APISettings, get_api_settings
from shopassist.api.exceptions import register_exception_handlers
from shopassist.api.middleware.request_context import RequestContextMiddleware
from shopassist.api.routes import health
from shopassist.api.routes import advice
from shopassist.db.connection import ensure_windows_event_loop_policy, get_async_engine
from shopassist.advice.gateway import build_v3_modal_gateway, warm_v3_modal_gateway
from shopassist.advice.session_store import SessionStore
from shopassist.advice.llm_tasks import LLMTasks
from shopassist.advice.orchestrator import AdvisoryOrchestrator
from shopassist.llm_gateway.config import GatewaySettings

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage V3 application startup and clean shutdown."""
    settings = getattr(app.state, "settings", None) or get_api_settings()
    engine = None
    app.state.gateway = None
    app.state.session_store = None
    app.state.orchestrator = None
    try:
        ensure_windows_event_loop_policy()
        if getattr(app.state, "engine", None) is None:
            try:
                engine = get_async_engine()
                app.state.engine = engine
            except Exception as exc:
                logger.warning("Database engine initialization skipped: %s", type(exc).__name__)
                app.state.engine = None
        if app.state.engine is not None:
            try:
                gateway_settings = GatewaySettings()
                if gateway_settings.enabled:
                    app.state.gateway = build_v3_modal_gateway(gateway_settings)
                    warmed = await warm_v3_modal_gateway(app.state.gateway, timeout_seconds=150.0)
                    if not warmed:
                        logger.warning("Modal vLLM warm-up did not succeed before API startup")
                    store = SessionStore(app.state.engine, settings.api_session_ttl_seconds)
                    app.state.session_store = store
                    app.state.orchestrator = AdvisoryOrchestrator(
                        app.state.engine, store, LLMTasks(app.state.gateway, timeout_seconds=settings.api_request_timeout_seconds)
                    )
            except Exception as exc:
                logger.warning("V3 advisory runtime initialization skipped: %s", type(exc).__name__)
        yield
    finally:
        gateway = getattr(app.state, "gateway", None)
        if gateway is not None:
            await gateway.aclose()
        if engine is not None:
            await engine.dispose()


def create_app(settings: APISettings | None = None) -> FastAPI:
    """Create and configure the ShopAssist V3 FastAPI application."""
    resolved_settings = settings or get_api_settings()
    app = FastAPI(
        title="ShopAssist V3 Advisory API",
        version="3.0.0",
        description="Grounded Domain-Aware Product Advisory API.",
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.api_cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(advice.router)
    return app


app = create_app()
