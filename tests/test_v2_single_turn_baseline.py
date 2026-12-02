"""Fixed offline V1 contract for comparing the LangGraph rollout."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import numpy as np
import pytest
from pydantic import ValidationError

from shopassist.api.config import APISettings
from shopassist.api.dependencies import get_settings
from shopassist.api.main import create_app
from shopassist.api.services.orchestrator import RecommendationOrchestrator
from shopassist.api.services.shopping_request import PendingQuestion, ShoppingFields, ShoppingRequest
from shopassist.api.session import InMemorySessionStore
from shopassist.llm.constraints import parse_constraints
from shopassist.llm.query_understanding import QueryUnderstandingEngine
from shopassist.llm.transformation import ExtractedShoppingIntent
from shopassist.llm_gateway.errors import ErrorCategory, GatewayError, ReasonCode
from shopassist.llm_gateway.schemas import GatewayResponse, GatewayUsage, TaskType
from shopassist.preferences.service import PreferenceRepresentationService
from shopassist.recommendation.core import RecommendationService
from shopassist.recommendation.local import LocalRecommendationGenerator
from shopassist.reranking import MappingProductTextProvider, RerankingConfig, RerankingMethod, RerankingService
from shopassist.retrieval.hybrid import HybridRetrievalService
from shopassist.retrieval.tfidf import SearchResult


PIPELINE = (
    "phase8_query_understanding",
    "phase9_preferences",
    "phase10_hybrid_retrieval",
    "phase11_reranking",
    "phase12_recommendation",
)
RATING_POLICY = {"rating_null_policy": "null ratings do not satisfy a minimum rating"}
FOOTWEAR = {"category": "Footwear", **RATING_POLICY}
PUMA_FOOTWEAR = {**FOOTWEAR, "brand": "Puma"}
BAGS = {"category": "Bags, Wallets & Belts", **RATING_POLICY}
SPORTS_REQUEST = "Tìm đồ thể thao dưới 2.000 INR"


@dataclass(frozen=True)
class BaselineCase:
    query: str
    extracted_product: str | None
    status: str | None
    completed_stages: int
    product_ids: tuple[str, ...] = ()
    applied_constraints: dict[str, str] = field(default_factory=dict)
    price_filter: tuple[str, int] | None = None
    dense_product_id: str | None = None
    normalized_prompt: str | None = None
    failure: str | None = None
    http_status: int = 200


STRICT_BUDGET_CASE = BaselineCase(
    "Puma running shoes under 2000 INR", "running shoes", "SUCCESS", 5,
    ("puma-z", "puma-a"), PUMA_FOOTWEAR, ("<", 2000), dense_product_id="puma-z",
)


CASES = [
    pytest.param(STRICT_BUDGET_CASE, id="strict-budget-and-ranking"),
    pytest.param(
        BaselineCase(
            "Puma running shoes up to 2000 INR", "running shoes", "SUCCESS", 5,
            ("puma-z", "puma-boundary"), PUMA_FOOTWEAR, ("<=", 2000), dense_product_id="puma-z",
        ),
        id="inclusive-budget",
    ),
    pytest.param(
        BaselineCase(SPORTS_REQUEST, "sporting goods", "CLARIFICATION_REQUIRED", 1),
        id="unclear-product-type",
    ),
    pytest.param(
        BaselineCase("running shoes around 2000 INR", "running shoes", "CLARIFICATION_REQUIRED", 1),
        id="ambiguous-budget",
    ),
    pytest.param(
        BaselineCase("running shoes under 500 USD", "running shoes", "CLARIFICATION_REQUIRED", 1),
        id="native-foreign-currency",
    ),
    pytest.param(
        BaselineCase(
            "Nike running shoes under 1000 INR", "running shoes", "NO_RESULTS", 3,
            applied_constraints={**FOOTWEAR, "brand": "Nike"}, price_filter=("<", 1000),
        ),
        id="catalog-empty-after-filtering",
    ),
    pytest.param(
        BaselineCase(
            "Puma running shoes under 2000 INR", "running shoes", "RETRIEVAL_FAILURE", 3,
            price_filter=("<", 2000), failure="catalog",
        ),
        id="retrieval-failure",
    ),
    pytest.param(
        BaselineCase(
            "Puma running shoes under 2000 INR", "running shoes", "DETERMINISTIC_FALLBACK", 5,
            ("puma-z", "puma-a"), PUMA_FOOTWEAR, ("<", 2000),
            dense_product_id="puma-z", failure="generation",
        ),
        id="generation-fallback",
    ),
    pytest.param(
        BaselineCase(
            "Puma running shoes under 2000 INR", "running shoes", None, 0,
            failure="deadline", http_status=504,
        ),
        id="parent-deadline",
    ),
    pytest.param(
        BaselineCase(
            "già thể thao nam", "sneakers", "SUCCESS", 5,
            ("nike-men", "puma-boundary"), FOOTWEAR, normalized_prompt="giày thể thao nam",
        ),
        id="vietnamese-shoe-typo",
    ),
    pytest.param(
        BaselineCase(
            "laptop sleeve", "laptop", "SUCCESS", 5,
            ("sleeve",), BAGS, dense_product_id="backpack",
        ),
        id="laptop-sleeve-excludes-backpack",
    ),
]


@pytest.fixture
def catalog():
    # Lexical ranking puts the backpack, women's shoe and exact-price shoe ahead of valid alternatives.
    rows = [
        ("backpack", "Laptop Backpack", BAGS["category"], None, 750, None),
        ("sleeve", "Sleeve for a Laptop", BAGS["category"], None, 850, None),
        ("nike-women", "Nike Road Running Shoes", "Footwear", "Nike", 1400, "Women"),
        ("nike-men", "Nike Track Running Shoes", "Footwear", "Nike", 1500, "Men"),
        ("puma-boundary", "Puma Trail Running Shoes", "Footwear", "Puma", 2000, "Men"),
        ("puma-a", "Puma Road Running Shoes", "Footwear", "Puma", 1800, "Men"),
        ("puma-z", "Puma Track Running Shoes", "Footwear", "Puma", 1999, "Men"),
        ("casual-men", "Men's Casual Shoes", "Footwear", None, 950, "Men"),
        ("sports-equipment", "Training Resistance Bands", "Sports & Fitness", None, 600, None),
        ("dumbbell", "Dumbbells 2 kg", "Sports & Fitness", None, 1600, None),
    ]
    lexical_rows = []
    product_text = {}
    for rank, (product_id, name, category, brand, price, audience) in enumerate(rows, 1):
        lexical_rows.append(SearchResult(rank, product_id, name, category, brand, price, 1.0 / rank))
        specifications = f" | Specifications: Ideal For: {audience}" if audience else ""
        product_text[product_id] = f"Product: {name}{specifications}"
    return lexical_rows, product_text


@pytest.fixture
def baseline_app(case, catalog, orchestration):
    async def complete(request):
        is_extraction = request.task == TaskType.QUERY_UNDERSTANDING
        if case.failure == "deadline":
            raise GatewayError(
                request_id=request.request_id, task_id=request.task_id,
                category=ErrorCategory.DEADLINE_EXCEEDED, reason_code=ReasonCode.DEADLINE_EXCEEDED,
                source="deadline", deadline_scope="parent",
            )
        if not is_extraction and case.failure == "generation":
            raise GatewayError(
                request_id=request.request_id, task_id=request.task_id,
                category=ErrorCategory.INVALID_OUTPUT, reason_code=ReasonCode.INVALID_OUTPUT,
                source="provider",
            )

        if is_extraction:
            payload = ExtractedShoppingIntent(
                product=case.extracted_product, brand=None, budget=None, rating=None, preferences=[],
            )
        else:
            # Select the first provided catalog fact for every supplied product.
            product_keys = json.loads(request.user_prompt)["products"]
            payload = request.response_schema.model_validate({key: [1] for key in product_keys})

        response = Mock(
            spec=GatewayResponse, payload=payload, raw_text=payload.model_dump_json(),
            model="fixture-ollama", usage=GatewayUsage(input_tokens=5, output_tokens=2, total_tokens=7),
            latency_ms=0,
        )
        response.model_dump.return_value = {}
        return response

    gateway = SimpleNamespace(complete=AsyncMock(side_effect=complete), record_fallback=Mock())
    lexical_rows, product_text = catalog
    tfidf = SimpleNamespace(is_fitted=True, search=Mock(return_value=lexical_rows))
    query_encoder = SimpleNamespace(
        encode_query_async=AsyncMock(return_value=np.array([1.0] + [0.0] * 383, dtype=np.float32)),
    )
    hybrid = HybridRetrievalService(engine=None, tfidf_index=tfidf, query_encoder=query_encoder)
    dense_rows = [
        (row.product_id, row.product_name, row.category, row.brand, row.discounted_price,
         None, 0.1, None, [], "")
        for row in lexical_rows if row.product_id == case.dense_product_id
    ]
    fetch_dense = AsyncMock(return_value=(dense_rows, 0.0, 0.0, len(dense_rows)))
    if case.failure == "catalog":
        fetch_dense.side_effect = OSError("Fixture catalog unavailable")
    hybrid._fetch_dense_rows = fetch_dense

    settings = APISettings(
        API_ORCHESTRATION=orchestration, API_RERANKING_METHOD="RRF", API_MAX_TOP_K=2,
        API_RETRIEVAL_TOP_N=20, API_REQUEST_TIMEOUT_SECONDS=5.0,
    )
    app = create_app(settings=settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.orchestrator = RecommendationOrchestrator(
        query_engine=QueryUnderstandingEngine(gateway=gateway, gateway_native=True, catalog_brands={"Puma", "Nike"}),
        preference_service=PreferenceRepresentationService(),
        hybrid_service=hybrid,
        reranking_service=RerankingService(
            MappingProductTextProvider(product_text), config=RerankingConfig(top_k=2, method=RerankingMethod.RRF),
            require_catalog_type=True,
        ),
        recommendation_service=RecommendationService(gateway=gateway, local_generator=LocalRecommendationGenerator(gateway=gateway)),
        session_store=InMemorySessionStore(),
        settings=settings,
    )
    return app, gateway, fetch_dense, tfidf.search


@pytest.mark.parametrize("path", ["/api/v1/recommend", "/recommend"])
@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("orchestration", ["legacy", "langgraph"])
def test_single_turn_v1_baseline(case, path, baseline_app, orchestration, caplog):
    app, gateway, fetch_dense, lexical_search = baseline_app
    graph_logger = "shopassist.api.services.recommendation_graph"
    caplog.set_level(logging.DEBUG, logger=graph_logger)

    async def post():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            return await client.post(path, json={"query": case.query, "top_k": 2, "language": "en"})

    response = asyncio.run(post())
    body = response.json()
    assert response.status_code == case.http_status, body
    assert body["request_id"] == response.headers["X-Request-ID"]
    graph_trace = [record.args for record in caplog.records if record.name == graph_logger]
    if orchestration == "langgraph":
        assert graph_trace
        assert all(event[0] == body["request_id"] for event in graph_trace)
        if case.http_status == 200:
            assert graph_trace[-1][1:] == ("build_response", "__end__", case.status)
        if case.status == "CLARIFICATION_REQUIRED":
            assert [event[1] for event in graph_trace] == [
                "guard_input", "understand_query", "validate_constraints", "build_response",
            ]
            assert graph_trace[-2][2:] == ("build_response", "CLARIFICATION_REQUIRED")
    else:
        assert not graph_trace
    gateway_requests = [call.args[0] for call in gateway.complete.await_args_list]
    expected_tasks = [TaskType.QUERY_UNDERSTANDING]
    if case.completed_stages == len(PIPELINE):
        expected_tasks.append(TaskType.RECOMMENDATION_GENERATION)
    assert [request.task for request in gateway_requests] == expected_tasks
    assert gateway_requests[0].user_prompt == (case.normalized_prompt or case.query)
    reached_retrieval = case.completed_stages >= 3
    assert fetch_dense.await_count == int(reached_retrieval)
    assert lexical_search.call_count == int(reached_retrieval and case.failure != "catalog")

    if case.price_filter:
        operator, amount = case.price_filter
        count_sql, dense_sql, count_params, dense_params = fetch_dense.await_args.args
        for statement, params in [(count_sql, count_params), (dense_sql, dense_params)]:
            assert f"discounted_price {operator} :max_price" in str(statement)
            assert params["max_price"] == amount

    if case.http_status == 504:
        assert body["error"] == "Gateway Timeout"
        assert set(body) == {"request_id", "error", "message"}
        return

    assert body["status"] == case.status, body["overview"]
    assert body["metadata"]["applied_constraints"] == case.applied_constraints
    assert body["metadata"]["recommended_count"] == len(case.product_ids)
    assert body["metadata"]["session_id"] is None
    assert body["metadata"]["reranking_method"] == "RRF"
    fallback_used = case.status == "DETERMINISTIC_FALLBACK"
    assert body["metadata"]["fallback_used"] is fallback_used
    assert gateway.record_fallback.call_count == int(fallback_used)
    assert tuple(body["usage"]["stage_latencies_ms"]) == PIPELINE[:case.completed_stages]
    assert tuple(product["product_id"] for product in body["products"]) == case.product_ids
    for product in body["products"]:
        evidence_ids = {evidence["evidence_id"] for evidence in product["available_evidence"]}
        assert evidence_ids
        assert all(set(claim["evidence_ids"]) <= evidence_ids for claim in product["strengths"])


@pytest.mark.parametrize("orchestration", ["legacy", "langgraph"])
@pytest.mark.parametrize("case", [BaselineCase(
    "Puma running shoes above 1800 INR and at least 4 stars", "running shoes", "SUCCESS", 5,
)])
def test_price_floor_and_minimum_rating_both_reach_catalog(case, baseline_app):
    app, _, fetch_dense, lexical_search = baseline_app
    ratings = {"puma-a": 4.8, "puma-z": 4.2, "puma-boundary": 3.9}
    for row in lexical_search.return_value:
        row.metadata["rating"] = ratings.get(row.product_id)

    async def post():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            return await client.post("/recommend", json={"query": case.query, "language": "en"})

    response = asyncio.run(post())
    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "SUCCESS", body["overview"]
    assert [product["product_id"] for product in body["products"]] == ["puma-z"]
    _, dense_sql, _, dense_params = fetch_dense.await_args.args
    assert "discounted_price > :min_price" in str(dense_sql)
    assert dense_params["min_price"] == 1800
    assert dense_params["min_rating"] == 4


@pytest.mark.parametrize("orchestration", ["langgraph"])
@pytest.mark.parametrize("case", [STRICT_BUDGET_CASE])
def test_shared_graph_isolates_concurrent_requests(case, baseline_app):
    app, gateway, fetch_dense, _ = baseline_app

    async def run():
        path = "/api/v1/recommend"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            search, rejected = await asyncio.gather(
                client.post(path, json={"query": case.query, "top_k": 2, "session_id": "shopping"}),
                client.post(path, json={"query": "running shoes no leather", "session_id": "rejected"}),
            )

        assert search.status_code == rejected.status_code == 200
        assert search.json()["status"] == "SUCCESS"
        assert search.json()["metadata"]["session_id"] == "shopping"
        assert rejected.json()["status"] == "UNSUPPORTED_INTENT"
        assert rejected.json()["metadata"]["session_id"] == "rejected"
        assert rejected.json()["products"] == []
        assert gateway.complete.await_count == 2
        fetch_dense.assert_awaited_once()
        store = app.state.orchestrator.session_store
        assert [turn.user_query for turn in await store.get_history("shopping")] == [case.query]
        assert await store.get_history("rejected") == []

    asyncio.run(run())


@pytest.mark.parametrize(
    ("query", "bounds"),
    [
        (SPORTS_REQUEST, (None, 2000)),
        ("giày dưới 1.000.000 INR", (None, 1000000)),
        ("shoes under 2.000 INR", (None, 2)),
        ("giày dưới 1999.50 INR", (None, 1999.50)),
        ("giày trên 1.000 INR và tối đa 2.000 INR", (1000, 2000)),
    ],
)
def test_vietnamese_grouped_budget_preserves_full_amount(query, bounds):
    parsed = parse_constraints(query)
    assert parsed.issues == []
    assert (parsed.min_price, parsed.max_price) == bounds


@pytest.fixture
def session_graph(baseline_app):
    app, gateway, _, _ = baseline_app
    return app, gateway, app.state.orchestrator._graph


async def post_shopping_turn(client, query, session_id=None):
    payload = {"query": query, "top_k": 2}
    if session_id is not None:
        payload["session_id"] = session_id
    return await client.post("/api/v1/recommend", json=payload)


async def saved_request(graph, session_id):
    snapshot = await graph._session_graph.aget_state({"configurable": {"thread_id": session_id}})
    assert set(snapshot.values) == {"shopping_request"}
    return ShoppingRequest.model_validate(snapshot.values["shopping_request"])


@pytest.mark.parametrize("orchestration", ["langgraph"])
@pytest.mark.parametrize("case", [STRICT_BUDGET_CASE], ids=["strict-budget"])
def test_shopping_checkpoint_reads_back_fields_and_evidence(case, session_graph, caplog):
    app, gateway, graph = session_graph
    caplog.set_level(logging.DEBUG, logger="shopassist.api.services.recommendation_graph")

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            first = await post_shopping_turn(client, case.query, "chat-a")
            assert first.json()["status"] == "SUCCESS"
            saved = await saved_request(graph, "chat-a")
            assert saved.lifecycle == "ready_to_search"
            assert saved.fields.category == "Footwear"
            assert saved.fields.brand == "Puma"
            assert saved.fields.max_price.model_dump() == {"amount": 2000.0, "currency": "INR", "operator": "<"}
            assert saved.evidence["max_price"].text == case.query
            assert saved.evidence["max_price"].turn_id == gateway.complete.await_args_list[0].args[0].request_id

            other = await post_shopping_turn(client, "running shoes up to 2500 INR", "chat-b")
            assert other.json()["status"] == "SUCCESS"
            second = await saved_request(graph, "chat-b")
            assert second.request_id != saved.request_id
            assert second.fields.brand is None
            assert second.fields.max_price.model_dump() == {"amount": 2500.0, "currency": "INR", "operator": "<="}

            short_turn = await post_shopping_turn(client, "Something nice", "chat-a")
            assert short_turn.json()["status"] == "CLARIFICATION_REQUIRED"
            assert await saved_request(graph, "chat-a") == saved
            assert await saved_request(graph, "chat-b") == second
            assert any(
                short_turn.headers["X-Request-ID"] in entry.getMessage()
                and "node=load_request next=guard_input reason=ready_to_search" in entry.getMessage()
                for entry in caplog.records
            )

            replacement = await post_shopping_turn(client, "running shoes up to 2500 INR", "chat-a")
            assert replacement.json()["status"] == "SUCCESS"
            new_request = await saved_request(graph, "chat-a")
            assert new_request.request_id != saved.request_id
            assert new_request.fields == second.fields
            assert new_request.questions_asked == 0 and new_request.pending_question is None

    asyncio.run(run())


@pytest.mark.parametrize("orchestration", ["langgraph"])
@pytest.mark.parametrize("case", [STRICT_BUDGET_CASE], ids=["strict-budget"])
def test_shopping_checkpoint_expires_and_stateless_turns_skip_persistence(session_graph, monkeypatch):
    app, _, graph = session_graph
    now = 10.0
    monkeypatch.setattr("shopassist.api.services.recommendation_graph.monotonic", lambda: now)
    ttl = app.state.settings.api_session_ttl_seconds

    async def run():
        nonlocal now
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await post_shopping_turn(client, STRICT_BUDGET_CASE.query, "idle")).json()["status"] == "SUCCESS"
            expired = await saved_request(graph, "idle")
            assert (await post_shopping_turn(client, STRICT_BUDGET_CASE.query, "active")).json()["status"] == "SUCCESS"
            active = await saved_request(graph, "active")

            now += ttl / 2
            assert (await post_shopping_turn(client, "Something nice", "active")).json()["status"] == "CLARIFICATION_REQUIRED"

            now += ttl / 2
            assert (await post_shopping_turn(client, STRICT_BUDGET_CASE.query)).json()["status"] == "SUCCESS"
            assert {item.config["configurable"]["thread_id"] for item in graph._checkpointer.list(None)} == {"active"}
            assert await saved_request(graph, "active") == active

            response = await post_shopping_turn(client, "Something nice", "idle")
            assert response.json()["status"] == "CLARIFICATION_REQUIRED"
            draft = await saved_request(graph, "idle")
            assert draft.request_id != expired.request_id
            assert draft.lifecycle == "clarifying"
            assert draft.fields == ShoppingFields()
            assert draft.evidence == {}
            assert draft.questions_asked == 0 and draft.pending_question is None

    asyncio.run(run())


@pytest.mark.parametrize("orchestration", ["langgraph"])
@pytest.mark.parametrize("case", [STRICT_BUDGET_CASE], ids=["strict-budget"])
def test_failed_turn_preserves_last_completed_shopping_request(session_graph):
    app, gateway, graph = session_graph

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await post_shopping_turn(client, STRICT_BUDGET_CASE.query, "chat-a")).json()["status"] == "SUCCESS"
            saved = await saved_request(graph, "chat-a")
            complete = gateway.complete.side_effect
            gateway.complete.side_effect = GatewayError(
                request_id="fixture", task_id="fixture", category=ErrorCategory.DEADLINE_EXCEEDED,
                reason_code=ReasonCode.DEADLINE_EXCEEDED, source="deadline", deadline_scope="parent",
            )
            assert (await post_shopping_turn(client, "running shoes up to 2500 INR", "chat-a")).status_code == 504
            assert await saved_request(graph, "chat-a") == saved

            gateway.complete.side_effect = complete
            next_turn = await post_shopping_turn(client, "running shoes up to 2500 INR", "chat-a")
            assert next_turn.json()["status"] == "SUCCESS"
            assert (await saved_request(graph, "chat-a")).fields.max_price.amount == 2500

    asyncio.run(run())


def test_shopping_request_validates_evidence_and_question_lifecycle():
    with pytest.raises(ValidationError, match="confirmed field must have evidence"):
        ShoppingRequest(fields=ShoppingFields(brand="Puma"))

    question = PendingQuestion(field="product_type", text="Which product would you like?")
    with pytest.raises(ValidationError, match="pending question requires"):
        ShoppingRequest(pending_question=question)
    assert ShoppingRequest(pending_question=question, questions_asked=1).lifecycle == "clarifying"

    with pytest.raises(ValidationError, match="requires two questions already asked"):
        ShoppingRequest(lifecycle="waiting_for_input", questions_asked=1)
    assert ShoppingRequest(lifecycle="waiting_for_input", questions_asked=2).pending_question is None


@pytest.mark.parametrize("orchestration", ["langgraph"])
@pytest.mark.parametrize("case", [STRICT_BUDGET_CASE], ids=["sports-catalog"])
def test_sporting_goods_clarification_preserves_strict_budget(baseline_app):
    app, gateway, fetch_dense, lexical_search = baseline_app
    orchestrator = app.state.orchestrator
    graph = orchestrator._graph
    rerank = Mock(wraps=orchestrator.reranking_service.rerank)
    orchestrator.reranking_service.rerank = rerank
    catalog = {row.product_id: row for row in lexical_search.return_value}
    lexical_search.return_value = [
        catalog[product_id] for product_id in ("sports-equipment", "puma-boundary", "nike-women", "casual-men", "puma-z")
    ]

    base_complete = gateway.complete.side_effect
    extracted_products = {SPORTS_REQUEST: "sporting goods", "giày nam": "giày"}

    async def complete(request):
        response = await base_complete(request)
        if request.task == TaskType.QUERY_UNDERSTANDING:
            response.payload = response.payload.model_copy(update={"product": extracted_products[request.user_prompt]})
            response.raw_text = response.payload.model_dump_json()
        return response

    gateway.complete.side_effect = complete

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            first = await post_shopping_turn(client, SPORTS_REQUEST, "sports-chat")
            assert first.status_code == 200
            assert first.json()["status"] == "CLARIFICATION_REQUIRED"
            assert first.json()["overview"].startswith("Bạn muốn tìm loại đồ thể thao nào")
            assert first.json()["overview"].count("?") == 1
            assert first.json()["products"] == []
            fetch_dense.assert_not_awaited()
            lexical_search.assert_not_called()

            draft = await saved_request(graph, "sports-chat")
            assert draft.lifecycle == "clarifying"
            assert draft.questions_asked == 1
            assert draft.pending_question.field == "product_type"
            assert draft.fields.use_case == "sports"
            assert draft.fields.max_price.model_dump() == {"amount": 2000.0, "currency": "INR", "operator": "<"}
            assert draft.evidence["max_price"].text == SPORTS_REQUEST

            second = await post_shopping_turn(client, "giày nam", "sports-chat")
            assert second.status_code == 200
            assert second.json()["status"] == "SUCCESS", second.json()["overview"]
            assert [product["product_id"] for product in second.json()["products"]] == ["puma-z"]
            product = second.json()["products"][0]
            assert product["category"] == "Footwear" and product["discounted_price"] == 1999

            fetch_dense.assert_awaited_once()
            count_sql, dense_sql, count_params, dense_params = fetch_dense.await_args.args
            for statement, params in ((count_sql, count_params), (dense_sql, dense_params)):
                assert "discounted_price < :max_price" in str(statement)
                assert params["max_price"] == 2000 and params["category"] == "Footwear"
            assert lexical_search.call_args.args[0] == "men's sports shoes"

            candidates = {
                candidate.product_id: candidate.sources
                for candidate in rerank.call_args.kwargs["retrieval_result"].candidates
            }
            assert set(candidates) == {"nike-women", "casual-men", "puma-z"}
            assert set(candidates["puma-z"]) == {"dense", "lexical"}

            ready = await saved_request(graph, "sports-chat")
            assert ready.request_id == draft.request_id
            assert ready.lifecycle == "ready_to_search"
            assert ready.questions_asked == 1 and ready.pending_question is None
            assert ready.fields.category == "Footwear" and ready.fields.audience == "men"
            assert ready.evidence["max_price"] == draft.evidence["max_price"]
            assert ready.evidence["use_case"] == draft.evidence["use_case"]
            assert ready.evidence["product_type"].text == ready.evidence["audience"].text == "giày nam"
            assert ready.evidence["audience"].turn_id != ready.evidence["max_price"].turn_id

            calls = [call.args[0] for call in gateway.complete.await_args_list]
            assert [request.task for request in calls] == [
                TaskType.QUERY_UNDERSTANDING, TaskType.QUERY_UNDERSTANDING, TaskType.RECOMMENDATION_GENERATION,
            ]
            assert [request.user_prompt for request in calls[:2]] == [SPORTS_REQUEST, "giày nam"]

            fresh = await post_shopping_turn(client, "giày nam", "unrelated-chat")
            assert fresh.json()["status"] == "VALIDATION_FAILURE"
            assert ":max_price" not in str(fetch_dense.await_args.args[1])
            unrelated = await graph._session_graph.aget_state({"configurable": {"thread_id": "unrelated-chat"}})
            assert "shopping_request" not in unrelated.values
            assert await saved_request(graph, "sports-chat") == ready

    asyncio.run(run())


@pytest.mark.parametrize("orchestration", ["langgraph"])
@pytest.mark.parametrize("case", [STRICT_BUDGET_CASE], ids=["sports-catalog"])
@pytest.mark.parametrize("empty_catalog", [False, True], ids=["products", "no-results"])
def test_sporting_goods_question_limit_and_late_reply(baseline_app, empty_catalog):
    app, gateway, dense, lexical = baseline_app
    graph = app.state.orchestrator._graph
    if empty_catalog:
        dense.return_value = ([], 0.0, 0.0, 0)
        lexical.return_value = []

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            async def post(text):
                response = await post_shopping_turn(client, text, "sports-chat")
                assert response.status_code == 200, response.json()
                return response.json()

            first = await post(SPORTS_REQUEST)
            first_request = await saved_request(graph, "sports-chat")
            assert first["status"] == "CLARIFICATION_REQUIRED" and first["overview"].count("?") == 1
            assert first["clarification"] == {
                "mode": "ask", "field": "product_type", "question": first["overview"],
                "questions_asked": 1, "questions_this_turn": 1,
            }

            second = await post("đồ để tập")
            assert second["status"] == "CLARIFICATION_REQUIRED" and second["overview"].count("?") == 1
            assert "giày thể thao nam" in second["overview"] and second["overview"] != first["overview"]
            assert second["clarification"] == {
                "mode": "ask", "field": "product_type", "question": second["overview"],
                "questions_asked": 2, "questions_this_turn": 1,
            }
            for text in ("đồ để tập", SPORTS_REQUEST, "not sure"):
                waiting = await post(text)
                assert waiting["status"] == "CLARIFICATION_REQUIRED" and "?" not in waiting["overview"]
                assert waiting["clarification"] == {
                    "mode": "waiting_for_input", "field": "product_type", "question": None,
                    "questions_asked": 2, "questions_this_turn": 0,
                }

            held = await saved_request(graph, "sports-chat")
            assert held.lifecycle == "waiting_for_input" and held.pending_question is None
            assert held.fields == first_request.fields and held.evidence == first_request.evidence
            assert held.request_id == first_request.request_id
            assert gateway.complete.await_count == 1
            dense.assert_not_awaited()
            lexical.assert_not_called()

            if empty_catalog:
                restatement = await post("Tìm đồ thể thao dưới 3.000 INR")
                assert restatement["clarification"] == waiting["clarification"]
                held = await saved_request(graph, "sports-chat")
                assert held.fields.max_price.amount == 3000 and held.request_id == first_request.request_id

            result = await post("giày nam")
            assert result["status"] == ("NO_RESULTS" if empty_catalog else "SUCCESS")
            assert result["clarification"] is None
            dense.assert_awaited_once()
            lexical.assert_called_once()
            assert dense.await_args.args[2]["max_price"] == held.fields.max_price.amount
            assert "discounted_price < :max_price" in str(dense.await_args.args[1])
            ready = await saved_request(graph, "sports-chat")
            assert ready.lifecycle == "ready_to_search" and ready.request_id == held.request_id
            assert ready.pending_question is None and ready.unresolved_field is None and ready.questions_asked == 2
            assert ready.fields.category == "Footwear" and ready.fields.brand is None
            assert ready.evidence["max_price"] == held.evidence["max_price"]

    asyncio.run(run())


@pytest.mark.parametrize("orchestration", ["langgraph"])
@pytest.mark.parametrize("case", [STRICT_BUDGET_CASE], ids=["sports-catalog"])
def test_equipment_reply_changes_category_and_keeps_budget(baseline_app):
    app, _, dense, _ = baseline_app
    graph = app.state.orchestrator._graph
    dense.return_value = ([], 0.0, 0.0, 0)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            first = await post_shopping_turn(client, SPORTS_REQUEST, "equipment")
            assert first.json()["clarification"]["questions_asked"] == 1
            second = await post_shopping_turn(client, "dụng cụ tập", "equipment")
            assert "tạ tay" in second.json()["clarification"]["question"]
            assert second.json()["clarification"]["questions_asked"] == 2
            result = await post_shopping_turn(client, "tạ tay", "equipment")
            assert result.json()["status"] == "SUCCESS", result.json()
            assert [product["product_id"] for product in result.json()["products"]] == ["dumbbell"]
            assert dense.await_args.args[2]["category"] == "Sports & Fitness"
            assert dense.await_args.args[2]["max_price"] == 2000
            assert (await saved_request(graph, "equipment")).questions_asked == 2

    asyncio.run(run())
