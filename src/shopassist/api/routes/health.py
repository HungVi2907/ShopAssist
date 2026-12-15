"""Health and readiness endpoints for ShopAssist V3 API."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Health & Readiness"])

DATABASE_PROBE_TIMEOUT_SECONDS = 5.0


class LivenessResponse(BaseModel):
    status: str


class HealthResponse(BaseModel):
    status: str
    components: dict[str, str]
    timestamp: str


async def _probe_database(engine: AsyncEngine) -> bool:
    """Check checkout, connection establishment, and a minimal query together."""
    async with engine.connect() as conn:
        result = await conn.execute(text("SELECT 1;"))
        return result.scalar() == 1


@router.get(
    "/health/live",
    response_model=LivenessResponse,
    summary="Liveness Probe",
    description="Lightweight endpoint returning process liveness status.",
)
async def check_liveness() -> LivenessResponse:
    """Liveness probe to verify process is alive."""
    return LivenessResponse(status="alive")


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Health & Readiness Check",
    description="Readiness check verifying database connectivity and LLM Gateway configuration.",
)
async def check_health(request: Request) -> JSONResponse:
    """Check readiness of ShopAssist V3 backend components."""
    components: dict[str, str] = {}
    is_healthy = True

    engine: AsyncEngine | None = getattr(request.app.state, "engine", None)
    if engine is not None:
        try:
            ready = await asyncio.wait_for(
                _probe_database(engine), timeout=DATABASE_PROBE_TIMEOUT_SECONDS
            )
            components["database"] = "healthy" if ready else "degraded"
            if not ready:
                is_healthy = False
        except Exception as exc:
            logger.warning("Health check DB probe failed: %s", type(exc).__name__)
            components["database"] = "unhealthy"
            is_healthy = False
    else:
        components["database"] = "uninitialized"
        is_healthy = False

    gateway = getattr(request.app.state, "gateway", None)
    components["llm_gateway"] = "configured" if gateway is not None else "unconfigured"

    status_code = status.HTTP_200_OK if is_healthy else status.HTTP_503_SERVICE_UNAVAILABLE
    payload = HealthResponse(
        status="healthy" if is_healthy else "degraded",
        components=components,
        timestamp=datetime.now(timezone.utc).isoformat(),
    )
    return JSONResponse(status_code=status_code, content=payload.model_dump())
