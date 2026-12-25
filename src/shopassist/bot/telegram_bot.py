"""Telegram advisory client for product selection, images, rich advice, and comparison."""

from __future__ import annotations

import logging
import re

import httpx
from telegram import InputMediaPhoto, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from shopassist.bot.config import BotSettings, get_bot_settings
from shopassist.bot.formatting import (
    NEW_PRODUCT_CALLBACK,
    build_product_keyboard,
    format_advice_reply,
    format_album_caption,
    format_comparison_card,
    format_error_message,
    format_one_shot_caption,
    format_product_card,
    format_welcome_message,
)
from shopassist.core.urls import http_url, primary_image_url

logger = logging.getLogger(__name__)
REFERENCE_PATTERN = re.compile(r"https?://[^\s<>]+|\b[A-Fa-f0-9]{24,64}\b")
COMPARISON_REFERENCE_PATTERN = re.compile(r"https?://[^\s<>]+|\b[A-Za-z0-9_-]{12,64}\b")
COMPARISON_STOP_WORDS = {"for", "about", "regarding", "when", "which", "what", "who", "is", "are", "under", "over", "with", "between"}
IMAGE_FETCH_TIMEOUT_SECONDS = 5.0


class ShopAssistTelegramBot:
    def __init__(self, settings: BotSettings):
        self.settings = settings
        self.client = httpx.AsyncClient(base_url=settings.shopassist_api_url, timeout=settings.bot_request_timeout_seconds)

    @staticmethod
    def _shopper(update: Update):
        return {"chat_id": update.effective_chat.id, "user_id": update.effective_user.id}

    async def _api(self, method, path, **kwargs):
        response = await self.client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _extract_image_url(product: dict) -> str | None:
        if url := http_url(product.get("image_url")):
            return url
        return primary_image_url(product.get("image"))

    async def _download_image_bytes(self, url: str) -> bytes | None:
        try:
            async with httpx.AsyncClient(timeout=IMAGE_FETCH_TIMEOUT_SECONDS, follow_redirects=True) as img_client:
                resp = await img_client.get(url, headers={"User-Agent": "ShopAssistBot/1.0"})
                resp.raise_for_status()
                content_type = resp.headers.get("content-type", "").lower()
                if content_type.startswith("image/") and resp.content:
                    return resp.content
        except Exception:
            logger.debug("Failed to download product image bytes from %s", url)
        return None

    async def _send_product_photo(self, update: Update, image_url: str | None, caption: str, reply_markup=None) -> None:
        """3-tier photo delivery: direct URL -> downloaded bytes -> HTML text card fallback."""
        message = update.effective_message
        if image_url:
            try:
                await message.reply_photo(
                    photo=image_url,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=reply_markup,
                )
                return
            except (TelegramError, httpx.HTTPError, RuntimeError):
                logger.debug("Telegram direct photo URL failed for %s; trying byte upload", image_url)

            image_bytes = await self._download_image_bytes(image_url)
            if image_bytes:
                try:
                    await message.reply_photo(
                        photo=image_bytes,
                        caption=caption,
                        parse_mode=ParseMode.HTML,
                        reply_markup=reply_markup,
                    )
                    return
                except (TelegramError, httpx.HTTPError, RuntimeError):
                    logger.debug("Telegram byte upload failed for %s; falling back to HTML card", image_url)

        await message.reply_text(
            caption,
            parse_mode=ParseMode.HTML,
            reply_markup=reply_markup,
        )

    async def _send_comparison_album(self, update: Update, products: list[dict]) -> bool:
        """Send a media group album for 2-5 products when at least 2 images are available."""
        items: list[tuple[int, dict, str]] = []
        for idx, product in enumerate(products[:5], 1):
            if url := self._extract_image_url(product):
                items.append((idx, product, url))
        if len(items) < 2:
            return False

        message = update.effective_message
        media = [
            InputMediaPhoto(media=url, caption=format_album_caption(idx, prod), parse_mode=ParseMode.HTML)
            for idx, prod, url in items
        ]
        try:
            await message.reply_media_group(media=media)
            return True
        except (TelegramError, httpx.HTTPError, RuntimeError):
            logger.debug("Direct media group failed; attempting byte download for comparison album")

        downloaded: list[InputMediaPhoto] = []
        for idx, prod, url in items:
            raw = await self._download_image_bytes(url)
            if raw:
                downloaded.append(
                    InputMediaPhoto(media=raw, caption=format_album_caption(idx, prod), parse_mode=ParseMode.HTML)
                )
        if len(downloaded) >= 2:
            try:
                await message.reply_media_group(media=downloaded)
                return True
            except (TelegramError, httpx.HTTPError, RuntimeError):
                logger.debug("Downloaded media group failed; falling back to text comparison card")
        return False

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await update.effective_message.reply_text(format_welcome_message(), parse_mode=ParseMode.HTML)

    async def new(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        context.user_data.pop("session_id", None)
        context.user_data.pop("session_products", None)
        context.user_data["requires_selection"] = True
        await update.effective_message.reply_text(
            "🔄 <b>Ready for a new product.</b>\nSend a catalog ID or product URL to begin.",
            parse_mode=ParseMode.HTML,
        )

    async def new_product_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()
        context.user_data.pop("session_id", None)
        context.user_data.pop("session_products", None)
        context.user_data["requires_selection"] = True
        await query.message.reply_text(
            "🔄 <b>Ready for a new product.</b>\nSend a catalog ID or product URL to begin.",
            parse_mode=ParseMode.HTML,
        )

    async def select(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not context.args:
            await update.effective_message.reply_text(
                "Usage: <code>/select &lt;product ID or URL&gt;</code>",
                parse_mode=ParseMode.HTML,
            )
            return
        ref = " ".join(context.args)
        try:
            result = await self._api("POST", "/advice/sessions", json={"shopper": self._shopper(update), "product_ref": ref})
            product = result["product"]
            products = result.get("products") or [product]
            context.user_data["session_id"] = result["session_id"]
            context.user_data["session_products"] = products
            context.user_data.pop("requires_selection", None)
            caption = format_product_card(product, prompt="What would you like to know about this product?")
            await self._send_product_photo(
                update,
                self._extract_image_url(product),
                caption,
                reply_markup=build_product_keyboard(products),
            )
        except httpx.HTTPStatusError as exc:
            await update.effective_message.reply_text(
                format_error_message("Could not select product", exc.response.text),
                parse_mode=ParseMode.HTML,
            )
        except httpx.HTTPError:
            await update.effective_message.reply_text(
                format_error_message("ShopAssist API is temporarily unavailable", "Please retry in a moment."),
                parse_mode=ParseMode.HTML,
            )

    async def compare(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        args = list(context.args)
        if "--" in args:
            divider = args.index("--")
            references = args[:divider]
            question = " ".join(args[divider + 1:]).strip()
        else:
            references = []
            remaining = list(args)
            while remaining and len(references) < 5:
                token = remaining[0].strip(",;")
                if token.casefold() in {"and", "vs", "versus"}:
                    remaining.pop(0)
                    continue
                if references and token.casefold() in COMPARISON_STOP_WORDS:
                    break
                if references and len(references) >= 2 and not self._looks_like_reference(token):
                    break
                if not references and not self._looks_like_reference(token) and len(remaining) < 2:
                    break
                references.append(token)
                remaining.pop(0)
            question = " ".join(remaining).strip()
        question = re.sub(r"^(?:for|about|regarding)\s+", "", question, flags=re.IGNORECASE).strip()
        await self._compare_products(update, context, references, question)

    @staticmethod
    def _looks_like_reference(token: str) -> bool:
        return bool(token.startswith(("http://", "https://")) or re.fullmatch(r"[A-Za-z0-9_-]{12,64}", token))

    async def _compare_products(self, update: Update, context: ContextTypes.DEFAULT_TYPE,
                                references: list[str], question: str):
        if not 2 <= len(references) <= 5:
            await update.effective_message.reply_text(
                "Usage: <code>/compare &lt;product 1&gt; &lt;product 2&gt; [product 3...] [-- question]</code> (2 to 5 products).",
                parse_mode=ParseMode.HTML,
            )
            return
        shopper = self._shopper(update)
        try:
            if question:
                key = f"telegram:{update.effective_chat.id}:{update.effective_message.message_id}"
                result = await self._api("POST", "/advice/open-and-ask", json={
                    "shopper": shopper, "product_refs": references, "message": question, "request_key": key,
                })
                products = result.get("products") or [result["product"]]
                context.user_data["session_id"] = result["session_id"]
                context.user_data["session_products"] = products
                context.user_data.pop("requires_selection", None)
                await self._send_comparison_album(update, products)
                await update.effective_message.reply_text(
                    format_advice_reply(result["turn"], comparison=True),
                    parse_mode=ParseMode.HTML,
                    reply_markup=build_product_keyboard(products),
                )
            else:
                result = await self._api("POST", "/advice/sessions", json={
                    "shopper": shopper, "product_refs": references,
                })
                products = result.get("products") or [result["product"]]
                context.user_data["session_id"] = result["session_id"]
                context.user_data["session_products"] = products
                context.user_data.pop("requires_selection", None)
                await self._send_comparison_album(update, products)
                await update.effective_message.reply_text(
                    format_comparison_card(products, prompt="What would you like to compare?"),
                    parse_mode=ParseMode.HTML,
                    reply_markup=build_product_keyboard(products),
                )
        except httpx.HTTPStatusError as exc:
            await update.effective_message.reply_text(
                format_error_message("Could not start comparison", exc.response.text),
                parse_mode=ParseMode.HTML,
            )
        except httpx.HTTPError:
            await update.effective_message.reply_text(
                format_error_message("ShopAssist API is temporarily unavailable", "Please retry in a moment."),
                parse_mode=ParseMode.HTML,
            )

    @staticmethod
    def _format_comparison_reply(turn: dict) -> str:
        return format_advice_reply(turn, comparison=True)

    async def message(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        message = update.effective_message.text or ""
        shopper = self._shopper(update)
        comparison = self._parse_comparison_message(message)
        if comparison:
            references, question = comparison
            await self._compare_products(update, context, references, question)
            return
        match = REFERENCE_PATTERN.search(message)
        try:
            if match:
                reference = match.group(0).rstrip(".,)")
                question = (message[:match.start()] + " " + message[match.end():]).strip(" \n,;:-")
                key = f"telegram:{update.effective_chat.id}:{update.effective_message.message_id}"
                if question:
                    result = await self._api("POST", "/advice/open-and-ask", json={
                        "shopper": shopper, "product_ref": reference, "message": question, "request_key": key})
                    product = result["product"]
                    products = result.get("products") or [product]
                    context.user_data["session_id"] = result["session_id"]
                    context.user_data["session_products"] = products
                    context.user_data.pop("requires_selection", None)
                    keyboard = build_product_keyboard(products)
                    image_url = self._extract_image_url(product)
                    combined = format_one_shot_caption(product, result["turn"])
                    if combined is not None:
                        await self._send_product_photo(update, image_url, combined, reply_markup=keyboard)
                    else:
                        await self._send_product_photo(update, image_url, format_product_card(product))
                        await update.effective_message.reply_text(
                            format_advice_reply(result["turn"]),
                            parse_mode=ParseMode.HTML,
                            reply_markup=keyboard,
                        )
                else:
                    result = await self._api("POST", "/advice/sessions", json={"shopper": shopper, "product_ref": reference})
                    product = result["product"]
                    products = result.get("products") or [product]
                    context.user_data["session_id"] = result["session_id"]
                    context.user_data["session_products"] = products
                    context.user_data.pop("requires_selection", None)
                    await self._send_product_photo(
                        update,
                        self._extract_image_url(product),
                        format_product_card(product, prompt="Ask me a question about this product."),
                        reply_markup=build_product_keyboard(products),
                    )
                return

            session_id = context.user_data.get("session_id")
            if context.user_data.get("requires_selection"):
                await update.effective_message.reply_text(
                    "Choose a product first using <code>/select &lt;product ID or URL&gt;</code>.",
                    parse_mode=ParseMode.HTML,
                )
                return
            if not session_id:
                current = await self._api("GET", "/advice/sessions/current", params=shopper)
                session_id = current["session_id"]
                context.user_data["session_id"] = session_id
                context.user_data["session_products"] = current.get("products") or [current["product"]]

            key = f"telegram:{update.effective_chat.id}:{update.effective_message.message_id}"
            result = await self._api("POST", f"/advice/sessions/{session_id}/turns", json={
                "shopper": shopper, "request_key": key, "message": message})
            products = result.get("products") or context.user_data.get("session_products") or []
            if products:
                context.user_data["session_products"] = products
            await update.effective_message.reply_text(
                format_advice_reply(result["turn"], comparison=len(products) > 1),
                parse_mode=ParseMode.HTML,
                reply_markup=build_product_keyboard(products) if products else None,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                context.user_data.pop("session_id", None)
                context.user_data.pop("session_products", None)
                await update.effective_message.reply_text(
                    "Select a supported product first using <code>/select &lt;product ID or URL&gt;</code>.",
                    parse_mode=ParseMode.HTML,
                )
            else:
                await update.effective_message.reply_text(
                    format_error_message("ShopAssist could not process the request", exc.response.text),
                    parse_mode=ParseMode.HTML,
                )
        except httpx.HTTPError:
            await update.effective_message.reply_text(
                format_error_message("ShopAssist API is temporarily unavailable", "Please retry in a moment."),
                parse_mode=ParseMode.HTML,
            )

    @staticmethod
    def _parse_comparison_message(message: str):
        match = re.match(r"^\s*compare\b\s*", message, re.IGNORECASE)
        if not match:
            return None
        remaining = message[match.end():].strip()
        references = []
        while remaining and len(references) < 5:
            remaining = re.sub(r"^(?:and|vs\.?|versus|[,;])\s*", "", remaining, flags=re.IGNORECASE)
            ref = COMPARISON_REFERENCE_PATTERN.match(remaining)
            if not ref:
                break
            token = ref.group(0).rstrip(".,;)")
            references.append(token)
            remaining = remaining[ref.end():].lstrip()
            if remaining[:1] in {",", ";"}:
                remaining = remaining[1:].lstrip()
            if remaining.casefold().startswith(("and ", "vs ", "versus ")):
                continue
            if remaining.casefold().startswith(tuple(word + " " for word in COMPARISON_STOP_WORDS)):
                break
        if len(references) < 2:
            return None
        question = re.sub(r"^(?:for|about|regarding)\s+", "", remaining, flags=re.IGNORECASE).strip()
        return references, question

    async def close(self):
        await self.client.aclose()


def build_bot(settings: BotSettings | None = None) -> Application:
    resolved = settings or get_bot_settings()
    # HTTP request logs include the Telegram bot token in their URL path.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    bot = ShopAssistTelegramBot(resolved)
    application = Application.builder().token(resolved.telegram_bot_token).post_shutdown(
        lambda _application: bot.close()
    ).build()
    application.bot_data["bot_client"] = bot
    application.add_handler(CommandHandler("start", bot.start))
    application.add_handler(CommandHandler("new", bot.new))
    application.add_handler(CommandHandler("select", bot.select))
    application.add_handler(CommandHandler("compare", bot.compare))
    application.add_handler(CallbackQueryHandler(bot.new_product_callback, pattern=f"^{NEW_PRODUCT_CALLBACK}$"))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, bot.message))
    return application
