"""API acceptance coverage for retry, timeout, and ordering of LangGraph turns."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from shopassist.api.schemas import RecommendationRequest
from shopassist.api.services.shopping_request import ShoppingRequest
from shopassist.llm_gateway.schemas import TaskType
from test_v2_single_turn_baseline import SPORTS_REQUEST, STRICT_BUDGET_CASE, baseline_app, catalog


@pytest.fixture
def case():
    return STRICT_BUDGET_CASE


@pytest.fixture
def orchestration():
    return "langgraph"


@pytest.fixture
def graph(baseline_app):
    return baseline_app[0].state.orchestrator._graph


def payload(query, turn_id, session_id="chat"):
    return {"query": query, "session_id": session_id, "turn_id": turn_id, "top_k": 2}


def client_for(baseline_app, *, raise_app_exceptions=True):
    transport = httpx.ASGITransport(app=baseline_app[0], raise_app_exceptions=raise_app_exceptions)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def checkpoint(graph, session_id="chat"):
    return (await graph._session_graph.aget_state({"configurable": {"thread_id": session_id}})).values


async def wait_for_calls(graph, session_id, count):
    async def ready():
        while graph._sessions[session_id].active_calls < count:
            await asyncio.sleep(0)

    await asyncio.wait_for(ready(), timeout=2)


def assert_replay(original, retry):
    assert original.status_code == retry.status_code == 200
    original_body, retry_body = original.json(), retry.json()
    assert original_body.pop("request_id") == original.headers["X-Request-ID"]
    assert retry_body.pop("request_id") == retry.headers["X-Request-ID"]
    assert original.headers["X-Request-ID"] != retry.headers["X-Request-ID"]
    assert retry_body == original_body


def assert_sports_result(response):
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "SUCCESS"
    assert body["metadata"]["applied_constraints"]["category"] == "Footwear"
    assert body["products"]
    assert {product["product_id"] for product in body["products"]} <= {"nike-men", "puma-a", "puma-z"}


def test_retry_during_first_turn_and_after_newer_turns(baseline_app, graph):
    _, gateway, fetch_dense, _ = baseline_app
    complete = gateway.complete.side_effect

    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        async def block_first(request):
            if not started.is_set():
                started.set()
                await release.wait()
            return await complete(request)

        gateway.complete.side_effect = block_first
        async with client_for(baseline_app) as client:
            first_payload = payload(SPORTS_REQUEST, "first")
            first = asyncio.create_task(client.post("/api/v1/recommend", json=first_payload))
            await asyncio.wait_for(started.wait(), timeout=2)
            retry = asyncio.create_task(client.post("/recommend", json=first_payload))
            try:
                await wait_for_calls(graph, "chat", 2)
                assert gateway.complete.await_count == 1
            finally:
                release.set()
            first_result, retry_result = await asyncio.gather(first, retry)
            assert_replay(first_result, retry_result)
            first_question = first_result.json()["clarification"]
            assert first_question["questions_asked"] == 1
            assert (await checkpoint(graph))["shopping_request"]["questions_asked"] == 1
            gateway.complete.assert_awaited_once()

            second = await client.post("/recommend", json=payload(SPORTS_REQUEST, "second"))
            assert second.json()["clarification"]["questions_asked"] == 2
            assert second.json()["clarification"]["question"] != first_question["question"]
            third = await client.post("/recommend", json=payload(SPORTS_REQUEST, "third"))
            assert third.json()["clarification"]["mode"] == "waiting_for_input"
            before_replay = await checkpoint(graph)
            gateway_calls = gateway.complete.await_count
            assert_replay(first_result, await client.post("/recommend", json=first_payload))
            assert_replay(second, await client.post("/recommend", json=payload(SPORTS_REQUEST, "second")))
            assert await checkpoint(graph) == before_replay
            assert gateway.complete.await_count == gateway_calls
            fetch_dense.assert_not_awaited()

            conflict = await client.post("/recommend", json={**first_payload, "top_k": 1})
            assert conflict.status_code == 409
            assert conflict.json()["code"] == "TURN_ID_CONFLICT"
            assert conflict.json()["request_id"] == conflict.headers["X-Request-ID"]
            assert await checkpoint(graph) == before_replay
            assert gateway.complete.await_count == gateway_calls

    asyncio.run(run())


def test_followup_reads_previous_turn_while_another_session_runs(baseline_app, graph):
    _, gateway, fetch_dense, _ = baseline_app
    complete = gateway.complete.side_effect

    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        async def block_query(request):
            if request.task == TaskType.QUERY_UNDERSTANDING and request.user_prompt == SPORTS_REQUEST:
                started.set()
                await release.wait()
            return await complete(request)

        gateway.complete.side_effect = block_query
        async with client_for(baseline_app) as client:
            first = asyncio.create_task(client.post("/recommend", json=payload(SPORTS_REQUEST, "shared-id")))
            await asyncio.wait_for(started.wait(), timeout=2)
            second = asyncio.create_task(client.post("/recommend", json=payload("giày nam", "answer")))
            try:
                await wait_for_calls(graph, "chat", 2)
                assert gateway.complete.await_count == 1
                other = await asyncio.wait_for(
                    client.post("/recommend", json=payload(STRICT_BUDGET_CASE.query, "shared-id", "other")),
                    timeout=2,
                )
                assert other.json()["status"] == "SUCCESS"
                assert not first.done() and not second.done()
            finally:
                release.set()
            asked, found = await asyncio.gather(first, second)
            assert asked.json()["status"] == "CLARIFICATION_REQUIRED"
            assert_sports_result(found)
            last = ShoppingRequest.model_validate((await checkpoint(graph))["shopping_request"])
            assert last.fields.max_price.model_dump() == {"amount": 2000, "currency": "INR", "operator": "<"}
            assert last.evidence["max_price"].text == SPORTS_REQUEST
            assert last.evidence["product_type"].text == "giày nam"
            assert last.questions_asked == 1
            assert "discounted_price < :max_price" in str(fetch_dense.await_args.args[1])

    asyncio.run(run())


def test_failed_retrieval_keeps_previous_checkpoint_and_can_be_retried(baseline_app, graph):
    _, _, fetch_dense, _ = baseline_app

    async def run():
        async with client_for(baseline_app) as client:
            asked = await client.post("/recommend", json=payload(SPORTS_REQUEST, "first"))
            assert asked.json()["status"] == "CLARIFICATION_REQUIRED"
            before = await checkpoint(graph)

            answer = payload("giày nam", "answer")
            fetch_dense.side_effect = OSError("Fixture catalog unavailable")
            failed = await client.post("/recommend", json=answer)
            assert failed.json()["status"] == "RETRIEVAL_FAILURE"
            assert await checkpoint(graph) == before
            conflict = await client.post("/recommend", json={**answer, "query": "tạ tay"})
            assert conflict.status_code == 409

            fetch_dense.side_effect = None
            found = await client.post("/recommend", json=answer)
            assert_sports_result(found)
            assert_replay(found, await client.post("/recommend", json=answer))
            assert fetch_dense.await_count == 2
            assert (await checkpoint(graph))["shopping_request"]["questions_asked"] == 1

    asyncio.run(run())


def test_failed_checkpoint_does_not_publish_response_or_question(baseline_app, graph, monkeypatch):
    async def fail_save(*_):
        raise OSError("Fixture checkpoint unavailable")

    async def run():
        async with client_for(baseline_app, raise_app_exceptions=False) as client:
            first = await client.post("/recommend", json=payload(SPORTS_REQUEST, "first"))
            assert first.json()["clarification"]["questions_asked"] == 1
            previous = await checkpoint(graph)

            second = payload(SPORTS_REQUEST, "second")
            with monkeypatch.context() as patch:
                patch.setattr(graph._checkpointer, "aput", fail_save)
                failed = await client.post("/recommend", json=second)
                assert failed.status_code == 500
            assert await checkpoint(graph) == previous

            retried = await client.post("/recommend", json=second)
            assert retried.json()["clarification"]["questions_asked"] == 2
            saved = await checkpoint(graph)
            assert saved["completed_turn"]["turn_id"] == "second"
            assert saved["shopping_request"]["questions_asked"] == 2
            assert_replay(retried, await client.post("/recommend", json=second))

    asyncio.run(run())


@pytest.mark.parametrize("timeout_point", ["queue", "retrieval"])
def test_timeout_does_not_commit_answer(baseline_app, graph, timeout_point):
    app, gateway, fetch_dense, _ = baseline_app
    complete = gateway.complete.side_effect

    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        async def block_first(request):
            started.set()
            await release.wait()
            return await complete(request)

        async def block_retrieval(*_):
            await release.wait()

        async with client_for(baseline_app) as client:
            first_payload = payload(SPORTS_REQUEST, "first")
            if timeout_point == "queue":
                gateway.complete.side_effect = block_first
                first = asyncio.create_task(client.post("/recommend", json=first_payload))
                await asyncio.wait_for(started.wait(), timeout=2)
            else:
                first = None
                asked = await client.post("/recommend", json=first_payload)
                assert asked.json()["status"] == "CLARIFICATION_REQUIRED"
                fetch_dense.side_effect = block_retrieval
            app.state.settings.api_request_timeout_seconds = 0.15
            answer = payload("giày nam", "answer")
            try:
                expired = await client.post("/recommend", json=answer)
                assert expired.status_code == 504
                assert expired.json()["request_id"] == expired.headers["X-Request-ID"]
                assert fetch_dense.await_count == int(timeout_point == "retrieval")
                if timeout_point == "queue":
                    gateway.complete.assert_awaited_once()
            finally:
                release.set()
                app.state.settings.api_request_timeout_seconds = 5.0
                gateway.complete.side_effect = complete
                fetch_dense.side_effect = None

            if first is not None:
                assert (await first).json()["status"] == "CLARIFICATION_REQUIRED"
            parked = await checkpoint(graph)
            assert parked["completed_turn"]["turn_id"] == "first"
            assert parked["shopping_request"]["questions_asked"] == 1
            assert parked["shopping_request"]["lifecycle"] == "clarifying"
            assert_sports_result(await client.post("/recommend", json=answer))

    asyncio.run(run())


def test_response_lost_after_commit_is_replayed(baseline_app, graph, monkeypatch):
    app, gateway, fetch_dense, _ = baseline_app
    record_turn = graph._record_turn

    async def run():
        recorded = asyncio.Event()
        wait_for_disconnect = asyncio.Event()

        async def hold_response(context):
            await record_turn(context)
            recorded.set()
            await wait_for_disconnect.wait()

        async with client_for(baseline_app) as client:
            asked = await client.post("/recommend", json=payload(SPORTS_REQUEST, "first"))
            assert asked.json()["status"] == "CLARIFICATION_REQUIRED"
            answer = payload("giày nam", "answer")
            monkeypatch.setattr(graph, "_record_turn", hold_response)
            original = asyncio.create_task(app.state.orchestrator.orchestrate(
                RecommendationRequest.model_validate(answer), request_id="lost-response",
            ))
            try:
                await asyncio.wait_for(recorded.wait(), timeout=2)
            finally:
                original.cancel()
            with pytest.raises(asyncio.CancelledError):
                await original
            committed = await checkpoint(graph)
            assert committed["completed_turn"]["turn_id"] == "answer"
            assert committed["shopping_request"]["questions_asked"] == 1
            calls = gateway.complete.await_count
            retry = await client.post("/recommend", json=answer)
            assert_sports_result(retry)
            assert retry.json() == {**committed["completed_turn"]["response"], "request_id": retry.headers["X-Request-ID"]}
            assert await checkpoint(graph) == committed
            assert gateway.complete.await_count == calls
            fetch_dense.assert_awaited_once()
            store = app.state.orchestrator.session_store
            assert [turn.user_query for turn in await store.get_history("chat")] == ["giày nam"]

    asyncio.run(run())


def test_id_binding_expires_with_session(baseline_app, graph, monkeypatch):
    app, _, _, _ = baseline_app
    now = 10.0
    monkeypatch.setattr("shopassist.api.services.recommendation_graph.monotonic", lambda: now)

    async def run():
        nonlocal now
        async with client_for(baseline_app) as client:
            asked = await client.post("/recommend", json=payload(SPORTS_REQUEST, "first"))
            assert asked.json()["status"] == "CLARIFICATION_REQUIRED"
            before = await checkpoint(graph)
            now += app.state.settings.api_session_ttl_seconds
            fresh = await client.post("/recommend", json=payload(STRICT_BUDGET_CASE.query, "first"))
            assert fresh.json()["status"] == "SUCCESS"
            after = await checkpoint(graph)
            assert after["shopping_request"]["request_id"] != before["shopping_request"]["request_id"]
            assert after["shopping_request"]["questions_asked"] == 0

    asyncio.run(run())


@pytest.mark.parametrize("orchestration", ["legacy", "langgraph"])
def test_turn_id_api_contract(baseline_app):
    async def run():
        async with client_for(baseline_app) as client:
            for invalid in (
                {"query": STRICT_BUDGET_CASE.query, "turn_id": "first"},
                payload(STRICT_BUDGET_CASE.query, "first", session_id="  "),
                payload(STRICT_BUDGET_CASE.query, "  "),
            ):
                assert (await client.post("/recommend", json=invalid)).status_code == 422
            response = await client.post("/recommend", json=payload(STRICT_BUDGET_CASE.query, "first"))
            assert response.status_code == 200
            assert response.json()["status"] == "SUCCESS"

    asyncio.run(run())
