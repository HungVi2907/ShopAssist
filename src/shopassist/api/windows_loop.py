"""Selector event-loop factory for async psycopg on Windows with Uvicorn 0.49+."""

from __future__ import annotations

import asyncio
import sys


def selector_loop_factory(use_subprocess: bool = False) -> asyncio.AbstractEventLoop:
    """Create a loop compatible with psycopg's async protocol implementation."""
    if sys.platform == "win32":
        return asyncio.SelectorEventLoop()
    if use_subprocess:
        return asyncio.SelectorEventLoop()
    return asyncio.new_event_loop()
