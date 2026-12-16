"""Telegram V3 advisory client for product selection, advice, and comparison."""

from __future__ import annotations

import logging
import re

import httpx
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from shopassist.bot.config import BotSettings, get_bot_settings


logger = logging.getLogger(__name__)
REFERENCE_PATTERN = re.compile(r"https?://[^\s<>]+|\b[A-Fa-f0-9]{24,64}\b")
COMPARISON_REFERENCE_PATTERN = re.compile(r"https?://[^\s<>]+|\b[A-Za-z0-9_-]{12,64}\b")
COMPARISON_STOP_WORDS = {"for", "about", "regarding", "when", "which", "what", "who", "is", "are", "under", "over", "with", "between"}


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
        await update.effective_message.reply_text(
            "Send a product ID or URL followed by your question, select one product first, "
            "or compare 2 to 5 products with /compare <ref1> <ref2> [ref3...] [-- question]."
        )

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
            await update.effective_message.reply_text("Usage: /compare <product 1> <product 2> [product 3...] [-- question] (2 to 5 products).")
            return
        shopper = self._shopper(update)
        try:
            if question:
                key = f"telegram:{update.effective_chat.id}:{update.effective_message.message_id}"
                result = await self._api("POST", "/v3/advice/open-and-ask", json={
                    "shopper": shopper, "product_refs": references, "message": question, "request_key": key,
                })
                context.user_data["session_id"] = result["session_id"]
                context.user_data.pop("requires_selection", None)
                await update.effective_message.reply_text(self._format_comparison_reply(result["turn"]))
            else:
                result = await self._api("POST", "/v3/advice/sessions", json={
                    "shopper": shopper, "product_refs": references,
                })
                context.user_data["session_id"] = result["session_id"]
                context.user_data.pop("requires_selection", None)
                products = result.get("products") or [result["product"]]
                names = "; ".join(product["product_name"] for product in products)
                await update.effective_message.reply_text(
                    f"Selected for comparison: {names}. What would you like to compare?"
                )
        except httpx.HTTPStatusError as exc:
            await update.effective_message.reply_text(f"Could not start comparison: {exc.response.text[:300]}")
        except httpx.HTTPError:
            await update.effective_message.reply_text("ShopAssist API is temporarily unavailable. Please retry.")

    @staticmethod
    def _format_comparison_reply(turn: dict) -> str:
        reply = turn["reply_text"]
        citations = turn.get("citations") or []
        source_ids = list(dict.fromkeys(
            str(citation.get("fact") or citation.get("rubric"))
            for citation in citations if citation.get("fact") or citation.get("rubric")
        ))
        if not source_ids:
            return reply[:4096]
        suffix = "\n\nSources: " + ", ".join(source_ids)
        return reply[:max(0, 4096 - len(suffix))] + suffix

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
    application.add_handler(CommandHandler("compare", bot.compare))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, bot.message))
    return application
