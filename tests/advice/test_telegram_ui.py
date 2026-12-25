"""Tests for Telegram rich HTML formatting, 3-tier image delivery, and inline keyboards."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from telegram.error import TelegramError

from shopassist.bot.formatting import (
    NEW_PRODUCT_CALLBACK,
    PHOTO_CAPTION_LIMIT,
    TEXT_MESSAGE_LIMIT,
    build_product_keyboard,
    format_advice_reply,
    format_one_shot_caption,
    format_price_line,
    format_product_card,
)
from shopassist.bot.telegram_bot import ShopAssistTelegramBot


class FakeMessage:
    def __init__(self, text="", message_id=10, *, fail_direct_photo=False, fail_all_photos=False):
        self.text = text
        self.message_id = message_id
        self.fail_direct_photo = fail_direct_photo
        self.fail_all_photos = fail_all_photos
        self.replies = []
        self.photos = []
        self.media_groups = []

    async def reply_text(self, text, **kwargs):
        self.replies.append({"text": text, **kwargs})

    async def reply_photo(self, photo, caption=None, **kwargs):
        if self.fail_all_photos:
            raise TelegramError("photo failed")
        if self.fail_direct_photo and isinstance(photo, str):
            raise TelegramError("telegram could not fetch URL")
        self.photos.append({"photo": photo, "caption": caption, **kwargs})

    async def reply_media_group(self, media, **kwargs):
        self.media_groups.append({"media": media, **kwargs})


class FakeBot(ShopAssistTelegramBot):
    def __init__(self, responses=None, *, image_bytes: bytes | None = b"FAKEJPEG"):
        self.calls = []
        self.responses = iter(responses or [])
        self.settings = SimpleNamespace(bot_request_timeout_seconds=180)
        self._fake_image_bytes = image_bytes

    async def _api(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        return next(self.responses)

    async def _download_image_bytes(self, url: str) -> bytes | None:
        return self._fake_image_bytes


def _update(text="", message_id=10, **msg_kwargs):
    message = FakeMessage(text, message_id, **msg_kwargs)
    return SimpleNamespace(
        effective_chat=SimpleNamespace(id=100),
        effective_user=SimpleNamespace(id=200),
        effective_message=message,
    ), message


def test_html_escaping_and_product_card_formatting():
    product = {
        "product_name": "Router <AC1200> & Dual-Band",
        "category": "Computers",
        "brand": "TP-Link",
        "retail_price": 2500.0,
        "discounted_price": 1500.0,
        "rating": 4.3,
        "product_url": "https://example.com/router",
    }
    price_line = format_price_line(product)
    assert price_line == "₹1,500 <s>₹2,500</s> (-40%)"

    card = format_product_card(product, prompt="Ask me anything")
    assert "Router &lt;AC1200&gt; &amp; Dual-Band" in card
    assert "TP-Link" in card
    assert "⭐ 4.3/5" in card
    assert "<i>Ask me anything</i>" in card


def test_advice_reply_escapes_html_and_truncates_safely():
    long_reply = ("Speed < 100Mbps & stable. " * 250).strip()
    turn = {
        "outcome": "answered",
        "reply_text": long_reply,
        "citations": [{"fact": "f-1", "rubric": None}],
    }
    formatted = format_advice_reply(turn)
    assert len(formatted) <= TEXT_MESSAGE_LIMIT
    assert "&lt;" in formatted and "&amp;" in formatted
    assert formatted.startswith("✅ <b>ShopAssist Answer</b>")
    assert "<blockquote expandable>" in formatted


def test_select_sends_photo_with_card_and_inline_keyboard():
    product = {
        "product_id": "p1",
        "product_name": "Lenovo 6-Cell Battery",
        "category": "Computers",
        "brand": "Lenovo",
        "discounted_price": 1800.0,
        "product_url": "https://example.com/battery",
        "image_url": "https://img.example.com/battery.jpg",
    }
    bot = FakeBot([{"session_id": "s1", "product": product, "products": [product]}])
    update, msg = _update()
    context = SimpleNamespace(args=["p1"], user_data={})
    asyncio.run(bot.select(update, context))

    assert len(msg.photos) == 1
    assert msg.photos[0]["photo"] == "https://img.example.com/battery.jpg"
    assert msg.photos[0]["parse_mode"] == "HTML"
    assert "Lenovo 6-Cell Battery" in msg.photos[0]["caption"]
    buttons = [btn.text for row in msg.photos[0]["reply_markup"].inline_keyboard for btn in row]
    assert buttons == ["🔗 View Product", "🔄 New Product"]


def test_three_tier_image_fallback_url_to_bytes_to_html_text():
    product = {
        "product_id": "p1",
        "product_name": "Watch X",
        "category": "Watches",
        "image_url": "https://img.example.com/watch.jpg",
    }
    # Tier 2: direct URL fails -> downloads bytes and sends photo
    bot = FakeBot([{"session_id": "s1", "product": product, "products": [product]}], image_bytes=b"PNGDATA")
    update, msg = _update(fail_direct_photo=True)
    asyncio.run(bot.select(update, SimpleNamespace(args=["p1"], user_data={})))
    assert len(msg.photos) == 1
    assert msg.photos[0]["photo"] == b"PNGDATA"
    assert msg.replies == []

    # Tier 3: all photo sends fail -> falls back cleanly to HTML reply_text
    bot2 = FakeBot([{"session_id": "s2", "product": product, "products": [product]}], image_bytes=None)
    update2, msg2 = _update(fail_all_photos=True)
    asyncio.run(bot2.select(update2, SimpleNamespace(args=["p1"], user_data={})))
    assert msg2.photos == []
    assert len(msg2.replies) == 1
    assert msg2.replies[0]["parse_mode"] == "HTML"
    assert "Watch X" in msg2.replies[0]["text"]


def test_one_shot_open_and_ask_adapts_to_1024_caption_limit():
    product = {
        "product_id": "a" * 32,
        "product_name": "TP-Link Archer",
        "category": "Computers",
        "image_url": "https://img.example.com/archer.jpg",
        "product_url": "https://example.com/archer",
    }
    short_turn = {"outcome": "answered", "reply_text": "5 GHz speed is 867 Mbps.", "citations": []}
    assert format_one_shot_caption(product, short_turn) is not None
    assert len(format_one_shot_caption(product, short_turn)) <= PHOTO_CAPTION_LIMIT

    # Short reply -> single photo with combined caption
    bot = FakeBot([{"session_id": "s1", "product": product, "products": [product], "turn": short_turn}])
    update, msg = _update(f"{'a' * 32} What is the 5 GHz speed?", 11)
    asyncio.run(bot.message(update, SimpleNamespace(user_data={})))
    assert len(msg.photos) == 1
    assert msg.replies == []
    assert "867 Mbps" in msg.photos[0]["caption"]

    # Long reply (>1024 chars) -> photo card first, then HTML answer text
    long_turn = {"outcome": "answered", "reply_text": "Detailed spec: " + ("x" * 1100), "citations": []}
    assert format_one_shot_caption(product, long_turn) is None
    bot2 = FakeBot([{"session_id": "s2", "product": product, "products": [product], "turn": long_turn}])
    update2, msg2 = _update(f"{'a' * 32} Tell me everything", 12)
    asyncio.run(bot2.message(update2, SimpleNamespace(user_data={})))
    assert len(msg2.photos) == 1
    assert len(msg2.replies) == 1
    assert "Detailed spec:" in msg2.replies[0]["text"]


def test_comparison_sends_media_group_album_when_images_available():
    products = [
        {"product_name": "Watch A", "discounted_price": 1200, "image_url": "https://img.example.com/a.jpg", "product_url": "https://ex.com/a"},
        {"product_name": "Watch B", "discounted_price": 1500, "image_url": "https://img.example.com/b.jpg", "product_url": "https://ex.com/b"},
    ]
    bot = FakeBot([{
        "session_id": "s-cmp",
        "products": products,
        "turn": {"outcome": "answered", "reply_text": "Watch A is cheaper.", "citations": []},
    }])
    update, msg = _update()
    asyncio.run(bot.compare(update, SimpleNamespace(args=["a", "b", "--", "compare"], user_data={})))
    assert len(msg.media_groups) == 1
    assert len(msg.media_groups[0]["media"]) == 2
    assert len(msg.replies) == 1
    assert "Watch A is cheaper." in msg.replies[0]["text"]


def test_new_product_callback_clears_session_state():
    bot = FakeBot([])
    reply_target = FakeMessage()
    answered = []

    class FakeQuery:
        message = reply_target
        data = NEW_PRODUCT_CALLBACK

        async def answer(self):
            answered.append(True)

    update = SimpleNamespace(callback_query=FakeQuery())
    context = SimpleNamespace(user_data={"session_id": "old-sid", "session_products": [{"product_id": "p1"}]})
    asyncio.run(bot.new_product_callback(update, context))

    assert answered == [True]
    assert "session_id" not in context.user_data
    assert "session_products" not in context.user_data
    assert context.user_data["requires_selection"] is True
    assert "Ready for a new product" in reply_target.replies[0]["text"]


def test_build_product_keyboard_handles_missing_or_invalid_urls():
    kb = build_product_keyboard([{"product_name": "No URL", "product_url": "not-a-url"}])
    buttons = [btn.text for row in kb.inline_keyboard for btn in row]
    assert buttons == ["🔄 New Product"]
