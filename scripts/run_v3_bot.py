"""Run the ShopAssist V3 Telegram advisory bot."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from shopassist.bot.v3 import build_v3_bot  # noqa: E402


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    application = build_v3_bot()
    bot_client = application.bot_data["v3_client"]
    application.run_polling(allowed_updates=["message"], post_shutdown=lambda _app: bot_client.close())
