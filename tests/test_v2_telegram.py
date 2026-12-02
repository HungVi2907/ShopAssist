"""Telegram polling queue and the HTTP boundary to the real LangGraph runner."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest
from telegram import Update
from telegram.request import HTTPXRequest

from shopassist.bot.application import create_bot_application
from shopassist.bot.clients.recommendation import FastAPIRecommendationClient
from shopassist.bot.config import BotSettings
from shopassist.bot.formatters.products import escape_html
from shopassist.api.services.postgres_checkpoint import setup_postgres_checkpoints
from shopassist.llm_gateway.schemas import TaskType
from shopassist.retrieval.tfidf import SearchResult
from test_v2_postgres_checkpoint import postgres_settings, worker_factory
from test_v2_single_turn_baseline import SPORTS_REQUEST, baseline_app, catalog
from test_v2_turn_idempotency import case, orchestration

MESSAGE_DATE = 1_770_000_000


@pytest.fixture
def telegram_api(monkeypatch):
    outbound = []
    bot_user = {"id": 1234567890, "is_bot": True, "first_name": "ShopAssist", "username": "shopassist_test_bot"}

    async def request(self, url, method, request_data=None, **kwargs):
        endpoint = url.rsplit("/", 1)[-1]
        if endpoint == "getMe":
            result = bot_user
        elif endpoint == "sendChatAction":
            result = True
        elif endpoint == "sendMessage":
            params = request_data.parameters
            outbound.append((params["chat_id"], params["text"]))
            result = {
                "message_id": 10000 + len(outbound), "date": MESSAGE_DATE,
                "chat": {"id": params["chat_id"], "type": "private"},
                "from": bot_user, "text": params["text"],
            }
        else:
            pytest.fail(f"Unexpected Telegram API method: {endpoint}")
        return 200, json.dumps({"ok": True, "result": result}).encode()

    monkeypatch.setattr(HTTPXRequest, "do_request", request)
    return outbound


def bot_settings(**overrides):
    return BotSettings(
        _env_file=None, TELEGRAM_BOT_TOKEN="1234567890:ABCdefGHIjklMNOpqrsTUVwxyz",
        BOT_DEFAULT_TOP_K=2, **overrides,
    )


@asynccontextmanager
async def recording_api_client(api_app, *, lose_first_response=False):
    transport = httpx.ASGITransport(app=api_app)
    results = []

    async def forward(request):
        response = await transport.handle_async_request(request)
        await response.aread()
        results.append((json.loads(request.content), response.json(), request.headers["X-Request-ID"]))
        if lose_first_response and len(results) == 1:
            raise httpx.ReadTimeout("Fixture lost the HTTP response", request=request)
        return response

    async with httpx.AsyncClient(transport=httpx.MockTransport(forward)) as client:
        yield FastAPIRecommendationClient(client=client), results


@asynccontextmanager
async def running_bot(client, settings):
    app = create_bot_application(settings=settings, api_client=client)
    await app.initialize()
    await app.start()
    try:
        yield app
    finally:
        await app.stop()
        await app.shutdown()
        await app.post_shutdown(app)


async def enqueue(app, update_id, chat_id, text, *, message_id=None, date=MESSAGE_DATE):
    message = {
        "message_id": update_id if message_id is None else message_id,
        "date": date,
        "chat": {"id": chat_id, "type": "private"},
        "from": {"id": chat_id, "is_bot": False, "first_name": "Buyer"},
        "text": text,
    }
    if text == "/reset":
        message["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text)}]
    await app.update_queue.put(Update.de_json({"update_id": update_id, "message": message}, app.bot))


async def drain(app):
    await asyncio.wait_for(app.update_queue.join(), timeout=6)


def test_two_telegram_messages_keep_the_strict_price_boundary(baseline_app, telegram_api):
    _, _, fetch_dense, _ = baseline_app

    async def run():
        async with recording_api_client(baseline_app[0]) as (client, results), running_bot(client, bot_settings()) as app:
            await enqueue(app, 101, 11, SPORTS_REQUEST, message_id=9)
            await drain(app)
            first, asked, _ = results[0]
            assert asked["status"] == "CLARIFICATION_REQUIRED"
            assert telegram_api == [(11, escape_html(asked["clarification"]["question"]))]
            fetch_dense.assert_not_awaited()

            await enqueue(app, 102, 11, "giày nam", message_id=10)
            await drain(app)
            second, found, _ = results[1]
            assert first["session_id"] == second["session_id"]
            assert (first["turn_id"], second["turn_id"]) == ("tg:9", "tg:10")
            assert len(results) == 2
            assert found["status"] == "SUCCESS"
            assert "discounted_price < :max_price" in str(fetch_dense.await_args.args[1])
            assert fetch_dense.await_args.args[3]["max_price"] == 2000
            assert found["products"]
            assert {item["product_id"] for item in found["products"]} <= {"nike-men", "puma-a", "puma-z"}
            for item in found["products"]:
                assert item["category"] == "Footwear" and item["discounted_price"] < 2000
                assert any(item["product_name"] in text for chat_id, text in telegram_api[1:] if chat_id == 11)

    asyncio.run(run())


def test_reset_and_followup_queue_in_order_while_other_chat_runs(baseline_app, telegram_api):
    _, gateway, fetch_dense, _ = baseline_app
    complete = gateway.complete.side_effect

    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        async def block_first(request):
            if request.task == TaskType.QUERY_UNDERSTANDING and request.user_prompt == SPORTS_REQUEST and not started.is_set():
                started.set()
                await release.wait()
            return await complete(request)

        gateway.complete.side_effect = block_first
        async with recording_api_client(baseline_app[0]) as (client, results), running_bot(
            client, bot_settings(BOT_ALLOWED_CHAT_IDS=[11, 22]),
        ) as app:
            await enqueue(app, 1, 11, SPORTS_REQUEST)
            await asyncio.wait_for(started.wait(), timeout=4)
            try:
                await enqueue(app, 2, 11, "/reset")
                await enqueue(app, 3, 11, "giày nam")
                await enqueue(app, 4, 22, SPORTS_REQUEST.replace("2.000", "3.000"))
                await enqueue(app, 5, 22, "giày nam")
                await enqueue(app, 6, 33, "/reset")

                async def wait_for_other_answer():
                    while len([chat for chat, _ in telegram_api if chat == 22]) < 3:
                        await asyncio.sleep(0.01)

                await asyncio.wait_for(wait_for_other_answer(), timeout=4)
                assert {chat for chat, _ in telegram_api} == {22}
                assert [request["turn_id"] for request, _, _ in results] == ["tg:4", "tg:5"]
                assert results[1][1]["status"] == "SUCCESS"
                assert fetch_dense.await_args.args[3]["max_price"] == 3000
            finally:
                release.set()

            await drain(app)
            other_a, other_b, before_reset, after_reset = [request for request, _, _ in results]
            assert other_a["session_id"] == other_b["session_id"]
            assert len({other_a["session_id"], before_reset["session_id"], after_reset["session_id"]}) == 3
            assert [before_reset["turn_id"], after_reset["turn_id"]] == ["tg:1", "tg:3"]
            replies = [text for chat, text in telegram_api if chat == 11]
            assert replies[0] == escape_html(results[2][1]["clarification"]["question"])
            assert "Conversation Context Reset" in replies[1]
            assert len(replies) >= 3
            graph = baseline_app[0].state.orchestrator._graph._session_graph
            state = await graph.aget_state({"configurable": {"thread_id": after_reset["session_id"]}})
            assert state.values.get("shopping_request", {}).get("fields", {}).get("max_price") is None

            # Re-deliver an old shopping update and the reset command itself.
            await enqueue(app, 1, 11, SPORTS_REQUEST)
            await enqueue(app, 2, 11, "/reset")
            await drain(app)
            assert len(results) == 4
            assert [text for chat, text in telegram_api if chat == 11] == replies
            assert app.bot_data["session_manager"].get_session_id(11) == after_reset["session_id"]

    asyncio.run(run())


def test_telegram_redelivery_does_not_consume_a_question_twice(baseline_app, telegram_api):
    _, gateway, fetch_dense, _ = baseline_app

    async def run():
        async with recording_api_client(baseline_app[0], lose_first_response=True) as (client, results), running_bot(
            client, bot_settings(),
        ) as app:
            await enqueue(app, 51, 11, SPORTS_REQUEST, message_id=19)
            await drain(app)
            assert "Request Timed Out" in telegram_api[0][1]
            gateway.complete.assert_awaited_once()

            await enqueue(app, 51, 11, SPORTS_REQUEST, message_id=19)
            await drain(app)
            (first, asked, first_trace), (repeated, replay, repeated_trace) = results
            assert first == repeated
            assert first_trace != repeated_trace
            assert asked["clarification"] == replay["clarification"]
            assert replay["clarification"]["questions_asked"] == 1
            assert telegram_api[1][1] == escape_html(replay["clarification"]["question"])
            gateway.complete.assert_awaited_once()

            await enqueue(app, 52, 11, SPORTS_REQUEST, message_id=20)
            await enqueue(app, 53, 11, SPORTS_REQUEST, message_id=21)
            await drain(app)
            second, waiting = [response for _, response, _ in results[2:]]
            assert second["clarification"]["questions_asked"] == 2
            assert telegram_api[2][1] == escape_html(second["clarification"]["question"])
            assert waiting["clarification"]["mode"] == "waiting_for_input"
            assert waiting["clarification"]["questions_asked"] == 2
            assert telegram_api[3][1] == escape_html(waiting["overview"])
            fetch_dense.assert_not_awaited()

            await enqueue(app, 54, 11, "giày nam", message_id=22)
            await drain(app)
            assert results[-1][1]["status"] == "SUCCESS"
            assert fetch_dense.await_args.args[3]["max_price"] == 2000

    asyncio.run(run())


def test_restart_keeps_session_and_reset_boundary_when_sqlite_enabled(baseline_app, telegram_api, tmp_path):
    path = tmp_path / "bot" / "sessions.sqlite3"
    settings = bot_settings(BOT_SESSION_DB_PATH=path)

    async def run():
        async with recording_api_client(baseline_app[0]) as (client, results):
            async with running_bot(client, settings) as app:
                await enqueue(app, 99, 11, SPORTS_REQUEST)
                await drain(app)
                first, asked, _ = results[0]
                assert asked["status"] == "CLARIFICATION_REQUIRED"
                original_manager = app.bot_data["session_manager"]

            assert path.is_file() and original_manager._database is None
            async with running_bot(client, settings) as app:
                assert app.bot_data["session_manager"] is not original_manager
                await enqueue(app, 100, 11, "giày nam")
                await drain(app)
                second, found, _ = results[1]
                assert second["session_id"] == first["session_id"]
                assert found["status"] == "SUCCESS"

                await enqueue(app, 101, 11, "/reset")
                await drain(app)
                new_session = app.bot_data["session_manager"].get_session_id(11)
                assert new_session != first["session_id"]

            async with running_bot(client, settings) as app:
                await enqueue(app, 101, 11, "/reset")
                await enqueue(app, 99, 11, SPORTS_REQUEST)
                # After a quiet week a lower update ID can still represent a new message.
                await enqueue(app, 1, 11, SPORTS_REQUEST, date=MESSAGE_DATE + 8 * 86400)
                await drain(app)
                assert len(results) == 3
                assert results[2][0]["session_id"] == new_session
                assert results[2][1]["clarification"]["questions_asked"] == 1
                assert sum("Conversation Context Reset" in text for _, text in telegram_api) == 1

    asyncio.run(run())


def test_greeting_and_catalog_questions_route_without_inventing_fields(baseline_app, catalog, telegram_api):
    api, gateway, dense, lexical = baseline_app
    dense.return_value = ([], 0.0, 0.0, 0)
    lexical.return_value = [SearchResult(1, "audio", "On-Ear Headphones", "Mobiles & Accessories", None, 2999, 0.9)]
    catalog[1]["audio"] = "Product: On-Ear Headphones"

    async def run():
        async with recording_api_client(api) as (client, results), running_bot(client, bot_settings()) as app:
            await enqueue(app, 170, 11, SPORTS_REQUEST)
            await drain(app)
            graph = api.state.orchestrator._graph._session_graph
            config = {"configurable": {"thread_id": results[0][0]["session_id"]}}
            original = (await graph.aget_state(config)).values["shopping_request"]
            calls = gateway.complete.await_count

            await enqueue(app, 171, 11, "cha\u0300o ba\u0323n")
            await drain(app)
            assert results[-1][1]["status"] == "GREETING"
            assert telegram_api[-1][1].startswith("Chào bạn!")
            assert (await graph.aget_state(config)).values["shopping_request"] == original

            await enqueue(app, 172, 11, "shop có đồ điện tử không")
            await drain(app)
            asked = results[-1][1]
            assert asked["status"] == "CLARIFICATION_REQUIRED"
            assert asked["clarification"]["questions_asked"] == 1
            assert "đồ điện tử nào" in telegram_api[-1][1]
            electronics = (await graph.aget_state(config)).values["shopping_request"]
            assert electronics["request_id"] != original["request_id"]
            assert "max_price" not in electronics["fields"]

            await enqueue(app, 173, 11, "shop có quần áo không")
            await drain(app)
            assert results[-1][1]["status"] == "UNSUPPORTED_INTENT"
            assert "danh mục" in telegram_api[-1][1].casefold() and "quần áo" in telegram_api[-1][1]
            assert (await graph.aget_state(config)).values["shopping_request"] == electronics
            assert gateway.complete.await_count == calls
            dense.assert_not_awaited()

            await enqueue(app, 174, 11, "tai nghe")
            await drain(app)
            found = results[-1][1]
            assert found["status"] == "SUCCESS", found
            assert [p["product_id"] for p in found["products"]] == ["audio"]
            assert ":max_price" not in str(dense.await_args.args[1])

    asyncio.run(run())


@pytest.mark.postgres
def test_context_survives_restarting_bot_and_api(postgres_settings, worker_factory, baseline_app, telegram_api, tmp_path):
    settings = bot_settings(BOT_SESSION_DB_PATH=tmp_path / "sessions.sqlite3")
    _, _, fetch_dense, _ = baseline_app

    async def run():
        await setup_postgres_checkpoints(postgres_settings)
        first_api = worker_factory(postgres_settings)
        async with first_api.router.lifespan_context(first_api), recording_api_client(first_api) as (client, results):
            async with running_bot(client, settings) as bot:
                await enqueue(bot, 101, 11, SPORTS_REQUEST)
                await drain(bot)
                request, asked, _ = results[0]
                assert asked["status"] == "CLARIFICATION_REQUIRED"

        restarted_api = worker_factory(postgres_settings)
        async with restarted_api.router.lifespan_context(restarted_api), recording_api_client(restarted_api) as (client, results):
            async with running_bot(client, settings) as bot:
                await enqueue(bot, 102, 11, "giày nam")
                await drain(bot)
                reply, found, _ = results[0]
                assert reply["session_id"] == request["session_id"]
                assert found["status"] == "SUCCESS"
                assert fetch_dense.await_args.args[3]["max_price"] == 2000
                assert "discounted_price < :max_price" in str(fetch_dense.await_args.args[1])
                assert any("₹1,999 INR" in text for _, text in telegram_api)

    asyncio.run(run())
