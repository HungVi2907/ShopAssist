from __future__ import annotations

import asyncio
from types import SimpleNamespace

from shopassist.bot.v3 import V3TelegramBot


class FakeMessage:
    def __init__(self, text="", message_id=3):
        self.text = text
        self.message_id = message_id
        self.replies = []

    async def reply_text(self, text):
        self.replies.append(text)


class FakeClient(V3TelegramBot):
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
    assert (method, path) == ("POST", "/v3/advice/sessions")
    assert kwargs["json"]["product_refs"] == ["product-a", "product-b"]
    assert message.replies == ["Selected for comparison: Keyboard A; Keyboard B. What would you like to compare?"]


def test_compare_command_with_question_runs_one_shot_comparison():
    bot = FakeClient([{
        "session_id": "session-2",
        "products": [{"product_name": "Keyboard A"}, {"product_name": "Keyboard B"}],
        "turn": {"reply_text": "Keyboard A has lower measured noise.",
                 "citations": [{"claim": "c1", "fact": "fact-a", "rubric": None},
                               {"claim": "c1", "fact": "fact-b", "rubric": None}]},
    }])
    update, message = _update()
    context = SimpleNamespace(args=["product-a", "product-b", "--", "Which is quieter?"], user_data={})
    asyncio.run(bot.compare(update, context))
    method, path, kwargs = bot.calls[0]
    assert (method, path) == ("POST", "/v3/advice/open-and-ask")
    assert kwargs["json"]["product_refs"] == ["product-a", "product-b"]
    assert kwargs["json"]["message"] == "Which is quieter?"
    assert message.replies == ["Keyboard A has lower measured noise.\n\nSources: fact-a, fact-b"]


def test_natural_compare_message_parses_product_refs_and_question():
    bot = FakeClient([{
        "session_id": "session-3", "products": [{"product_name": "Watch A"}, {"product_name": "Watch B"}],
        "turn": {"reply_text": "Water resistance differs.", "citations": []},
    }])
    first = "ACCDSB6EJXB8B9GG"
    second = "ACCE5RZ9BK7EJK5P"
    update, message = _update(f"Compare {first} and {second} for rainy commute", 4)
    context = SimpleNamespace(user_data={})
    asyncio.run(bot.message(update, context))
    method, path, kwargs = bot.calls[0]
    assert (method, path) == ("POST", "/v3/advice/open-and-ask")
    assert kwargs["json"]["product_refs"] == [first, second]
    assert kwargs["json"]["message"] == "rainy commute"
    assert context.user_data["session_id"] == "session-3"
    assert message.replies == ["Water resistance differs."]


def test_compare_command_requires_two_to_five_product_references():
    bot = FakeClient([])
    update, message = _update()
    asyncio.run(bot.compare(update, SimpleNamespace(args=["only-one"])))
    assert bot.calls == []
    assert "2 to 5" in message.replies[0]


def test_comparison_source_formatter_deduplicates_citation_ids():
    turn = {"reply_text": "A differs from B.", "citations": [
        {"claim": "one", "fact": "f-1", "rubric": None},
        {"claim": "one", "fact": "f-1", "rubric": None},
        {"claim": "two", "fact": None, "rubric": "r-1"},
    ]}
    assert V3TelegramBot._format_comparison_reply(turn) == "A differs from B.\n\nSources: f-1, r-1"
