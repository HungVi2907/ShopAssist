"""Session resolution and user concurrency management for Telegram Bot (Phase 16)."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from telegram import Update

logger = logging.getLogger(__name__)
UpdateOrder = tuple[int, int]


def update_order(update: Update) -> UpdateOrder:
    # Telegram may restart its update ID sequence after a quiet week.
    return int(update.effective_message.date.timestamp()), update.update_id


class BotSessionManager:
    """Manages chat-level session continuity, session rotation, and per-user concurrency locks."""

    def __init__(self, db_path: Path | None = None, *, bot_id: str = "") -> None:
        self._sessions: dict[int, str] = {}
        self._resets: dict[int, UpdateOrder] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self._last_active: dict[int, float] = {}
        self._in_flight: dict[int, int] = {}
        self._bot_id = bot_id
        self._database: sqlite3.Connection | None = None
        if db_path is not None:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(db_path)
            try:
                with connection:
                    connection.execute("""
                        CREATE TABLE IF NOT EXISTS chat_sessions (
                            bot_id TEXT NOT NULL,
                            chat_id INTEGER NOT NULL,
                            session_id TEXT NOT NULL,
                            reset_at INTEGER,
                            reset_update_id INTEGER,
                            PRIMARY KEY (bot_id, chat_id)
                        )
                    """)
            except BaseException:
                connection.close()
                raise
            self._database = connection

    def close(self) -> None:
        if self._database is not None:
            self._database.close()
            self._database = None

    def _load_session(self, chat_id: int) -> None:
        if chat_id in self._sessions or self._database is None:
            return
        row = self._database.execute(
            "SELECT session_id, reset_at, reset_update_id FROM chat_sessions WHERE bot_id = ? AND chat_id = ?",
            (self._bot_id, chat_id),
        ).fetchone()
        if row is not None:
            session_id, reset_at, reset_update_id = row
            self._sessions[chat_id] = session_id
            if reset_at is not None:
                self._resets[chat_id] = (reset_at, reset_update_id)

    def _save_session(self, chat_id: int, session_id: str, reset_order: UpdateOrder | None = None) -> None:
        if self._database is not None:
            reset_at, reset_update_id = reset_order or (None, None)
            with self._database:
                self._database.execute("""
                    INSERT INTO chat_sessions (bot_id, chat_id, session_id, reset_at, reset_update_id)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT (bot_id, chat_id) DO UPDATE SET
                        session_id = excluded.session_id,
                        reset_at = excluded.reset_at,
                        reset_update_id = excluded.reset_update_id
                """, (self._bot_id, chat_id, session_id, reset_at, reset_update_id))
        self._sessions[chat_id] = session_id
        if reset_order is not None:
            self._resets[chat_id] = reset_order

    def get_session_id(self, chat_id: int) -> str:
        """Resolve current session ID for a chat, generating a stable UUID token if new."""
        self._load_session(chat_id)
        self._last_active[chat_id] = time.time()
        if chat_id not in self._sessions:
            self._save_session(chat_id, "tg_" + uuid.uuid4().hex)
            logger.debug("Initialized opaque bot session.")
        return self._sessions[chat_id]

    def is_after_reset(self, chat_id: int, order: UpdateOrder) -> bool:
        self._load_session(chat_id)
        reset_order = self._resets.get(chat_id)
        return reset_order is None or order > reset_order

    def reset_session(self, chat_id: int, *, order: UpdateOrder | None = None) -> str:
        """Rotate session identifier for a chat, providing a clean conversation context."""
        self._load_session(chat_id)
        new_session_id = "tg_" + uuid.uuid4().hex
        self._save_session(chat_id, new_session_id, order or self._resets.get(chat_id))
        self._last_active[chat_id] = time.time()
        logger.info("Rotated opaque bot session.")
        return new_session_id

    def get_lock(self, chat_id: int) -> asyncio.Lock:
        """Retrieve or create an asyncio.Lock for the specified chat to prevent race conditions."""
        if chat_id not in self._locks:
            self._locks[chat_id] = asyncio.Lock()
        return self._locks[chat_id]

    @asynccontextmanager
    async def ordered_chat(self, chat_id: int) -> AsyncIterator[None]:
        self._in_flight[chat_id] = self._in_flight.get(chat_id, 0) + 1
        try:
            async with self.get_lock(chat_id):
                yield
        finally:
            self._last_active[chat_id] = time.time()
            self._in_flight[chat_id] -= 1
            if not self._in_flight[chat_id]:
                del self._in_flight[chat_id]

    def prune_inactive(self, max_idle_seconds: float = 86400.0) -> int:
        """Evict idle chats from RAM while keeping any persisted session mapping."""
        now = time.time()
        expired = [
            cid for cid, last_seen in self._last_active.items()
            if now - last_seen > max_idle_seconds and cid not in self._in_flight
        ]
        for cid in expired:
            self._sessions.pop(cid, None)
            self._resets.pop(cid, None)
            self._locks.pop(cid, None)
            self._last_active.pop(cid, None)
        return len(expired)
