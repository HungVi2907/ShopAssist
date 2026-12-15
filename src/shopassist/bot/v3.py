"""Telegram V3 advisory client for one-product selection and follow-up turns."""

from __future__ import annotations

import logging
import re

import httpx
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from shopassist.bot.config import BotSettings, get_bot_settings


logger = logging.getLogger(__name__)
REFERENCE_PATTERN = re.compile(r"https?://[^\s<>]+|\b[A-Fa-f0-9]{24,64}\b")


class V3TelegramBot:
    def __init__(self, settings: BotSettings):
        self.settings = settings
        self.client = httpx.AsyncClient(base_url=settings.shopassist_api_url, timeout=settings.bot_request_timeout_seconds)

    @staticmethod
    def _shopper(update: Update):
        return {"chat_id":update.effective_chat.id,"user_id":update.effective_user.id}

    async def _api(self, method, path, **kwargs):
        response = await self.client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await update.effective_message.reply_text("Send a product ID or URL followed by your question, or select a product first and then ask.")

    async def new(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        context.user_data.pop("session_id", None)
        context.user_data["requires_selection"] = True
        await update.effective_message.reply_text("Ready for a new product. Send its catalog ID or product URL.")

    async def select(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not context.args:
            await update.effective_message.reply_text("Usage: /select <product ID or URL>")
            return
        ref = " ".join(context.args)
        try:
            result = await self._api("POST", "/v3/advice/sessions", json={"shopper":self._shopper(update),"product_ref":ref})
            context.user_data["session_id"] = result["session_id"]
            context.user_data.pop("requires_selection", None)
            await update.effective_message.reply_text(f"Selected: {result['product']['product_name']} ({result['product']['category']}). What would you like to know?")
        except httpx.HTTPStatusError as exc:
            await update.effective_message.reply_text(f"Could not select product: {exc.response.text[:300]}")
        except httpx.HTTPError:
            await update.effective_message.reply_text("ShopAssist API is temporarily unavailable. Please retry.")

    async def message(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        message = update.effective_message.text or ""
        shopper = self._shopper(update)
        match = REFERENCE_PATTERN.search(message)
        try:
            if match:
                reference = match.group(0).rstrip(".,)")
                question = (message[:match.start()] + " " + message[match.end():]).strip(" \n,;:-")
                key = f"telegram:{update.effective_chat.id}:{update.effective_message.message_id}"
                if question:
                    result = await self._api("POST", "/v3/advice/open-and-ask", json={
                        "shopper":shopper,"product_ref":reference,"message":question,"request_key":key})
                    context.user_data["session_id"] = result["session_id"]
                    context.user_data.pop("requires_selection", None)
                    await update.effective_message.reply_text(result["turn"]["reply_text"])
                else:
                    result = await self._api("POST", "/v3/advice/sessions", json={"shopper":shopper,"product_ref":reference})
                    context.user_data["session_id"] = result["session_id"]
                    context.user_data.pop("requires_selection", None)
                    await update.effective_message.reply_text(f"Selected: {result['product']['product_name']}. Ask me a question about it.")
                return
            session_id = context.user_data.get("session_id")
            if context.user_data.get("requires_selection"):
                await update.effective_message.reply_text("Choose a product first using /select <product ID or URL>.")
                return
            if not session_id:
                current = await self._api("GET", "/v3/advice/sessions/current", params=shopper)
                session_id = current["session_id"]
                context.user_data["session_id"] = session_id
            key = f"telegram:{update.effective_chat.id}:{update.effective_message.message_id}"
            result = await self._api("POST", f"/v3/advice/sessions/{session_id}/turns", json={
                "shopper":shopper,"request_key":key,"message":message})
            await update.effective_message.reply_text(result["turn"]["reply_text"])
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                context.user_data.pop("session_id", None)
                await update.effective_message.reply_text("Select a supported product first using /select <product ID or URL>.")
            else:
                await update.effective_message.reply_text(f"ShopAssist could not process the request: {exc.response.text[:300]}")
        except httpx.HTTPError:
            await update.effective_message.reply_text("ShopAssist API is temporarily unavailable. Please retry.")

    async def close(self):
        await self.client.aclose()


def build_v3_bot(settings: BotSettings | None = None) -> Application:
    resolved = settings or get_bot_settings()
    # HTTP request logs include the Telegram bot token in their URL path.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    bot = V3TelegramBot(resolved)
    application = Application.builder().token(resolved.telegram_bot_token).post_shutdown(
        lambda _application: bot.close()
    ).build()
    application.bot_data["v3_client"] = bot
    application.add_handler(CommandHandler("start", bot.start))
    application.add_handler(CommandHandler("new", bot.new))
    application.add_handler(CommandHandler("select", bot.select))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, bot.message))
    return application
