"""Exercise the existing FastAPI and LangGraph paths with synthetic messages.

Run from the repository root. Only live, loopback Ollama may receive network I/O.
Dense SQL and product enrichment are replaced by local catalog access.
"""

from __future__ import annotations

import argparse
import asyncio
from contextvars import ContextVar
from dataclasses import asdict, is_dataclass
from functools import wraps
import json
import logging
import os
from pathlib import Path
import sys
from time import perf_counter
from urllib.parse import urlsplit
from unittest.mock import patch

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ.setdefault("OMP_NUM_THREADS", "2")

import httpx
import numpy as np
import pyarrow.parquet as pq
from pydantic import BaseModel

from cases import CASES, LIVE
from shopassist.api.config import APISettings
from shopassist.api.dependencies import get_settings
from shopassist.api.main import create_app
from shopassist.api.services import orchestrator as orchestration
from shopassist.api.services import recommendation_graph as graph_module
from shopassist.api.services.catalog_audience import CatalogAudience
from shopassist.api.services.shopping_request import ShoppingRequest
from shopassist.api.session import InMemorySessionStore
from shopassist.llm.query_understanding import QueryUnderstandingEngine
from shopassist.llm_gateway.config import GatewaySettings, load_gateway_config
from shopassist.llm_gateway.health import ProviderHealthManager
from shopassist.llm_gateway.native_runtime import build_native_gateway, verify_native_gateway
from shopassist.preferences.embedding import PreferenceQueryEncoder
from shopassist.preferences.schemas import PreferenceRepresentationResult, RepresentationStatus
from shopassist.preferences.service import PreferenceRepresentationService
from shopassist.recommendation.core import RecommendationService
from shopassist.recommendation.local import LocalRecommendationGenerator
from shopassist.reranking import RerankingService, load_canonical_product_texts
from shopassist.retrieval.hybrid import (
    HardConstraintFilters, HybridRetrievalResult, HybridRetrievalService,
    HybridRetrievalStatus, product_matches_filters,
)
from shopassist.retrieval.semantic import DenseQueryEncoder
from shopassist.retrieval.tfidf import TFIDFIndex

CATALOG = Path("data/processed/products.parquet")
AUDIENCE = Path("config/catalog_audience.yaml")
ACTIVE = ContextVar("audit_trace")
STEP = ContextVar("audit_fixture")


def dump(value):
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if is_dataclass(value):
        return dump(asdict(value))
    if isinstance(value, dict):
        return {key: dump(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [dump(item) for item in value]
    return value


def ms(started):
    return round((perf_counter() - started) * 1000, 2)


def timed_node(name, stage, *, checkpoint=False):
    @wraps(stage)
    async def wrapped(*args, **kwargs):
        record = {"node": name}
        ACTIVE.get()["nodes"].append(record)
        started = perf_counter()
        try:
            data = await stage(*args, **kwargs)
            if checkpoint:
                if name == "load_request":
                    record["loaded_shopping_request"] = dump(kwargs["runtime"].context.shopping_request)
                else:
                    record["writes"] = list(data)
            else:
                for key in ("query_result", "constraints_validated", "price_boundary_semantics", "shopping_request_update", "stop"):
                    if key in data:
                        record[key] = dump(data[key])
                for key in ("preference_result", "retrieval_result", "reranking_result", "recommendation_result"):
                    result = data.get(key)
                    if result is not None:
                        record[key] = {
                            field: getattr(result, field)
                            for field in ("status", "diagnostic_reason", "applied_constraints", "filtered_catalog_size", "stage_latency_ms")
                            if hasattr(result, field)
                        }
            return data
        except Exception as error:
            record["exception"] = type(error).__name__
            raise
        finally:
            record["latency_ms"] = ms(started)
    return wrapped


def decision_probe(name, func):
    @wraps(func)
    def wrapped(*args, **kwargs):
        outcome = func(*args, **kwargs)
        ACTIVE.get()["decisions"].append({"function": name, "result": dump(outcome)})
        return outcome
    return wrapped


def instrument_gateway(gateway):
    complete = gateway.complete
    adapter = next(iter(gateway.adapters.values()))
    read = adapter._read

    async def observe_read(method, path, **kwargs):
        if path != "/api/chat":
            return await read(method, path, **kwargs)
        record = ACTIVE.get()["llm"][-1]
        record["dispatched"] = True
        outcome = await read(method, path, **kwargs)
        content = outcome.get("message", {}).get("content") if isinstance(outcome, dict) else None
        if isinstance(content, str):
            record["provider_content"] = content
        if isinstance(outcome, dict):
            record["finish_reason"] = outcome.get("done_reason")
        return outcome

    async def observe_complete(request):
        record = {
            "profile": request.profile, "schema": request.schema_id,
            "task_id": request.task_id, "system_prompt": request.system_prompt,
            "user_prompt": request.user_prompt, "dispatched": False,
        }
        ACTIVE.get()["llm"].append(record)
        started = perf_counter()
        try:
            outcome = await complete(request)
            record.update(payload=dump(outcome.payload), usage=dump(outcome.usage))
            return outcome
        except Exception as error:
            record["error"] = {
                "type": type(error).__name__,
                "category": getattr(error, "category", None),
                "reason_code": getattr(error, "reason_code", None),
                "deadline_scope": getattr(error, "deadline_scope", None),
                "source": getattr(error, "source", None),
            }
            raise
        finally:
            record["latency_ms"] = ms(started)

    adapter._read = observe_read
    gateway.complete = observe_complete


def controlled_transport(config):
    provider = next(iter(config.providers.values()))
    model = config.routes["native_query"].model

    def reply(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": model, "digest": provider.model_digest}]})
        assert request.url.path == "/api/chat"
        step = STEP.get()
        call = ACTIVE.get()["llm"][-1]
        profile = call["profile"]
        if call["schema"] == "phase12.catalog-selection.v2":
            payload = {key: [1] for key in json.loads(call["user_prompt"])["products"]}
        elif profile == "shopping_turn":
            if step.get("fault") == "unavailable":
                return httpx.Response(503)
            payload = step.get("shopping", {"action": "new_request", "updates": [
                {"field": "product_type", "value": step["product"], "evidence": step["product"]},
            ] if step.get("product") else []})
        elif profile == "catalog_fields":
            if step.get("fault") == "fields_timeout":
                raise httpx.ReadTimeout("fixture timeout", request=request)
            payload = step.get("catalog", {"product": step["product"], "audience": None, "budget": None})
        elif profile == "catalog_question":
            language = json.loads(call["user_prompt"])["language"]
            payload = {"question": "Bạn mua cho ai?" if language == "Vietnamese" else "Who are you buying for?"}
        else:
            fault = step.get("fault")
            if fault in {"timeout", "parent"}:
                if fault == "timeout":
                    raise httpx.ReadTimeout("fixture timeout", request=request)
                raise AssertionError("parent timeout uses a delayed transport")
            if fault == "unavailable":
                return httpx.Response(503)
            payload = ({"product": 25} if fault == "malformed" else {
                "product": step["product"], "brand": step.get("brand"), "budget": None,
                "rating": None, "preferences": step.get("preferences", []),
            })
        return httpx.Response(200, json={
            "model": model, "done": True, "done_reason": "stop",
            "message": {"content": json.dumps(payload, ensure_ascii=False)},
            "prompt_eval_count": 5, "eval_count": 3,
        })

    async def send(request):
        if request.url.path == "/api/chat" and STEP.get().get("fault") == "parent":
            await asyncio.sleep(2)
        return reply(request)

    return httpx.AsyncClient(transport=httpx.MockTransport(send), trust_env=False)


class LocalDense:
    """Implement the audit's two SELECTs with the saved catalog vectors."""

    def __init__(self):
        columns = [
            "product_id", "product_name", "category", "brand", "discounted_price", "rating",
            "retail_price", "product_specifications", "description", "embedding", "embedding_model",
        ]
        rows = pq.read_table(CATALOG, columns=columns).to_pylist()
        self.vectors = np.asarray([row.pop("embedding") for row in rows], dtype=np.float32)
        self.norms = np.linalg.norm(self.vectors, axis=1)
        self.rows = rows

    async def fetch(self, count_sql, sql, params, dense_params):
        started = perf_counter()
        clause = str(count_sql)
        audience_ids = params.get("audience_product_ids")
        filters = HardConstraintFilters(
            **{key: params.get(key) for key in ("category", "brand", "min_rating", "min_price", "max_price")},
            min_price_inclusive=">= :min_price" in clause if "min_price" in params else None,
            max_price_inclusive="<= :max_price" in clause if "max_price" in params else None,
            audience_product_ids=frozenset(audience_ids) if audience_ids is not None else None,
        )
        ids = [
            i for i, row in enumerate(self.rows)
            if row["embedding_model"] == params["embedding_model"] and product_matches_filters(row, filters)
        ]
        filter_ms = ms(started)
        started = perf_counter()
        query_vector = np.asarray(json.loads(dense_params["query_vector"]), dtype=np.float32)
        distances = 1 - (self.vectors[ids] @ query_vector) / (self.norms[ids] * np.linalg.norm(query_vector))
        ranked = sorted(zip(distances.tolist(), ids), key=lambda item: (item[0], self.rows[item[1]]["product_id"]))
        dense = [
            (*[self.rows[i][key] for key in ("product_id", "product_name", "category", "brand", "discounted_price", "rating")],
             distance, *[self.rows[i][key] for key in ("retail_price", "product_specifications", "description")])
            for distance, i in ranked[:dense_params["fetch_limit"]]
        ]
        dense_ms = ms(started)
        ACTIVE.get()["dense"].append({
            "price_semantics": [filters.min_price_inclusive, filters.max_price_inclusive],
            "params": {key: value for key, value in params.items() if key != "audience_product_ids"},
            "audience_product_count": len(audience_ids) if audience_ids is not None else None,
            "filtered_catalog_size": len(ids), "rows_returned": len(dense), "filter_ms": filter_ms, "dense_ms": dense_ms,
        })
        return dense, filter_ms, dense_ms, len(ids)


class AuditOrchestrator(orchestration.RecommendationOrchestrator):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cls = graph_module.RecommendationGraph
        stages = {name: timed_node(name, node) for name, node in self._stages.items()}
        self._graph = cls(stages, timed_node("build_response", self._build_response),
                          self.settings.api_session_ttl_seconds, self._record_recommendation_turn)

    async def _parse_query(self, *args, **kwargs):
        result = await super()._parse_query(*args, **kwargs)
        injection = STEP.get().get("injected")
        if injection == "adapter":
            result.output.hard_constraints.max_price = 2000
            result.output.needs_clarification = False
            result.output.clarification_reason = None
        elif injection == "flag":
            result.output.needs_clarification = True
            result.output.clarification_reason = "Controlled positive flag on a complete request"
        return result


async def checkpoint(graph, session):
    if not session:
        return None
    state = await graph._session_graph.aget_state({"configurable": {"thread_id": session}})
    return state.values or None


class AuditTransport(httpx.ASGITransport):
    def __init__(self, app, output, mode):
        super().__init__(app=app)
        self.output = output
        self.mode = mode
        self.step = None
        self.case = None
        self.number = None

    async def handle_async_request(self, request):
        payload = json.loads(request.content)
        trace = {
            "mode": self.mode, "case": self.case, "step": self.number,
            "payload": payload, "previous_shopping_request": None,
            "nodes": [], "decisions": [], "llm": [], "embedding": [], "dense": [],
            "injected": self.step.get("injected"), "fixture_fault": self.step.get("fault"),
        }
        trace_token = ACTIVE.set(trace)
        step_token = STEP.set(self.step)
        started = perf_counter()
        try:
            graph = self.app.state.orchestrator._graph
            session = payload.get("session_id")
            before = await checkpoint(graph, session)
            trace["previous_shopping_request"] = (before or {}).get("shopping_request")
            response = await super().handle_async_request(request)
            await response.aread()
            trace["http_status"] = response.status_code
            trace["api_response"] = response.json()
            trace["checkpoint_after"] = await checkpoint(graph, session)
            trace["gateway_calls"] = len(trace["llm"])
            trace["model_dispatches"] = sum(call["dispatched"] for call in trace["llm"])
            trace["total_latency_ms"] = ms(started)
            self.output.write(json.dumps(trace, ensure_ascii=False) + "\n")
            self.output.flush()
            print(f"{self.mode} {self.case}/{self.number} HTTP {response.status_code} "
                  f"{trace['api_response'].get('status')} [{trace['model_dispatches']}]", flush=True)
            return response
        finally:
            ACTIVE.reset(trace_token)
            STEP.reset(step_token)


async def telegram(app, transport, steps, output):
    # Reuse the repository's local Telegram Bot API fixture, with a synthetic token.
    sys.path.insert(0, str(Path("tests").resolve()))
    import pytest
    from test_v2_telegram import bot_settings, enqueue, running_bot, telegram_api
    from shopassist.bot.clients.recommendation import FastAPIRecommendationClient

    with pytest.MonkeyPatch.context() as monkeypatch:
        messages = telegram_api.__wrapped__(monkeypatch)
        async with httpx.AsyncClient(transport=transport) as client:
            api = FastAPIRecommendationClient(base_url="http://audit.invalid", client=client)
            async with running_bot(api, bot_settings()) as bot:
                deliveries = [*steps, steps[0]] if transport.mode == "controlled" else steps
                for i, step in enumerate(deliveries, 1):
                    transport.case, transport.number, transport.step = "C23", i, step
                    start = len(messages)
                    await enqueue(bot, 4000 + i, 3450, step["text"], message_id=4001 if i == 3 else 4000 + i)
                    await asyncio.wait_for(bot.update_queue.join(), timeout=100)
                    output.write(json.dumps({
                        "mode": transport.mode, "case": "C23", "step": i,
                        "telegram_replies": [message for _, message in messages[start:]],
                    }, ensure_ascii=False) + "\n")
                    output.flush()


async def run(mode, output, selected):
    settings = GatewaySettings(telemetry_enabled=False)
    assert not settings.auto_failover and not settings.allow_paid_models
    config = load_gateway_config(settings)
    provider = next(iter(config.providers.values()))
    assert provider.kind == "ollama" and not provider.credential_env
    assert urlsplit(provider.endpoint).hostname in {"127.0.0.1", "localhost", "::1"}
    controlled = controlled_transport(config) if mode == "controlled" else None
    gateway = build_native_gateway(settings, client=controlled)
    try:
        verified = await verify_native_gateway(gateway)
        if not verified:
            raise RuntimeError("Configured loopback Ollama failed identity verification")
        instrument_gateway(gateway)
        api_settings = APISettings()
        assert api_settings.api_orchestration == "langgraph" and api_settings.api_checkpoint_backend == "memory"
        encoder = DenseQueryEncoder()
        encode = encoder.encode_query

        def record_embedding(query, *args, **kwargs):
            record = {"query": query}
            ACTIVE.get()["embedding"].append(record)
            started = perf_counter()
            try:
                return encode(query, *args, **kwargs)
            finally:
                record["latency_ms"] = ms(started)

        encoder.encode_query = record_embedding
        preferences = PreferenceRepresentationService(PreferenceQueryEncoder(encoder))
        hybrid = HybridRetrievalService(engine=None, tfidf_index=TFIDFIndex.load(), query_encoder=encoder)
        hybrid._fetch_dense_rows = LocalDense().fetch
        real_represent = preferences.represent
        real_retrieve = hybrid.retrieve

        def represent(result):
            if STEP.get().get("injected") == "preferences":
                return PreferenceRepresentationResult(
                    semantic_query=result.output.semantic_query, has_preferences=False,
                    status=RepresentationStatus.CLARIFICATION_REQUIRED, diagnostic_reason="Injected Phase 9 clarification status",
                )
            return real_represent(result)

        async def retrieve(**kwargs):
            if STEP.get().get("injected") == "retrieval":
                return HybridRetrievalResult(
                    status=HybridRetrievalStatus.CLARIFICATION_REQUIRED, diagnostic_reason="Injected Phase 10 clarification status",
                )
            return await real_retrieve(**kwargs)

        preferences.represent = represent
        hybrid.retrieve = retrieve
        catalog = CatalogAudience.load(CATALOG, AUDIENCE)
        with (
            patch.object(graph_module, "_load_request", timed_node("load_request", graph_module._load_request, checkpoint=True)),
            patch.object(graph_module, "_save_request", timed_node("save_request", graph_module._save_request, checkpoint=True)),
            patch.multiple(orchestration, **{
                name: decision_probe(name, getattr(orchestration, name))
                for name in ("start_catalog_clarification", "resolve_catalog_clarification", "merge_catalog_draft",
                             "start_sporting_goods_request", "resolve_sporting_goods_reply", "validate_shopping_proposal",
                             "merge_numeric_filters")
            }),
        ):
            app = create_app(settings=api_settings)
            app.dependency_overrides[get_settings] = lambda: (
                api_settings.model_copy(update={"api_request_timeout_seconds": 0.3})
                if STEP.get().get("fault") == "parent" else api_settings
            )
            app.state.orchestrator = AuditOrchestrator(
                query_engine=QueryUnderstandingEngine(gateway=gateway, gateway_native=True),
                preference_service=preferences, hybrid_service=hybrid,
                reranking_service=RerankingService(load_canonical_product_texts(str(CATALOG)), require_catalog_type=True),
                recommendation_service=RecommendationService(gateway=gateway, local_generator=LocalRecommendationGenerator(gateway=gateway)),
                session_store=InMemorySessionStore(), settings=api_settings,
                shopping_turn_gateway=gateway, catalog_audience=catalog,
                catalog_fields_gateway=gateway, catalog_question_gateway=gateway,
            )
            transport = AuditTransport(app, output, mode)
            async with httpx.AsyncClient(transport=transport, base_url="http://audit.invalid") as client:
                for case, steps in CASES.items():
                    if case not in selected:
                        continue
                    if controlled is not None:
                        gateway.health = ProviderHealthManager(default_cooldown_s=settings.default_cooldown_seconds)
                    if case == "C23":
                        await telegram(app, transport, steps, output)
                        continue
                    session = f"audit-{mode}-{case}"
                    for i, step in enumerate(steps, 1):
                        if controlled is not None and step.get("reset_health"):
                            gateway.health = ProviderHealthManager(default_cooldown_s=settings.default_cooldown_seconds)
                        if step.get("base_session"):
                            session = f"audit-{mode}-{case}"
                        elif step.get("isolated"):
                            session = f"audit-{mode}-{case}-{i}"
                        transport.case, transport.number, transport.step = case, i, step
                        payload = {"query": step["text"], "language": step["language"], "top_k": 2}
                        if not step.get("stateless"):
                            payload.update(session_id=session, turn_id=step.get("key", str(i)))
                        await client.post("/api/v1/recommend", json=payload)
    finally:
        await gateway.aclose()
        if controlled is not None:
            await controlled.aclose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("controlled", "live"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cases", nargs="+", choices=CASES)
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR, format="%(levelname)s %(name)s %(message)s")
    selected = set(args.cases) if args.cases else (LIVE if args.mode == "live" else set(CASES))
    with args.out.open("w", encoding="utf-8", newline="\n") as output:
        asyncio.run(run(args.mode, output, selected))


if __name__ == "__main__":
    main()
