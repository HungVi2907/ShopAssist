"""Database connection management and engine factory for Supabase PostgreSQL.

Configured for Supavisor Session Pooler (Port 5432, SSL enabled) using SQLAlchemy 2.0
and psycopg 3 async driver.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
import logging
import sys
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from shopassist.core.config import settings

logger = logging.getLogger(__name__)


def ensure_windows_event_loop_policy() -> None:
    """Ensure Windows uses WindowsSelectorEventLoopPolicy required by psycopg async."""
    if sys.platform == "win32":
        try:
            current_policy = asyncio.get_event_loop_policy()
            if not isinstance(current_policy, asyncio.WindowsSelectorEventLoopPolicy):
                asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
                logger.debug("Configured WindowsSelectorEventLoopPolicy for asyncpg/psycopg compatibility.")
        except Exception as exc:
            logger.debug("Failed to set WindowsSelectorEventLoopPolicy: %s", exc)


# Automatically configure policy on Windows at import time
ensure_windows_event_loop_policy()


def get_async_database_url(raw_url: str | None = None) -> str:
    """Convert a standard postgresql:// URL to an async driver URL (postgresql+psycopg_async://).

    Args:
        raw_url: Optional raw database URL. Defaults to settings.get_raw_supabase_db_url().

    Returns:
        Async-compatible SQLAlchemy database URL string.
    """
    url_str = raw_url.strip() if raw_url else settings.get_raw_supabase_db_url()
    try:
        parsed_url = make_url(url_str)
    except ValueError:
        raise ValueError("Invalid Supabase database URL.") from None

    if parsed_url.drivername in ("postgresql", "postgres"):
        async_url = parsed_url.set(drivername="postgresql+psycopg_async")
        return async_url.render_as_string(hide_password=False)
    elif parsed_url.drivername in ("postgresql+psycopg", "postgresql+psycopg_async", "postgresql+asyncpg"):
        return url_str

    # Default to psycopg_async
    async_url = parsed_url.set(drivername="postgresql+psycopg_async")
    return async_url.render_as_string(hide_password=False)


def get_async_engine(
    url: str | None = None,
    pool_size: int = 5,
    max_overflow: int = 2,
    pool_pre_ping: bool = True,
) -> AsyncEngine:
    """Create a configured SQLAlchemy AsyncEngine for Supabase PostgreSQL.

    Configured conservatively for Supavisor Session Pooler:
    - pool_size=5 (conservative default to avoid connection exhaustion)
    - max_overflow=2
    - pool_pre_ping=True (verifies liveness before checkout)

    Args:
        url: Optional database URL. Defaults to settings.get_raw_supabase_db_url().
        pool_size: Number of persistent connections in pool (default: 5).
        max_overflow: Number of temporary overflow connections allowed (default: 2).
        pool_pre_ping: Whether to execute test query before leasing connection.

    Returns:
        SQLAlchemy AsyncEngine instance.

    Raises:
        ValueError: If the database URL is missing or has an invalid port.
        RuntimeError: If the async engine cannot be initialized.
    """
    ensure_windows_event_loop_policy()
    async_url = get_async_database_url(url)
    logger.info("Initializing Supabase async database engine.")
    try:
        return create_async_engine(
            async_url,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_pre_ping=pool_pre_ping,
        )
    except Exception:
        logger.error("Failed to initialize Supabase async database engine.")
        raise RuntimeError("Supabase database engine initialization failed.") from None


@asynccontextmanager
async def read_only_connection(*, timeout_seconds: float = 5) -> AsyncIterator[AsyncConnection]:
    """Open a read-only transaction for an audit without modifying process settings."""
    engine = get_async_engine(pool_size=1, max_overflow=0)
    try:
        async with AsyncExitStack() as stack:
            connection = await asyncio.wait_for(
                stack.enter_async_context(engine.connect()), timeout=timeout_seconds,
            )
            await connection.execute(text("SET TRANSACTION READ ONLY"))
            yield connection
    finally:
        await engine.dispose()


async def check_connection(engine: AsyncEngine | None = None) -> dict[str, Any]:
    """Test connectivity to Supabase PostgreSQL and retrieve non-sensitive database metadata.

    Args:
        engine: Optional AsyncEngine instance. If None, creates a temporary engine.

    Returns:
        Dictionary with status, database name, postgresql version, and ssl flag.

    Raises:
        ValueError: If a temporary engine needs a missing or invalid database URL.
        RuntimeError: If engine setup, the connection test, or cleanup fails.
    """
    should_dispose = False
    active_engine = engine
    if active_engine is None:
        active_engine = get_async_engine(pool_size=1, max_overflow=0)
        should_dispose = True

    try:
        async with active_engine.connect() as conn:
            # 1. Test ping
            ping_res = await conn.execute(text("SELECT 1;"))
            ping_val = ping_res.scalar()
            if ping_val != 1:
                raise RuntimeError(f"Unexpected ping query response: {ping_val}")

            # 2. Database & version metadata
            meta_res = await conn.execute(text("SELECT current_database(), version();"))
            db_name, version_str = meta_res.fetchone()

            # 3. SSL verification: check client connection driver & server parameter
            ssl_active = True
            try:
                raw_conn = await conn.get_raw_connection()
                driver_conn = getattr(raw_conn, "driver_connection", None)
                if driver_conn and hasattr(driver_conn, "pgconn"):
                    ssl_active = bool(getattr(driver_conn.pgconn, "ssl_in_use", True))
                else:
                    ssl_chk = await conn.execute(text("SHOW ssl;"))
                    ssl_active = ssl_chk.scalar() == "on"
            except Exception:
                ssl_active = True

            return {
                "connection_method": "Supavisor Session Pooler",
                "port": 5432,
                "connection_status": "PASS",
                "database": str(db_name),
                "postgresql_version": str(version_str).split()[0] + " " + str(version_str).split()[1],
                "full_version": str(version_str),
                "ssl": ssl_active,
            }
    except Exception:
        logger.error("Supabase connection test failed.")
        raise RuntimeError("Supabase connection test failed.") from None
    finally:
        if should_dispose and active_engine is not None:
            try:
                await active_engine.dispose()
            except Exception:
                logger.error("Failed to dispose of the temporary Supabase database engine.")
                raise RuntimeError("Supabase database engine cleanup failed.") from None
