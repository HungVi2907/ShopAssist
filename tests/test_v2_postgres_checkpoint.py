"""Stage 08 API acceptance on an isolated PostgreSQL test schema."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest
from psycopg import AsyncConnection, sql
from psycopg.rows import dict_row

from shopassist.api.config import APISettings
from shopassist.api.dependencies import get_settings
from shopassist.api.services.postgres_checkpoint import PostgresSession, _lock_key, setup_postgres_checkpoints
from shopassist.llm_gateway.schemas import TaskType
from test_phase18_lifecycle import patch_local_dependencies
from test_v2_single_turn_baseline import SPORTS_REQUEST, STRICT_BUDGET_CASE, baseline_app, catalog
from test_v2_turn_idempotency import assert_replay, assert_sports_result, case, orchestration, payload

pytestmark = pytest.mark.postgres


@pytest.fixture
def postgres_settings():
    dsn = os.environ.get("SHOPASSIST_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set SHOPASSIST_TEST_POSTGRES_DSN to a dedicated test database")
    settings = APISettings(
        _env_file=None, API_ORCHESTRATION="langgraph", API_CHECKPOINT_BACKEND="postgres",
        API_CHECKPOINT_POSTGRES_DSN=dsn, API_CHECKPOINT_POSTGRES_SCHEMA=f"shopassist_test_{uuid4().hex}",
        API_REQUEST_TIMEOUT_SECONDS=12, API_MAX_TOP_K=2, API_RERANKING_METHOD="RRF",
    )
    yield settings

    async def drop_schema():
        async with db_connection(settings) as connection:
            await connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(settings.api_checkpoint_postgres_schema)),
            )

    asyncio.run(drop_schema())


@pytest.fixture
def worker_factory(baseline_app, monkeypatch, tmp_path):
    main, _, _, _ = patch_local_dependencies(monkeypatch, tmp_path, gateway_enabled=False)
    source = baseline_app[0].state.orchestrator
    for name, service in (
        ("QueryUnderstandingEngine", source.query_engine),
        ("PreferenceRepresentationService", source.preference_service),
        ("HybridRetrievalService", source.hybrid_service),
        ("RerankingService", source.reranking_service),
        ("RecommendationService", source.recommendation_service),
    ):
        monkeypatch.setattr(main, name, lambda service=service, **kwargs: service)

    def create(settings):
        app = main.create_app(settings)
        app.dependency_overrides[get_settings] = lambda: settings
        return app

    return create


@asynccontextmanager
async def db_connection(settings):
    dsn = settings.api_checkpoint_postgres_dsn.get_secret_value()
    async with await AsyncConnection.connect(dsn, autocommit=True, row_factory=dict_row) as connection:
        await connection.execute(
            sql.SQL("SET search_path TO {}").format(sql.Identifier(settings.api_checkpoint_postgres_schema)),
        )
        yield connection


@asynccontextmanager
async def worker_client(app, *, raise_app_exceptions=True):
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def post(client, request):
    return await client.post("/api/v1/recommend", json=request)


async def stored_checkpoint(app, session_id="chat"):
    store = app.state.orchestrator._graph._postgres_checkpoint
    async with store.session(session_id) as session:
        return await session.saver.aget_tuple({"configurable": {"thread_id": session_id, "checkpoint_ns": ""}})


async def wait_for_lock_queue(settings, session_id, count):
    key = _lock_key(settings.api_checkpoint_postgres_schema, "session", session_id) & ((1 << 64) - 1)

    async def poll(connection):
        while True:
            cursor = await connection.execute("""
                SELECT count(*) AS waiting FROM pg_locks
                 WHERE locktype = 'advisory' AND classid = %s::oid AND objid = %s::oid
                   AND objsubid = 1 AND NOT granted
                """, (key >> 32, key & 0xFFFFFFFF))
            if (await cursor.fetchone())["waiting"] >= count:
                return
            await asyncio.sleep(0.01)

    async with db_connection(settings) as connection:
        await asyncio.wait_for(poll(connection), timeout=4)


def test_postgres_startup_requires_explicit_schema_setup(postgres_settings, worker_factory):
    async def run():
        app = worker_factory(postgres_settings)
        with pytest.raises(RuntimeError, match="run the checkpoint schema setup"):
            async with worker_client(app):
                pytest.fail("Startup must fail when the schema is missing")

        async with db_connection(postgres_settings) as connection:
            cursor = await connection.execute("SELECT to_regnamespace(%s) AS name", (postgres_settings.api_checkpoint_postgres_schema,))
            assert (await cursor.fetchone())["name"] is None

        await setup_postgres_checkpoints(postgres_settings)
        await setup_postgres_checkpoints(postgres_settings)
        configured = worker_factory(postgres_settings)
        async with worker_client(configured) as client:
            response = await post(client, {"query": STRICT_BUDGET_CASE.query})
            assert response.json()["status"] == "SUCCESS"
            store = configured.state.orchestrator._graph._postgres_checkpoint
        assert store._pool.closed and store._cleanup.done()

    asyncio.run(run())


def test_restart_keeps_sports_budget_and_old_replays(postgres_settings, worker_factory, baseline_app):
    _, gateway, fetch_dense, _ = baseline_app
    dense_rows, _, _, _ = fetch_dense.return_value

    async def apply_budget(count_sql, dense_sql, count_params, dense_params):
        matches = [row for row in dense_rows if row[4] < dense_params["max_price"]]
        return matches, 0.0, 0.0, len(matches)

    fetch_dense.side_effect = apply_budget

    async def run():
        await setup_postgres_checkpoints(postgres_settings)
        first = payload(SPORTS_REQUEST, "first")
        other_first = payload(SPORTS_REQUEST.replace("2.000", "1.600"), "first", "other")
        answer = payload("giày nam", "answer")
        async with worker_client(worker_factory(postgres_settings)) as client:
            asked, other_asked = await asyncio.gather(post(client, first), post(client, other_first))
            assert asked.json()["clarification"]["questions_asked"] == other_asked.json()["clarification"]["questions_asked"] == 1

        restarted = worker_factory(postgres_settings)
        async with worker_client(restarted) as client:
            found = await post(client, answer)
            assert_sports_result(found)
            assert fetch_dense.await_args.args[3]["max_price"] == 2000
            assert "discounted_price < :max_price" in str(fetch_dense.await_args.args[1])
            saved = (await stored_checkpoint(restarted)).checkpoint["channel_values"]["shopping_request"]
            assert saved["fields"]["max_price"] == {"amount": 2000, "operator": "<", "currency": "INR"}
            assert saved["evidence"]["max_price"]["text"] == SPORTS_REQUEST
            assert saved["fields"]["audience"] == "men"

            other = await post(client, payload("giày nam", "answer", "other"))
            assert_sports_result(other)
            assert fetch_dense.await_args.args[3]["max_price"] == 1600
            assert [p["product_id"] for p in other.json()["products"]] == ["nike-men"]

        gateway_calls = gateway.complete.await_count
        async with worker_client(worker_factory(postgres_settings)) as client:
            assert_replay(asked, await post(client, first))
            assert_replay(found, await post(client, answer))
            conflict = await post(client, {**first, "language": "en"})
            assert conflict.status_code == 409
            assert conflict.json()["code"] == "TURN_ID_CONFLICT"
            assert gateway.complete.await_count == gateway_calls
            assert fetch_dense.await_count == 2

    asyncio.run(run())


def test_separate_workers_share_lock_and_process_waiters_in_order(postgres_settings, worker_factory, baseline_app):
    _, gateway, _, _ = baseline_app
    complete = gateway.complete.side_effect

    async def run():
        await setup_postgres_checkpoints(postgres_settings)
        started, release = asyncio.Event(), asyncio.Event()

        async def block_first(request):
            if request.task == TaskType.QUERY_UNDERSTANDING and request.user_prompt == SPORTS_REQUEST and not started.is_set():
                started.set()
                await release.wait()
            return await complete(request)

        gateway.complete.side_effect = block_first
        worker_a, worker_b = worker_factory(postgres_settings), worker_factory(postgres_settings)
        async with worker_client(worker_a) as client_a, worker_client(worker_b) as client_b:
            original = payload(SPORTS_REQUEST, "first")
            first = asyncio.create_task(post(client_a, original))
            try:
                await asyncio.wait_for(started.wait(), timeout=4)
                duplicate = asyncio.create_task(post(client_b, original))
                await wait_for_lock_queue(postgres_settings, "chat", 1)
                second = asyncio.create_task(post(client_b, payload(SPORTS_REQUEST, "second")))
                await wait_for_lock_queue(postgres_settings, "chat", 2)
                answer = asyncio.create_task(post(client_a, payload("giày nam", "answer")))
                await wait_for_lock_queue(postgres_settings, "chat", 3)
                assert gateway.complete.await_count == 1

                independent = await post(client_b, payload(STRICT_BUDGET_CASE.query, "first", "other"))
                assert independent.json()["status"] == "SUCCESS"
                assert not any(task.done() for task in (first, duplicate, second, answer))
            finally:
                release.set()

            a, retry, b, found = await asyncio.gather(first, duplicate, second, answer)
            assert_replay(a, retry)
            assert a.json()["clarification"]["questions_asked"] == 1
            assert b.json()["clarification"]["questions_asked"] == 2
            assert_sports_result(found)
            saved = (await stored_checkpoint(worker_b)).checkpoint["channel_values"]["shopping_request"]
            assert saved["questions_asked"] == 2 and saved["lifecycle"] == "ready_to_search"

    asyncio.run(run())


@pytest.mark.parametrize("failure_mode", ["retrieval", "before_commit", "timeout_before_commit"])
def test_failed_turn_rolls_back_checkpoint_and_response(postgres_settings, worker_factory, baseline_app, monkeypatch, failure_mode):
    _, _, fetch_dense, _ = baseline_app
    complete_turn = PostgresSession.complete_turn

    async def run():
        written = asyncio.Event()

        async def fail_after_writing(self, turn_id, response):
            await complete_turn(self, turn_id, response)
            written.set()
            if failure_mode == "timeout_before_commit":
                await asyncio.Event().wait()
            raise RuntimeError("Fixture failure before commit")

        await setup_postgres_checkpoints(postgres_settings)
        answer = payload("giày nam", "answer")
        original = worker_factory(postgres_settings)
        async with worker_client(original, raise_app_exceptions=False) as client:
            assert (await post(client, payload(SPORTS_REQUEST, "first"))).json()["status"] == "CLARIFICATION_REQUIRED"
            previous = await stored_checkpoint(original)
            with monkeypatch.context() as patch:
                if failure_mode == "retrieval":
                    patch.setattr(fetch_dense, "side_effect", OSError("Fixture catalog unavailable"))
                else:
                    patch.setattr(PostgresSession, "complete_turn", fail_after_writing)
                if failure_mode == "timeout_before_commit":
                    patch.setattr(postgres_settings, "api_request_timeout_seconds", 0.8)
                failed = await post(client, answer)
                if failure_mode == "retrieval":
                    assert failed.json()["status"] == "RETRIEVAL_FAILURE"
                else:
                    assert written.is_set()
                    assert failed.status_code == (504 if failure_mode == "timeout_before_commit" else 500)
            assert (await stored_checkpoint(original)).checkpoint["id"] == previous.checkpoint["id"]
            async with db_connection(postgres_settings) as connection:
                row = await (await connection.execute(
                    "SELECT response FROM shopassist_turns WHERE session_id = 'chat' AND turn_id = 'answer'",
                )).fetchone()
                assert row == {"response": None}

        async with worker_client(worker_factory(postgres_settings)) as client:
            assert (await post(client, {**answer, "query": "tạ tay"})).status_code == 409
            assert_sports_result(await post(client, answer))

    asyncio.run(run())


def test_timeout_while_waiting_for_another_worker_releases_connection(postgres_settings, worker_factory, baseline_app):
    _, gateway, _, _ = baseline_app
    complete = gateway.complete.side_effect

    async def run():
        await setup_postgres_checkpoints(postgres_settings)
        started, release = asyncio.Event(), asyncio.Event()

        async def block_query(request):
            if request.task == TaskType.QUERY_UNDERSTANDING and request.user_prompt == SPORTS_REQUEST:
                started.set()
                await release.wait()
            return await complete(request)

        gateway.complete.side_effect = block_query
        worker_a = worker_factory(postgres_settings)
        short_timeout = postgres_settings.model_copy(update={"api_request_timeout_seconds": 0.3})
        worker_b = worker_factory(short_timeout)
        async with worker_client(worker_a) as client_a, worker_client(worker_b) as client_b:
            first = asyncio.create_task(post(client_a, payload(SPORTS_REQUEST, "first")))
            answer = payload("giày nam", "answer")
            try:
                await asyncio.wait_for(started.wait(), timeout=4)
                timed_out = await post(client_b, answer)
                assert timed_out.status_code == 504
                assert gateway.complete.await_count == 1
            finally:
                release.set()
            assert (await first).json()["clarification"]["questions_asked"] == 1
            short_timeout.api_request_timeout_seconds = 12
            result = await post(client_b, answer)
            assert_sports_result(result)
            assert_replay(result, await post(client_b, answer))

    asyncio.run(run())


def test_ttl_removes_checkpoint_and_retry_records(postgres_settings, worker_factory):
    async def expire(session_id):
        async with db_connection(postgres_settings) as connection:
            await connection.execute(
                "UPDATE shopassist_sessions SET expires_at = clock_timestamp() - interval '1 second' WHERE session_id = %s",
                (session_id,),
            )

    async def run():
        await setup_postgres_checkpoints(postgres_settings)
        app = worker_factory(postgres_settings)
        async with worker_client(app) as client:
            for session_id in ("expired-on-read", "expired-in-sweep", "active"):
                assert (await post(client, payload(SPORTS_REQUEST, "first", session_id))).json()["status"] == "CLARIFICATION_REQUIRED"
            old = await stored_checkpoint(app, "expired-on-read")
            store = app.state.orchestrator._graph._postgres_checkpoint
            async with store.session("expired-in-sweep"):
                await expire("expired-in-sweep")
                assert await store.prune_expired() == 0

            await expire("expired-in-sweep")
            assert await store.prune_expired() == 1
            async with db_connection(postgres_settings) as connection:
                for table in ("shopassist_sessions", "shopassist_turns", "checkpoints", "checkpoint_blobs", "checkpoint_writes"):
                    cursor = await connection.execute(sql.SQL("SELECT 1 FROM {} WHERE {} = %s").format(
                        sql.Identifier(table), sql.Identifier("session_id" if table.startswith("shopassist_") else "thread_id"),
                    ), ("expired-in-sweep",))
                    assert await cursor.fetchone() is None
            await expire("expired-on-read")
            new = await post(client, payload(STRICT_BUDGET_CASE.query, "first", "expired-on-read"))
            assert new.json()["status"] == "SUCCESS"
            fresh = await stored_checkpoint(app, "expired-on-read")
            assert old.checkpoint["channel_values"]["shopping_request"]["request_id"] != (
                fresh.checkpoint["channel_values"]["shopping_request"]["request_id"]
            )
            assert (await post(client, payload(SPORTS_REQUEST, "first", "active"))).json()["clarification"]["questions_asked"] == 1

    asyncio.run(run())
