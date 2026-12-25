from __future__ import annotations

import asyncio
from types import SimpleNamespace

from shopassist.bot.telegram_bot import ShopAssistTelegramBot


class FakeMessage:
    def __init__(self, text="", message_id=3):
        self.text = text
        self.message_id = message_id
        self.replies = []
        self.photos = []
        self.media_groups = []

    async def reply_text(self, text, **kwargs):
        self.replies.append({"text": text, **kwargs})

    async def reply_photo(self, photo, caption=None, **kwargs):
        self.photos.append({"photo": photo, "caption": caption, **kwargs})

    async def reply_media_group(self, media, **kwargs):
        self.media_groups.append({"media": media, **kwargs})


class FakeClient(ShopAssistTelegramBot):
    def __init__(self, responses):
        self.calls = []
        self.responses = iter(responses)
        self.settings = SimpleNamespace(bot_request_timeout_seconds=180)

    async def _api(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        return next(self.responses)


def _update(text="", message_id=3):
    message = FakeMessage(text, message_id)
    return SimpleNamespace(
        effective_chat=SimpleNamespace(id=10),
        effective_user=SimpleNamespace(id=20),
        effective_message=message,
    ), message


def test_compare_command_opens_multi_product_session_and_confirms_all_names():
    bot = FakeClient([{
        "session_id": "session-1",
        "products": [{"product_name": "Keyboard A"}, {"product_name": "Keyboard B"}],
    }])
    update, message = _update()
    context = SimpleNamespace(args=["product-a", "product-b"], user_data={})
    asyncio.run(bot.compare(update, context))
    method, path, kwargs = bot.calls[0]
    assert (method, path) == ("POST", "/advice/sessions")
    assert kwargs["json"]["product_refs"] == ["product-a", "product-b"]
    assert len(message.replies) == 1
    reply_text = message.replies[0]["text"]
    assert "Comparing 2 Products" in reply_text
    assert "Keyboard A" in reply_text and "Keyboard B" in reply_text
    assert message.replies[0]["parse_mode"] == "HTML"


def test_compare_command_with_question_runs_one_shot_comparison():
    bot = FakeClient([{
        "session_id": "session-2",
        "products": [{"product_name": "Keyboard A"}, {"product_name": "Keyboard B"}],
        "turn": {"reply_text": "Keyboard A has lower measured noise.",
                 "outcome": "answered",
                 "citations": [{"claim": "c1", "fact": "fact-a", "rubric": None},
                               {"claim": "c1", "fact": "fact-b", "rubric": None}]},
    }])
    update, message = _update()
    context = SimpleNamespace(args=["product-a", "product-b", "--", "Which is quieter?"], user_data={})
    asyncio.run(bot.compare(update, context))
    method, path, kwargs = bot.calls[0]
    assert (method, path) == ("POST", "/advice/open-and-ask")
    assert kwargs["json"]["product_refs"] == ["product-a", "product-b"]
    assert kwargs["json"]["message"] == "Which is quieter?"
    reply_text = message.replies[0]["text"]
    assert "Keyboard A has lower measured noise." in reply_text
    assert "<blockquote expandable>" in reply_text
    assert "<code>fact-a</code>" in reply_text and "<code>fact-b</code>" in reply_text


def test_natural_compare_message_parses_product_refs_and_question():
    bot = FakeClient([{
        "session_id": "session-3", "products": [{"product_name": "Watch A"}, {"product_name": "Watch B"}],
        "turn": {"reply_text": "Water resistance differs.", "outcome": "answered", "citations": []},
    }])
    first = "ACCDSB6EJXB8B9GG"
    second = "ACCE5RZ9BK7EJK5P"
    update, message = _update(f"Compare {first} and {second} for rainy commute", 4)
    context = SimpleNamespace(user_data={})
    asyncio.run(bot.message(update, context))
    method, path, kwargs = bot.calls[0]
    assert (method, path) == ("POST", "/advice/open-and-ask")
    assert kwargs["json"]["product_refs"] == [first, second]
    assert kwargs["json"]["message"] == "rainy commute"
    assert context.user_data["session_id"] == "session-3"
    assert "Water resistance differs." in message.replies[0]["text"]


def test_compare_command_requires_two_to_five_product_references():
    bot = FakeClient([])
    update, message = _update()
    asyncio.run(bot.compare(update, SimpleNamespace(args=["only-one"])))
    assert bot.calls == []
    assert "2 to 5" in message.replies[0]["text"]


def test_comparison_source_formatter_deduplicates_citation_ids():
    turn = {"reply_text": "A differs from B.", "outcome": "answered", "citations": [
        {"claim": "one", "fact": "f-1", "rubric": None},
        {"claim": "one", "fact": "f-1", "rubric": None},
        {"claim": "two", "fact": None, "rubric": "r-1"},
    ]}
    formatted = ShopAssistTelegramBot._format_comparison_reply(turn)
    assert "A differs from B." in formatted
    assert formatted.count("f-1") == 1
    assert formatted.count("r-1") == 1
    assert "<blockquote expandable>" in formatted
