"""Run the ShopAssist Telegram advisory bot."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from shopassist.bot.telegram_bot import build_bot  # noqa: E402


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    application = build_bot()
    application.run_polling(allowed_updates=["message", "callback_query"])
