"""Run the V3 FastAPI app with an event loop compatible with psycopg async."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

# Uvicorn creates its event loop before importing an app by dotted path. Set
# the Windows policy here, before uvicorn.run() creates that loop.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from shopassist.api.config import get_api_settings  # noqa: E402
import uvicorn  # noqa: E402


def main() -> None:
    settings = get_api_settings()
    uvicorn.run(
        "shopassist.api.main:app",
        host=settings.api_host,
        port=settings.api_port,
        log_level=settings.api_log_level.lower(),
        loop="shopassist.api.windows_loop:selector_loop_factory",
    )


if __name__ == "__main__":
    main()
