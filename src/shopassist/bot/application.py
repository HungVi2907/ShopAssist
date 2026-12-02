"""Application factory and handler registration for ShopAssist Telegram Bot (Phase 16)."""

from __future__ import annotations

import logging
from telegram import Chat, Update
from telegram.ext import Application, ApplicationBuilder, ApplicationHandlerStop, TypeHandler, CommandHandler, MessageHandler, filters

from shopassist.bot.clients.recommendation import FastAPIRecommendationClient
from shopassist.bot.config import BotSettings, get_bot_settings
from shopassist.bot.handlers.commands import help_command, reset_command, start_command
from shopassist.bot.handlers.messages import handle_non_text_message, handle_text_message
from shopassist.bot.session import BotSessionManager, update_order

logger = logging.getLogger(__name__)


def _is_allowed_chat(chat: Chat | None, settings: BotSettings) -> bool:
    allowed = settings.bot_allowed_chat_ids
    return chat is not None and chat.type == "private" and (allowed is None or chat.id in allowed)


async def _restrict_private_chat(update,context):
    """Reject before any command, typing action or backend call; never reply to denied chats."""
    if not _is_allowed_chat(update.effective_chat, context.bot_data["settings"]):
        raise ApplicationHandlerStop


class _OrderedChatApplication(Application):
    async def process_update(self, update: object) -> None:
        if (
            not isinstance(update, Update)
            or update.effective_message is None
            or not _is_allowed_chat(update.effective_chat, self.bot_data["settings"])
        ):
            await super().process_update(update)
            return

        chat_id = update.effective_chat.id
        sessions: BotSessionManager = self.bot_data["session_manager"]
        async with sessions.ordered_chat(chat_id):
            if sessions.is_after_reset(chat_id, update_order(update)):
                await super().process_update(update)


async def _on_shutdown(app: Application) -> None:
    """Cleanly dispose shared resources on application shutdown."""
    logger.info("Closing ShopAssist Telegram Bot application resources...")
    client: FastAPIRecommendationClient | None = app.bot_data.get("api_client")
    sessions: BotSessionManager | None = app.bot_data.get("session_manager")
    try:
        if client:
            await client.aclose()
    finally:
        if sessions:
            sessions.close()
    logger.info("Bot application shutdown completed.")


async def _on_error(update,context):
    logger.error('Bot update failed (%s).',type(context.error).__name__)


def create_bot_application(
    settings: BotSettings | None = None,
    api_client: FastAPIRecommendationClient | None = None,
    session_manager: BotSessionManager | None = None,
) -> Application:
    """Build and configure the Telegram Application with all handlers and dependencies.

    Args:
        settings: Bot settings or loaded from environment if None.
        api_client: Custom HTTP client (e.g. for testing) or instantiated from settings.
        session_manager: Custom session manager or new instance.

    Returns:
        Configured telegram Application ready for polling or testing.
    """
    bot_settings = settings or get_bot_settings()

    app = (
        ApplicationBuilder()
        .token(bot_settings.telegram_bot_token)
        .application_class(_OrderedChatApplication)
        .concurrent_updates(16)
        .post_shutdown(_on_shutdown)
        .build()
    )

    if not session_manager:
        session_manager = BotSessionManager(
            bot_settings.bot_session_db_path, bot_id=bot_settings.telegram_bot_token.partition(":")[0],
        )
    if not api_client:
        api_client = FastAPIRecommendationClient(
            base_url=bot_settings.shopassist_api_url,
            timeout_seconds=bot_settings.bot_request_timeout_seconds,
        )

    # Store shared services in bot_data
    app.bot_data["settings"] = bot_settings
    app.bot_data["api_client"] = api_client
    app.bot_data["session_manager"] = session_manager
    app.add_error_handler(_on_error)
    app.add_handler(TypeHandler(Update,_restrict_private_chat),group=-1)

    # Register Command Handlers
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("reset", reset_command))

    # Register Message Handlers
    # Text messages (excluding commands)
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_message)
    )
    # Non-text messages (photos, stickers, audio, documents, voice)
    app.add_handler(
        MessageHandler(~filters.TEXT & ~filters.COMMAND, handle_non_text_message)
    )

    logger.info(
        "ShopAssist Telegram Bot configured (API Base: %s, Default Top-K: %d)",
        bot_settings.shopassist_api_url,
        bot_settings.bot_default_top_k,
    )

    return app
