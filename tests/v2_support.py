"""Fixtures and shared assertions for the V2 shopping API and bot tests."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest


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


@pytest.fixture
def case():
    return STRICT_BUDGET_CASE


@pytest.fixture
def orchestration():
    return "langgraph"


@pytest.fixture
def catalog():
    from shopassist.retrieval.tfidf import SearchResult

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
    import numpy as np

    from shopassist.api.config import APISettings
    from shopassist.api.dependencies import get_settings
    from shopassist.api.main import create_app
    from shopassist.api.services.orchestrator import RecommendationOrchestrator
    from shopassist.api.session import InMemorySessionStore
    from shopassist.llm.query_understanding import QueryUnderstandingEngine
    from shopassist.llm.transformation import ExtractedShoppingIntent
    from shopassist.llm_gateway.errors import ErrorCategory, GatewayError, ReasonCode
    from shopassist.llm_gateway.schemas import GatewayResponse, GatewayUsage, TaskType
    from shopassist.preferences.service import PreferenceRepresentationService
    from shopassist.recommendation.core import RecommendationService
    from shopassist.recommendation.local import LocalRecommendationGenerator
    from shopassist.reranking import MappingProductTextProvider, RerankingConfig, RerankingMethod, RerankingService
    from shopassist.retrieval.hybrid import HybridRetrievalService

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


@pytest.fixture
def postgres_settings():
    dsn = os.environ.get("SHOPASSIST_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set SHOPASSIST_TEST_POSTGRES_DSN to a dedicated test database")
    from psycopg import sql
    from shopassist.api.config import APISettings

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
    from api_lifespan_support import patch_local_dependencies
    from shopassist.api.dependencies import get_settings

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
    from psycopg import AsyncConnection, sql
    from psycopg.rows import dict_row

    dsn = settings.api_checkpoint_postgres_dsn.get_secret_value()
    async with await AsyncConnection.connect(dsn, autocommit=True, row_factory=dict_row) as connection:
        await connection.execute(
            sql.SQL("SET search_path TO {}").format(sql.Identifier(settings.api_checkpoint_postgres_schema)),
        )
        yield connection


async def post_shopping_turn(client, query, session_id=None):
    payload = {"query": query, "top_k": 2}
    if session_id is not None:
        payload["session_id"] = session_id
    return await client.post("/api/v1/recommend", json=payload)


async def saved_request(graph, session_id):
    from shopassist.api.services.shopping_request import ShoppingRequest

    snapshot = await graph._session_graph.aget_state({"configurable": {"thread_id": session_id}})
    assert set(snapshot.values) == {"shopping_request"}
    return ShoppingRequest.model_validate(snapshot.values["shopping_request"])


def payload(query, turn_id, session_id="chat"):
    return {"query": query, "session_id": session_id, "turn_id": turn_id, "top_k": 2}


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
