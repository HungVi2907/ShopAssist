"""PostgreSQL checkpoints, retry records, and session locks shared by API workers."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from hashlib import sha256
from typing import Any

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection, Error, sql
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from shopassist.api.config import APISettings
from shopassist.api.exceptions import TurnConflictException

logger = logging.getLogger(__name__)
_CONNECTION_OPTIONS = {"autocommit": True, "row_factory": dict_row, "connect_timeout": 5, "prepare_threshold": None}


def _dsn(settings: APISettings) -> str:
    dsn = settings.api_checkpoint_postgres_dsn
    if dsn is None or not dsn.get_secret_value().strip():
        raise ValueError("API_CHECKPOINT_POSTGRES_DSN is required for PostgreSQL checkpointing.")
    return dsn.get_secret_value()


def _lock_key(schema: str, purpose: str, session_id: str = "") -> int:
    digest = sha256(f"shopassist:{schema}:{purpose}:{session_id}".encode()).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


async def _set_schema(connection: AsyncConnection[DictRow], schema: str) -> None:
    await connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))


async def setup_postgres_checkpoints(settings: APISettings) -> None:
    """Apply schema migrations explicitly before starting an API worker."""
    schema = settings.api_checkpoint_postgres_schema
    async with await AsyncConnection.connect(_dsn(settings), **_CONNECTION_OPTIONS) as connection:
        await connection.execute("SELECT pg_advisory_lock(%s)", (_lock_key(schema, "migration"),))
        await connection.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
        await _set_schema(connection, schema)
        await AsyncPostgresSaver(connection).setup()
        async with connection.transaction():
            await connection.execute("""
                CREATE TABLE IF NOT EXISTS shopassist_sessions (
                    session_id text PRIMARY KEY,
                    expires_at timestamptz NOT NULL
                )
            """)
            await connection.execute("""
                CREATE INDEX IF NOT EXISTS shopassist_sessions_expires_at_idx ON shopassist_sessions (expires_at)
            """)
            await connection.execute("""
                CREATE TABLE IF NOT EXISTS shopassist_turns (
                    session_id text NOT NULL REFERENCES shopassist_sessions (session_id) ON DELETE CASCADE,
                    turn_id text NOT NULL,
                    fingerprint text NOT NULL,
                    response jsonb,
                    PRIMARY KEY (session_id, turn_id)
                )
            """)


class PostgresSession:
    """A session with exclusive access on a single PostgreSQL connection."""

    def __init__(self, connection: AsyncConnection[DictRow], session_id: str) -> None:
        self.connection = connection
        self.session_id = session_id
        self.saver = AsyncPostgresSaver(connection)

    async def bind_turn(self, turn_id: str, fingerprint: str) -> dict[str, Any] | None:
        key = (self.session_id, turn_id)
        cursor = await self.connection.execute(
            "SELECT fingerprint, response FROM shopassist_turns WHERE session_id = %s AND turn_id = %s", key,
        )
        entry = await cursor.fetchone()
        if entry is not None:
            if entry["fingerprint"] != fingerprint:
                raise TurnConflictException()
            return entry["response"]
        await self.connection.execute(
            "INSERT INTO shopassist_turns (session_id, turn_id, fingerprint) VALUES (%s, %s, %s)",
            (*key, fingerprint),
        )
        return None

    async def complete_turn(self, turn_id: str, response: dict[str, Any]) -> None:
        await self.connection.execute(
            "UPDATE shopassist_turns SET response = %s WHERE session_id = %s AND turn_id = %s",
            (Jsonb(response), self.session_id, turn_id),
        )


class PostgresCheckpointStore:
    def __init__(self, settings: APISettings) -> None:
        self._schema = settings.api_checkpoint_postgres_schema
        self._ttl_seconds = settings.api_session_ttl_seconds
        self._pool = AsyncConnectionPool(
            _dsn(settings), kwargs=_CONNECTION_OPTIONS, configure=self._configure,
            min_size=1, max_size=settings.api_checkpoint_postgres_pool_size,
            timeout=settings.api_request_timeout_seconds, open=False,
        )
        self._cleanup: asyncio.Task[None] | None = None

    async def _configure(self, connection: AsyncConnection[DictRow]) -> None:
        await _set_schema(connection, self._schema)

    async def open(self) -> None:
        try:
            await self._pool.open(wait=True, timeout=5)
            async with self._pool.connection() as connection:
                cursor = await connection.execute("SELECT max(v) AS version FROM checkpoint_migrations")
                version = (await cursor.fetchone())["version"]
                if version is None or version < len(AsyncPostgresSaver.MIGRATIONS) - 1:
                    raise RuntimeError("PostgreSQL checkpoint schema needs migration.")
                await connection.execute("SELECT session_id, expires_at FROM shopassist_sessions LIMIT 0")
                await connection.execute("SELECT session_id, turn_id, fingerprint, response FROM shopassist_turns LIMIT 0")
                await AsyncPostgresSaver(connection).aget_tuple({"configurable": {"thread_id": "", "checkpoint_ns": ""}})
        except PoolTimeout:
            raise RuntimeError("Could not connect to the PostgreSQL checkpoint database.") from None
        except (Error, RuntimeError):
            raise RuntimeError(
                "PostgreSQL checkpoint startup failed. Verify database access and run the checkpoint schema setup.",
            ) from None
        self._cleanup = asyncio.create_task(self._prune_periodically())

    async def close(self) -> None:
        try:
            if self._cleanup is not None:
                self._cleanup.cancel()
                with suppress(asyncio.CancelledError):
                    await self._cleanup
        finally:
            await self._pool.close()

    @asynccontextmanager
    async def session(self, session_id: str) -> AsyncIterator[PostgresSession]:
        async with self._pool.connection() as connection:
            async with self._lock(connection, session_id):
                session = PostgresSession(connection, session_id)
                await self._expire(session)
                await self._touch(session)
                yield session
                await self._touch(session)

    @asynccontextmanager
    async def _lock(
        self, connection: AsyncConnection[DictRow], session_id: str, *, wait: bool = True,
    ) -> AsyncIterator[bool]:
        key = _lock_key(self._schema, "session", session_id)
        acquired = False
        try:
            if wait:
                await connection.execute("SELECT pg_advisory_lock(%s)", (key,))
                acquired = True
            else:
                cursor = await connection.execute("SELECT pg_try_advisory_lock(%s) AS acquired", (key,))
                acquired = (await cursor.fetchone())["acquired"]
            yield acquired
        except asyncio.CancelledError:
            # A cancelled acquisition or checkpoint write can still be in flight. Closing
            # the connection releases the lock only after PostgreSQL resolves that work.
            await connection.close()
            raise
        finally:
            if acquired and not connection.closed:
                try:
                    await connection.execute("SELECT pg_advisory_unlock(%s)", (key,))
                except BaseException:
                    await connection.close()
                    raise

    async def _touch(self, session: PostgresSession) -> None:
        await session.connection.execute("""
            INSERT INTO shopassist_sessions (session_id, expires_at)
            VALUES (%s, clock_timestamp() + %s * interval '1 second')
            ON CONFLICT (session_id) DO UPDATE SET expires_at = EXCLUDED.expires_at
            """, (session.session_id, self._ttl_seconds))

    async def _expire(self, session: PostgresSession) -> bool:
        async with session.connection.transaction():
            cursor = await session.connection.execute("""
                DELETE FROM shopassist_sessions
                 WHERE session_id = %s AND expires_at <= clock_timestamp()
                 RETURNING session_id
                """, (session.session_id,))
            if await cursor.fetchone() is None:
                return False
            await session.saver.adelete_thread(session.session_id)
        return True

    async def prune_expired(self) -> int:
        async with self._pool.connection() as connection:
            cursor = await connection.execute("""
                SELECT session_id FROM shopassist_sessions
                 WHERE expires_at <= clock_timestamp()
                 ORDER BY expires_at LIMIT 128
                """)
            removed = 0
            for row in await cursor.fetchall():
                session_id = row["session_id"]
                async with self._lock(connection, session_id, wait=False) as acquired:
                    if acquired and await self._expire(PostgresSession(connection, session_id)):
                        removed += 1
            return removed

    async def _prune_periodically(self) -> None:
        while True:
            try:
                await self.prune_expired()
            except (Error, PoolTimeout) as exc:
                logger.warning("PostgreSQL checkpoint cleanup failed (%s).", type(exc).__name__)
            await asyncio.sleep(max(1, min(self._ttl_seconds, 60)))


def main() -> None:
    from shopassist.api.config import get_api_settings
    from shopassist.db.connection import ensure_windows_event_loop_policy

    ensure_windows_event_loop_policy()
    try:
        asyncio.run(setup_postgres_checkpoints(get_api_settings()))
    except Error:
        raise SystemExit("PostgreSQL checkpoint setup failed. Verify the DSN and schema permissions.") from None
    print("PostgreSQL checkpoint schema is ready.")


if __name__ == "__main__":
    main()
