"""Compose the shopping, retrieval, ranking, and response stages for both runners."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import TYPE_CHECKING, Any

from shopassist.api.config import APISettings, get_api_settings
from shopassist.api.schemas import (
    ProductClaimItem,
    ProductEvidenceItem,
    ProductResponseItem,
    RecommendationMetadata,
    RecommendationRequest,
    RecommendationResponse,
    RecommendationUsage,
)
from shopassist.api.services.pipeline import PipelineContext, PipelineStage, PipelineState, PipelineStop
from shopassist.api.services.shopping_conversation import ShoppingConversation
from shopassist.api.session import InMemorySessionStore
from shopassist.core.urls import http_url as _sanitize_url
from shopassist.llm.query_understanding import QueryUnderstandingEngine
from shopassist.llm.schemas import TokenUsageMetadata
from shopassist.llm_gateway.gateway import Gateway
from shopassist.preferences.schemas import PreferenceRepresentationResult, RepresentationStatus
from shopassist.preferences.service import PreferenceRepresentationService
from shopassist.recommendation.core import RecommendationService
from shopassist.recommendation.schemas import RecommendationResult, RecommendationStatus
from shopassist.reranking.core import RerankingMethod, RerankingResult, RerankingService, RerankingStatus
from shopassist.retrieval.hybrid import HybridRetrievalResult, HybridRetrievalService, HybridRetrievalStatus

if TYPE_CHECKING:
    from shopassist.api.services.catalog_audience import CatalogAudience
    from shopassist.api.services.postgres_checkpoint import PostgresCheckpointStore

logger = logging.getLogger(__name__)


def _extract_primary_image_url(raw_image: Any) -> str | None:
    """Extract and validate primary image URL from raw string or JSON list."""
    if not raw_image or not isinstance(raw_image, str):
        return None
    cleaned = raw_image.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, list):
                for item in parsed:
                    sanitized = _sanitize_url(item)
                    if sanitized:
                        return sanitized
        except Exception:
            pass
    return _sanitize_url(cleaned)


class RecommendationOrchestrator:
    """Run one recommendation turn directly or through the checkpointed graph."""

    def __init__(
        self,
        query_engine: QueryUnderstandingEngine,
        preference_service: PreferenceRepresentationService,
        hybrid_service: HybridRetrievalService,
        reranking_service: RerankingService,
        recommendation_service: RecommendationService,
        *,
        session_store: InMemorySessionStore | None = None,
        shopping_turn_gateway: Gateway | None = None,
        catalog_audience: CatalogAudience | None = None,
        catalog_fields_gateway: Gateway | None = None,
        catalog_question_gateway: Gateway | None = None,
        settings: APISettings | None = None,
        postgres_checkpoint: PostgresCheckpointStore | None = None,
    ) -> None:
        self.preference_service = preference_service
        self.hybrid_service = hybrid_service
        self.reranking_service = reranking_service
        self.recommendation_service = recommendation_service
        self.session_store = session_store
        self.settings = settings or get_api_settings()
        self._conversation = ShoppingConversation(
            query_engine,
            enabled=self.settings.api_orchestration == "langgraph",
            shopping_turn_gateway=shopping_turn_gateway,
            catalog_audience=catalog_audience,
            catalog_fields_gateway=catalog_fields_gateway,
            catalog_question_gateway=catalog_question_gateway,
        )
        self._stages: dict[str, PipelineStage] = {
            "guard_input": self._conversation.guard_input,
            "understand_query": self._conversation.understand_query,
            "validate_constraints": self._conversation.validate_constraints,
            "clarify_catalog": self._conversation.clarify_catalog,
            "represent_preferences": self._represent_preferences,
            "retrieve_catalog": self._retrieve_catalog,
            "rerank_products": self._rerank_products,
            "generate_recommendations": self._generate_recommendations,
        }
        self._graph = None
        if self.settings.api_orchestration == "langgraph":
            from shopassist.api.services.recommendation_graph import RecommendationGraph

            if self.settings.api_checkpoint_backend == "postgres" and postgres_checkpoint is None:
                raise ValueError("PostgreSQL checkpointing requires a store initialized by the API lifespan.")
            self._graph = RecommendationGraph(
                self._stages, self._build_response, self.settings.api_session_ttl_seconds, self._record_recommendation_turn,
                postgres_checkpoint=postgres_checkpoint,
            )

    # Keep dependency injection compatible with existing orchestrator callers.
    @property
    def query_engine(self) -> QueryUnderstandingEngine:
        return self._conversation.query_engine

    @query_engine.setter
    def query_engine(self, value: QueryUnderstandingEngine) -> None:
        self._conversation.query_engine = value

    @property
    def shopping_turn_gateway(self) -> Gateway | None:
        return self._conversation.shopping_turn_gateway

    @shopping_turn_gateway.setter
    def shopping_turn_gateway(self, value: Gateway | None) -> None:
        self._conversation.shopping_turn_gateway = value

    @property
    def catalog_audience(self) -> CatalogAudience | None:
        return self._conversation.catalog_audience

    @catalog_audience.setter
    def catalog_audience(self, value: CatalogAudience | None) -> None:
        self._conversation.catalog_audience = value

    @property
    def catalog_fields_gateway(self) -> Gateway | None:
        return self._conversation.catalog_fields_gateway

    @catalog_fields_gateway.setter
    def catalog_fields_gateway(self, value: Gateway | None) -> None:
        self._conversation.catalog_fields_gateway = value

    @property
    def catalog_question_gateway(self) -> Gateway | None:
        return self._conversation.catalog_question_gateway

    @catalog_question_gateway.setter
    def catalog_question_gateway(self, value: Gateway | None) -> None:
        self._conversation.catalog_question_gateway = value

    async def orchestrate(
        self,
        request: RecommendationRequest,
        request_id: str,
        parent_deadline_mono: float | None = None,
    ) -> RecommendationResponse:
        """Execute a single turn with the configured runner."""
        context = PipelineContext(
            request=request,
            request_id=request_id,
            parent_deadline_mono=parent_deadline_mono,
            top_k=min(request.top_k, self.settings.api_max_top_k),
        )
        state = context.turn_state
        state["query_text"] = request.query.strip()
        if self._graph is not None:
            await self._graph.run(context)
        else:
            for stage in self._stages.values():
                state.update(await stage(state, context))
                if "stop" in state:
                    break
            state.update(await self._build_response(state, context))
            await self._record_recommendation_turn(context)
        return state["response"]

    async def _represent_preferences(self, state: PipelineState, context: PipelineContext) -> PipelineState:
        started_at = time.perf_counter()
        result = await asyncio.to_thread(self.preference_service.represent, state["query_result"])
        context.stage_latencies["phase9_preferences"] = (time.perf_counter() - started_at) * 1000.0

        if result.status == RepresentationStatus.CLARIFICATION_REQUIRED:
            return {"stop": PipelineStop(
                "CLARIFICATION_REQUIRED", result.diagnostic_reason or "Your preferences require clarification.",
            )}
        if result.status == RepresentationStatus.UNSUPPORTED_INTENT:
            return {"stop": PipelineStop(
                "UNSUPPORTED_INTENT", result.diagnostic_reason or "Requested shopping intent is not supported.",
            )}
        if result.status == RepresentationStatus.EMBEDDING_FAILURE:
            return {"stop": PipelineStop("EMBEDDING_FAILURE", "Failed to encode preference embedding vector.")}
        if result.status == RepresentationStatus.INVALID_INPUT:
            return {"stop": PipelineStop("INVALID_INPUT", result.diagnostic_reason or "Invalid preference representation.")}
        return {"preference_result": result}

    async def _retrieve_catalog(self, state: PipelineState, context: PipelineContext) -> PipelineState:
        started_at = time.perf_counter()
        saved = state.get("shopping_request_update")
        audience_filters = {}
        if saved and saved.fields.audience and self.catalog_audience and self.catalog_audience.supported(saved.fields.category):
            audience_filters = {
                "audience": saved.fields.audience,
                "audience_product_ids": self.catalog_audience.product_ids(saved.fields.category, saved.fields.audience),
            }
        result = await self.hybrid_service.retrieve(
            query_result=state["query_result"],
            preference_result=state["preference_result"],
            top_n=self.settings.api_retrieval_top_n,
            price_boundary_semantics=state.get("price_boundary_semantics"),
            **audience_filters,
        )
        context.stage_latencies["phase10_hybrid_retrieval"] = (time.perf_counter() - started_at) * 1000.0

        if result.status == HybridRetrievalStatus.NO_RESULTS or (
            result.status == HybridRetrievalStatus.SUCCESS and not result.candidates
        ):
            return {"stop": PipelineStop(
                "NO_RESULTS", "No products in our catalog match your specified criteria.", result.applied_constraints,
            )}
        if result.status == HybridRetrievalStatus.CLARIFICATION_REQUIRED:
            return {"stop": PipelineStop(
                "CLARIFICATION_REQUIRED", result.diagnostic_reason or "Query requires clarification.",
            )}
        if result.status == HybridRetrievalStatus.UNSUPPORTED_INTENT:
            return {"stop": PipelineStop(
                "UNSUPPORTED_INTENT", result.diagnostic_reason or "Intent unsupported by retrieval.",
            )}
        if result.status != HybridRetrievalStatus.SUCCESS:
            return {"stop": PipelineStop(
                "RETRIEVAL_FAILURE", f"Catalog retrieval encountered an issue ({result.status.value}).",
            )}
        return {"retrieval_result": result}

    async def _rerank_products(self, state: PipelineState, context: PipelineContext) -> PipelineState:
        method = RerankingMethod(self.settings.api_reranking_method)
        started_at = time.perf_counter()
        result = await asyncio.to_thread(
            self.reranking_service.rerank,
            query_result=state["query_result"],
            preference_result=state["preference_result"],
            retrieval_result=state["retrieval_result"],
            top_k=context.top_k,
            method=method,
        )
        context.stage_latencies["phase11_reranking"] = (time.perf_counter() - started_at) * 1000.0

        if result.status == RerankingStatus.NO_RESULTS or (
            result.status == RerankingStatus.SUCCESS and not result.products
        ):
            return {"stop": PipelineStop(
                "NO_RESULTS", "No candidate products remained after constraint validation.", result.applied_constraints,
            )}
        if result.status != RerankingStatus.SUCCESS:
            return {"stop": PipelineStop(
                result.status.value, f"Reranking encountered an issue ({result.status.value}).",
            )}
        return {"reranking_result": result}

    async def _generate_recommendations(self, state: PipelineState, context: PipelineContext) -> PipelineState:
        started_at = time.perf_counter()
        result = await self.recommendation_service.generate(
            query_result=state["query_result"],
            preference_result=state["preference_result"],
            reranking_result=state["reranking_result"],
            top_k=context.top_k,
            language=context.request.language,
            request_id=context.gateway_request_id,
            task_id=context.recommendation_task_id,
            parent_deadline_mono=context.parent_deadline_mono,
        )
        context.stage_latencies["phase12_recommendation"] = (time.perf_counter() - started_at) * 1000.0
        return {"recommendation_result": result}

    async def _build_response(self, state: PipelineState, context: PipelineContext) -> PipelineState:
        query_result = state.get("query_result")
        query_usage = query_result.token_usage if query_result is not None else None
        if stop := state.get("stop"):
            return {"response": self._build_terminal_response(stop, context, query_usage)}

        rec_result = state["recommendation_result"]
        fallback_used = rec_result.status == RecommendationStatus.DETERMINISTIC_FALLBACK
        public_status = rec_result.status.value
        product_ids = [prod.product_id for prod in rec_result.products]
        enrichment = await self._enrich_product_presentation(product_ids)

        product_items: list[ProductResponseItem] = []
        for prod in rec_result.products:
            meta = enrichment.get(prod.product_id, {})
            strengths_list = [
                ProductClaimItem(claim=c.claim, evidence_ids=list(c.evidence_ids))
                for c in prod.strengths
            ]
            limitations_list = [
                ProductClaimItem(claim=c.claim, evidence_ids=list(c.evidence_ids))
                for c in prod.limitations
            ]
            evidence_items = [
                ProductEvidenceItem(
                    evidence_id=e.evidence_id,
                    source_field=e.source_field,
                    text=e.text,
                )
                for e in prod.available_evidence
            ]
            product_items.append(
                ProductResponseItem(
                    product_id=prod.product_id,
                    product_name=prod.product_name,
                    brand=prod.brand,
                    category=prod.category,
                    discounted_price=prod.discounted_price,
                    currency=prod.currency,
                    rating=prod.rating,
                    summary_reason=prod.summary_reason,
                    strengths=strengths_list,
                    limitations=limitations_list,
                    comparison_note=prod.comparison_note,
                    available_evidence=evidence_items,
                    product_url=meta.get("product_url"),
                    image=meta.get("image"),
                )
            )

        total_latency_ms = (time.perf_counter() - context.started_at) * 1000.0

        # Token aggregation: Phase 8 + Phase 12
        p8_prompt_tokens = query_usage.prompt_tokens if query_usage else 0
        p8_candidate_tokens = query_usage.candidates_tokens if query_usage else 0
        p8_total_tokens = query_usage.total_tokens if query_usage else 0

        total_prompt_tokens = p8_prompt_tokens + rec_result.usage.prompt_tokens
        total_completion_tokens = p8_candidate_tokens + rec_result.usage.completion_tokens
        grand_total_tokens = p8_total_tokens + rec_result.usage.total_tokens

        usage = RecommendationUsage(
            total_tokens=grand_total_tokens,
            prompt_tokens=total_prompt_tokens,
            completion_tokens=total_completion_tokens,
            estimated_cost_usd=rec_result.usage.estimated_cost_usd,
            total_latency_ms=round(total_latency_ms, 2),
            stage_latencies_ms={k: round(v, 2) for k, v in context.stage_latencies.items()},
        )

        metadata = RecommendationMetadata(
            recommended_count=len(product_items),
            retrieval_method="HYBRID_RRF",
            reranking_method=state["reranking_result"].method,
            fallback_used=fallback_used,
            session_id=context.request.session_id,
            applied_constraints=state["retrieval_result"].applied_constraints,
        )

        response = RecommendationResponse(
            request_id=context.request_id,
            status=public_status,
            overview=rec_result.overview,
            products=product_items,
            metadata=metadata,
            usage=usage,
        )

        return {"response": response}

    async def _record_recommendation_turn(self, context: PipelineContext) -> None:
        if self.session_store and context.request.session_id and "recommendation_result" in context.turn_state:
            response = context.turn_state["response"]
            await self.session_store.add_turn(
                session_id=context.request.session_id,
                user_query=context.turn_state["query_text"],
                assistant_overview=response.overview,
                status=response.status,
            )

    def _build_terminal_response(
        self,
        stop: PipelineStop,
        context: PipelineContext,
        query_usage: TokenUsageMetadata | None,
    ) -> RecommendationResponse:
        total_latency_ms = (time.perf_counter() - context.started_at) * 1000.0
        return RecommendationResponse(
            request_id=context.request_id,
            status=stop.status,
            overview=stop.overview,
            clarification=stop.clarification,
            products=[],
            metadata=RecommendationMetadata(
                recommended_count=0,
                retrieval_method="HYBRID_RRF",
                reranking_method=self.settings.api_reranking_method,
                fallback_used=False,
                session_id=context.request.session_id,
                applied_constraints=stop.applied_constraints or {},
            ),
            usage=RecommendationUsage(
                total_tokens=query_usage.total_tokens if query_usage else 0,
                prompt_tokens=query_usage.prompt_tokens if query_usage else 0,
                completion_tokens=query_usage.candidates_tokens if query_usage else 0,
                estimated_cost_usd=0.0,
                total_latency_ms=round(total_latency_ms, 2),
                stage_latencies_ms={k: round(v, 2) for k, v in context.stage_latencies.items()},
            ),
        )

    async def _enrich_product_presentation(
        self, product_ids: list[str]
    ) -> dict[str, dict[str, str | None]]:
        """Fetch verified product_url and image from catalog database.

        Preserves ordering, uses a single batch read-only query, sanitizes URLs,
        and fails open returning empty dict on any database/network issue.
        """
        if not product_ids:
            return {}
        engine = getattr(self.hybrid_service, "engine", None)
        if not engine:
            return {}
        try:
            from sqlalchemy import text

            sql = text(
                "SELECT product_id, product_url, image "
                "FROM public.products "
                "WHERE product_id = ANY(:pids)"
            )
            async with engine.connect() as conn:
                result = await conn.execute(sql, {"pids": list(product_ids)})
                rows = result.fetchall()

            enrichment: dict[str, dict[str, str | None]] = {}
            for row in rows:
                pid = str(row[0])
                raw_url = row[1]
                raw_img = row[2]
                enrichment[pid] = {
                    "product_url": _sanitize_url(raw_url),
                    "image": _extract_primary_image_url(raw_img),
                }
            return enrichment
        except Exception as exc:
            logger.warning("Product presentation enrichment failed: %s", exc)
            return {}
