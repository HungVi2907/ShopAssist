"""Recommendation Orchestrator coordinating Phases 8–12 (Phase 15).

Implements the central execution pipeline:
Input -> P8 (Query Understanding) -> Price Adapter -> P9 (Soft Preferences) ->
P10 (Hybrid Retrieval) -> P11 (Reranking) -> P12 (Grounded Generation) -> Public Response.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import json
import logging
import time
import uuid
from typing import TYPE_CHECKING, Any, TypedDict
from unicodedata import normalize
from urllib.parse import urlparse

from shopassist.api.config import APISettings, get_api_settings
from shopassist.api.price_adapter import PriceBoundaryAdapter
from shopassist.api.schemas import (
    ClarificationDetails,
    ProductClaimItem,
    ProductEvidenceItem,
    ProductResponseItem,
    RecommendationMetadata,
    RecommendationRequest,
    RecommendationResponse,
    RecommendationUsage,
)
from shopassist.api.services.catalog_clarification import (
    is_unsupported_clothing_inquiry, merge_catalog_draft, resolve_catalog_clarification, start_catalog_clarification,
)
from shopassist.api.services.clarification import clarify_request, greeting_overview, is_vague_reply, question_language
from shopassist.api.services.shopping_followup import (
    can_parse_independent_query, merge_sporting_restatement, resolve_sporting_goods_reply, start_sporting_goods_request,
    unresolved_sporting_reply, validate_shopping_proposal,
)
from shopassist.api.services.shopping_request import (
    MAX_CLARIFICATION_QUESTIONS, FieldEvidence, ShoppingRequest, confirmed_request, merge_numeric_filters,
)
from shopassist.api.session import InMemorySessionStore
from shopassist.llm.constraints import parse_constraints
from shopassist.llm.schemas import HardConstraints, QueryUnderstandingOutput, QueryUnderstandingResult, TokenUsageMetadata
from shopassist.llm.shopping_turn import (
    CATALOG_QUESTION_PROMPTS, SHOPPING_TURN_PROMPT, CatalogFields, CatalogQuestion,
    ShoppingTurnProposal, catalog_fields_prompt, catalog_question_input, shopping_turn_input,
)
from shopassist.llm.transformation import grounded_phrase, normalized_phrase, resolve_category
from shopassist.llm_gateway.errors import GatewayError
from shopassist.llm_gateway.gateway import Gateway
from shopassist.llm_gateway.schema_ids import (
    CATALOG_FIELDS_PROFILE, CATALOG_FIELDS_SCHEMA_ID,
    CATALOG_QUESTION_PROFILE, CATALOG_QUESTION_SCHEMA_ID, SHOPPING_TURN_PROFILE, SHOPPING_TURN_SCHEMA_ID,
)
from shopassist.llm_gateway.schemas import GatewayRequest, TaskType
from shopassist.llm.query_understanding import QueryUnderstandingEngine
from shopassist.preferences.safety import find_unsafe_query_exclusions
from shopassist.preferences.schemas import PreferenceRepresentationResult, RepresentationStatus
from shopassist.preferences.service import PreferenceRepresentationService
from shopassist.recommendation.core import RecommendationService
from shopassist.recommendation.schemas import RecommendationResult, RecommendationStatus
from shopassist.reranking.core import RerankingMethod, RerankingResult, RerankingService, RerankingStatus
from shopassist.retrieval.hybrid import HybridRetrievalResult, HybridRetrievalService, HybridRetrievalStatus

if TYPE_CHECKING:
    from shopassist.api.services.catalog_audience import CatalogAudience, Language
    from shopassist.api.services.postgres_checkpoint import PostgresCheckpointStore

logger = logging.getLogger(__name__)


@dataclass
class PipelineContext:
    request: RecommendationRequest
    request_id: str
    parent_deadline_mono: float | None
    top_k: int
    started_at: float = field(default_factory=time.perf_counter)
    stage_latencies: dict[str, float] = field(default_factory=dict)
    # Use server-generated correlation IDs for all Gateway calls in the turn.
    gateway_request_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    query_task_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    recommendation_task_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    turn_state: PipelineState = field(default_factory=dict)
    shopping_request: ShoppingRequest | None = None
    turn_fingerprint: str | None = None


@dataclass(frozen=True)
class PipelineStop:
    status: str
    overview: str
    applied_constraints: dict[str, Any] | None = None
    clarification: ClarificationDetails | None = None


class PipelineState(TypedDict, total=False):
    query_text: str
    query_result: QueryUnderstandingResult
    constraints_validated: bool
    shopping_request_update: ShoppingRequest
    sporting_goods_draft: ShoppingRequest
    price_boundary_semantics: dict[str, bool]
    preference_result: PreferenceRepresentationResult
    retrieval_result: HybridRetrievalResult
    reranking_result: RerankingResult
    recommendation_result: RecommendationResult
    stop: PipelineStop
    response: RecommendationResponse


PipelineStage = Callable[[PipelineState, PipelineContext], Awaitable[PipelineState]]


def _sanitize_url(url: Any) -> str | None:
    """Validate that a URL string has http or https scheme and a valid host."""
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    try:
        parsed = urlparse(cleaned)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            return cleaned
    except Exception:
        return None
    return None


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
    """Coordinates Phase 8 through Phase 12 into a cohesive, grounded recommendation flow."""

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
        self.query_engine = query_engine
        self.preference_service = preference_service
        self.hybrid_service = hybrid_service
        self.reranking_service = reranking_service
        self.recommendation_service = recommendation_service
        self.session_store = session_store
        self.shopping_turn_gateway = shopping_turn_gateway
        self.catalog_audience = catalog_audience
        self.catalog_fields_gateway = catalog_fields_gateway
        self.catalog_question_gateway = catalog_question_gateway
        self.settings = settings or get_api_settings()
        self._stages: dict[str, PipelineStage] = {
            "guard_input": self._guard_input,
            "understand_query": self._understand_query,
            "validate_constraints": self._validate_constraints,
            "clarify_catalog": self._clarify_catalog,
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

    async def _guard_input(self, state: PipelineState, context: PipelineContext) -> PipelineState:
        active = context.shopping_request
        text = state["query_text"]
        if self._graph is not None:
            if overview := greeting_overview(text, context.request.language):
                return {"stop": PipelineStop("GREETING", overview)}
            if is_unsupported_clothing_inquiry(text):
                overview = (
                    "Clothing is outside the current catalog."
                    if context.request.language == "en"
                    else "Danh mục hiện tại của ShopAssist chưa hỗ trợ quần áo."
                )
                return {"stop": PipelineStop("UNSUPPORTED_INTENT", overview)}
        if unresolved_sporting_reply(active, text) or (
            active and active.clarification_source and is_vague_reply(text)
        ):
            return {}
        unsafe_exclusions = find_unsafe_query_exclusions(state["query_text"])
        if unsafe_exclusions:
            return {"stop": PipelineStop(
                "UNSUPPORTED_INTENT",
                "Negative or exclusion semantics cannot safely be processed: " + ", ".join(unsafe_exclusions),
            )}
        return {}

    async def _understand_query(self, state: PipelineState, context: PipelineContext) -> PipelineState:
        started_at = time.perf_counter()
        try:
            sporting_goods = None
            if self._graph is not None and context.request.session_id:
                source = FieldEvidence(turn_id=context.gateway_request_id, text=state["query_text"])
                active = context.shopping_request
                if (
                    active and active.unresolved_field == "audience" and self.catalog_audience
                    and self.catalog_audience.supported(active.fields.category)
                ):
                    return await self._understand_catalog_reply(active, source, context)
                sporting_goods = start_sporting_goods_request(source)
                if active is not None and unresolved_sporting_reply(active, source.text, sporting_goods):
                    return self._clarification(active, context)
                reply = resolve_catalog_clarification(active, source)
                sports_reply = resolve_sporting_goods_reply(active, source)
                if sports_reply is not None and sports_reply[0].fields.product_type == "dumbbell":
                    reply = sports_reply
                if reply is not None:
                    # Exact product names and ceiling replies can be verified from the source directly.
                    quoted_reply = QueryUnderstandingResult(
                        query=source.text, output=QueryUnderstandingOutput(semantic_query=source.text),
                    )
                    return self._ready_shopping_update(quoted_reply, *reply)
                draft = start_catalog_clarification(source)
                if draft is not None:
                    request = merge_catalog_draft(active, draft)
                    if request is None:
                        return {"stop": PipelineStop("INVALID_INPUT", "The price bounds could not be combined.")}
                    return self._clarification(request, context)
                if active and active.clarification_source and is_vague_reply(source.text):
                    return self._clarification(active, context)
                has_context = active is not None and bool(active.evidence or active.unresolved_field)
                if self.shopping_turn_gateway and (has_context or sporting_goods is not None):
                    independent_query = (
                        sporting_goods is None and sports_reply is None and can_parse_independent_query(source.text)
                    )
                    return await self._understand_shopping_turn(
                        context, source, sporting_goods, independent_query=independent_query,
                    )
            result: PipelineState = {"query_result": await self._parse_query(state["query_text"], context)}
            if sporting_goods is not None:
                result["sporting_goods_draft"] = sporting_goods
            return result
        except GatewayError as exc:
            if exc.deadline_scope == "parent":
                raise
            logger.warning("[%s] Phase 8 Gateway failed (%s).", context.request_id, exc.category.value)
        except Exception as exc:
            logger.error("[%s] Phase 8 query understanding failed: %s", context.request_id, type(exc).__name__)
        finally:
            context.stage_latencies["phase8_query_understanding"] = (time.perf_counter() - started_at) * 1000.0
        return {"stop": PipelineStop("INVALID_INPUT", "Failed to parse query structure.")}

    async def _parse_query(
        self, text: str, context: PipelineContext, *, verified_product: str | None = None,
    ) -> QueryUnderstandingResult:
        verified: dict[str, Any] = {}
        if verified_product is not None:
            verified["verified_product"] = verified_product
        elif self.catalog_audience and context.request.session_id:
            verified["catalog_product_hint"] = self.catalog_audience.product_hint
        return await self.query_engine.parse_query_async(
            text, request_id=context.gateway_request_id, task_id=context.query_task_id,
            parent_deadline_mono=context.parent_deadline_mono, **verified,
        )

    async def _understand_shopping_turn(
        self, context: PipelineContext, source: FieldEvidence, sporting_goods: ShoppingRequest | None,
        *, independent_query: bool,
    ) -> PipelineState:
        active = context.shopping_request
        pending = active.pending_question.model_dump() if active and active.pending_question else None
        if pending is None and active and active.unresolved_field is not None:
            pending = {"field": active.unresolved_field}
        try:
            response = await self.shopping_turn_gateway.complete(GatewayRequest(
                task=TaskType.QUERY_UNDERSTANDING,
                profile=SHOPPING_TURN_PROFILE,
                schema_id=SHOPPING_TURN_SCHEMA_ID,
                response_schema=ShoppingTurnProposal,
                request_id=context.gateway_request_id,
                task_id=uuid.uuid4().hex,
                system_prompt=SHOPPING_TURN_PROMPT,
                user_prompt=shopping_turn_input(
                    normalize("NFC", source.text), active.fields.model_dump(exclude_defaults=True) if active else {}, pending,
                ),
                parent_deadline_mono=context.parent_deadline_mono,
            ))
        except GatewayError as exc:
            if exc.deadline_scope == "parent" or not independent_query:
                raise
            logger.debug("[%s] Shopping turn unavailable; parsing the message on its own.", context.request_id)
            return {"query_result": await self._parse_query(source.text, context)}
        proposal = ShoppingTurnProposal.model_validate(response.payload)
        decision = validate_shopping_proposal(proposal, active, source, sporting_goods)
        usage = TokenUsageMetadata(
            prompt_tokens=response.usage.input_tokens or 0,
            candidates_tokens=response.usage.output_tokens or 0,
            total_tokens=response.usage.total_tokens or 0,
        )
        result = QueryUnderstandingResult(
            query=source.text, output=QueryUnderstandingOutput(semantic_query=source.text), token_usage=usage,
        )
        if decision is None:
            if sporting_goods is not None:
                # The exact broad request and its filters were verified from the user text.
                update = self._apply_sporting_draft(sporting_goods, context)
                update["query_result"] = result
                return update
            if not independent_query:
                return {
                    "query_result": result,
                    "stop": PipelineStop("INVALID_INPUT", "The shopping update could not be verified."),
                }
            logger.debug("[%s] Unverified shopping update; parsing the message on its own.", context.request_id)
        if decision is None or decision.request is None:
            result = await self._parse_query(
                source.text, context,
                verified_product=decision.new_product if decision is not None else None,
            )
            parsed_usage = result.token_usage
            if parsed_usage:
                usage = TokenUsageMetadata(
                    prompt_tokens=usage.prompt_tokens + parsed_usage.prompt_tokens,
                    candidates_tokens=usage.candidates_tokens + parsed_usage.candidates_tokens,
                    total_tokens=usage.total_tokens + parsed_usage.total_tokens,
                )
            return {"query_result": result.model_copy(update={"token_usage": usage})}
        request = decision.request
        if decision.semantic_query is None:
            if sporting_goods is request or request.lifecycle == "waiting_for_input":
                update = (
                    self._apply_sporting_draft(request, context)
                    if sporting_goods is request else self._clarification(request, context)
                )
                update["query_result"] = result
                return update
            if context.request.language == "en":
                overview = "The budget is updated. You can specify the product type when ready."
            else:
                overview = "Đã cập nhật ngân sách. Bạn có thể bổ sung loại sản phẩm."
            return {
                "query_result": result,
                "stop": PipelineStop("CLARIFICATION_REQUIRED", overview),
                "shopping_request_update": request,
            }

        return self._ready_shopping_update(result, request, decision.semantic_query)

    @staticmethod
    def _ready_shopping_update(
        result: QueryUnderstandingResult, request: ShoppingRequest, semantic_query: str,
    ) -> PipelineState:
        constraints, semantics = request.search_constraints()
        return {
            "query_result": result.model_copy(update={"output": QueryUnderstandingOutput(
                semantic_query=semantic_query,
                hard_constraints=constraints,
                soft_preferences=request.fields.soft_preferences,
            )}),
            "constraints_validated": True,
            "price_boundary_semantics": semantics,
            "shopping_request_update": request,
        }

    async def _validate_constraints(self, state: PipelineState, context: PipelineContext) -> PipelineState:
        if state.get("constraints_validated"):
            return {}
        query_result = state["query_result"]
        output = query_result.output
        if not query_result.is_valid:
            reason = (
                query_result.validation_errors[0]
                if query_result.validation_errors
                else (output.clarification_reason or "Invalid shopping query.")
            )
            return {"stop": PipelineStop("INVALID_INPUT", reason)}

        if self._graph is not None and context.request.session_id:
            source = FieldEvidence(turn_id=context.gateway_request_id, text=state["query_text"])
            followup = resolve_sporting_goods_reply(context.shopping_request, source)
            if followup is not None:
                return self._ready_shopping_update(query_result, *followup)
            request = state.get("sporting_goods_draft")
            if request is not None:
                return self._apply_sporting_draft(request, context)

        if output.needs_clarification:
            reason = (
                output.clarification_reason
                or "Your shopping query requires clarification before we can recommend products."
            )
            return {"stop": PipelineStop("CLARIFICATION_REQUIRED", reason)}

        constraints = output.hard_constraints
        currency = (constraints.currency or "INR").upper()
        if currency != "INR":
            return {"stop": PipelineStop(
                "UNSUPPORTED_INTENT", f"Catalog prices are in INR; currency '{currency}' is not supported.",
            )}

        if constraints.min_price is None and constraints.max_price is None:
            return {"constraints_validated": True}
        resolution = PriceBoundaryAdapter.resolve(
            query=state["query_text"],
            min_price=constraints.min_price,
            max_price=constraints.max_price,
        )
        if not resolution.is_resolved:
            logger.info(
                "[%s] Price boundary could not be resolved safely: %s",
                context.request_id,
                resolution.unresolved_reason,
            )
            return {"stop": PipelineStop(
                "CLARIFICATION_REQUIRED",
                resolution.unresolved_reason
                or "Please clarify your budget operator (e.g. 'under 3000' or 'at least 1000').",
            )}
        return {"constraints_validated": True, "price_boundary_semantics": resolution.semantics}

    @staticmethod
    def _clarification(
        request: ShoppingRequest, context: PipelineContext, *, wording: str | None = None,
    ) -> PipelineState:
        updated, clarification, overview = clarify_request(request, context.request.language, wording=wording)
        return {
            "stop": PipelineStop("CLARIFICATION_REQUIRED", overview, clarification=clarification),
            "shopping_request_update": updated,
        }

    def _apply_sporting_draft(self, draft: ShoppingRequest, context: PipelineContext) -> PipelineState:
        request = merge_sporting_restatement(context.shopping_request, draft)
        if request is None:
            return {"stop": PipelineStop("INVALID_INPUT", "The price bounds could not be combined.")}
        return self._clarification(request, context)

    async def _clarify_catalog(self, state: PipelineState, context: PipelineContext) -> PipelineState:
        catalog = self.catalog_audience
        if catalog is None or self.catalog_fields_gateway is None or self._graph is None or not context.request.session_id:
            return {}
        result = state["query_result"]
        output = result.output
        constraints = output.hard_constraints
        if not catalog.supported(constraints.category):
            return {}

        source = FieldEvidence(turn_id=context.gateway_request_id, text=state["query_text"])
        if state.get("shopping_request_update") is not None:
            return {}
        request = confirmed_request(
            output, state.get("price_boundary_semantics", {}), source, lifecycle="ready_to_search",
        )
        if request.fields.category != constraints.category:
            return {}
        hint = catalog.product_hint(source.text)
        if hint is None and request.fields.semantic_query is None:
            return {}
        semantic = catalog.semantic_query(output.semantic_query, hint)
        proposal, usage = await self._catalog_fields(constraints.category, source, context)
        result = self._with_catalog_usage(result, usage)
        answer = catalog.validate_answer(proposal, source.text, constraints.category) if proposal else None
        if answer is not None:
            request.fields.semantic_query = semantic
            request.evidence["semantic_query"] = source
            if answer.audience is None:
                request.skipped_fields = ["audience"]
            else:
                request.fields.audience = answer.audience
                request.evidence["audience"] = source.model_copy(update={"text": answer.evidence})
            return self._ready_shopping_update(result, request, semantic)
        has_refinements = bool(output.soft_preferences) or any(
            value is not None for value in (constraints.brand, constraints.min_price, constraints.max_price, constraints.min_rating)
        )
        if has_refinements and not catalog.mentions_audience(source.text):
            return {"query_result": result}
        language = question_language(source.text, context.request.language)
        if not catalog.option_labels(constraints.category, language):
            return {"query_result": result}

        request.fields.semantic_query = semantic
        request.evidence["semantic_query"] = source
        request.clarification_field = "audience"
        request.clarification_source = source
        update = await self._ask_catalog_question(request, context)
        update["query_result"] = result
        return update

    async def _ask_catalog_question(self, active: ShoppingRequest, context: PipelineContext) -> PipelineState:
        if active.questions_asked >= MAX_CLARIFICATION_QUESTIONS:
            return self._clarification(active, context)
        source = active.clarification_source
        language = question_language(source.text if source else "", context.request.language)
        labels = self.catalog_audience.option_labels(active.fields.category, language)
        if not labels:
            return self._clarification(active, context)
        question = await self._catalog_question(labels, language, active, context)
        return self._clarification(active, context, wording=question)

    async def _catalog_question(
        self, labels: list[str], language: Language, active: ShoppingRequest, context: PipelineContext,
    ) -> str:
        if self.catalog_question_gateway is not None:
            try:
                response = await self.catalog_question_gateway.complete(GatewayRequest(
                    task=TaskType.QUERY_UNDERSTANDING,
                    profile=CATALOG_QUESTION_PROFILE,
                    schema_id=CATALOG_QUESTION_SCHEMA_ID,
                    response_schema=CatalogQuestion,
                    request_id=context.gateway_request_id,
                    task_id=uuid.uuid4().hex,
                    system_prompt=CATALOG_QUESTION_PROMPTS[language],
                    user_prompt=catalog_question_input(active.unresolved_field, language),
                    parent_deadline_mono=context.parent_deadline_mono,
                ))
                wording = self.catalog_audience.render_question(response.payload.question, labels, language)
                if wording is not None and (active.pending_question is None or wording != active.pending_question.text):
                    return wording
            except GatewayError as exc:
                if exc.deadline_scope == "parent":
                    raise
                logger.debug("[%s] Catalog question route unavailable.", context.request_id)
        return self.catalog_audience.fallback_question(labels, language, active.questions_asked)

    async def _understand_catalog_reply(
        self, active: ShoppingRequest, source: FieldEvidence, context: PipelineContext,
    ) -> PipelineState:
        proposal, usage = await self._catalog_fields(active.fields.category, source, context)
        message = normalize("NFC", source.text)
        catalog = self.catalog_audience
        named_product = catalog.product_hint(message)
        category = resolve_category(message)
        new_product = None
        if proposal and grounded_phrase(proposal.product, message) and resolve_category(proposal.product) == category:
            new_product = proposal.product
        if can_parse_independent_query(message) and (
            category != active.fields.category
            or (new_product is not None and normalized_phrase(catalog.semantic_query(new_product, named_product))
                != normalized_phrase(active.fields.semantic_query or ""))
        ):
            draft = start_catalog_clarification(source)
            if draft is not None:
                return self._clarification(draft, context)
            result = await self._parse_query(source.text, context, verified_product=new_product)
            return {
                "query_result": self._with_catalog_usage(result, usage),
                "sporting_goods_draft": start_sporting_goods_request(source),
            }

        answer = catalog.validate_answer(proposal, message, active.fields.category) if proposal else None
        parsed = parse_constraints(message)
        semantics = PriceBoundaryAdapter.resolve(source.text, parsed.min_price, parsed.max_price)
        if parsed.issues or not semantics.is_resolved:
            reason = " ".join(parsed.issues) or semantics.unresolved_reason or "Please clarify the price boundary."
            return {"stop": PipelineStop("CLARIFICATION_REQUIRED", reason)}
        if (
            parsed.min_price is None and parsed.max_price is None and proposal
            and proposal.budget and grounded_phrase(proposal.budget, message)
        ):
            return {"stop": PipelineStop("CLARIFICATION_REQUIRED", "Please give the price limit as a number with its operator.")}
        semantic = active.fields.semantic_query
        if semantic is None:
            return self._clarification(active, context)
        draft = confirmed_request(
            QueryUnderstandingOutput(semantic_query=semantic, hard_constraints=HardConstraints(
                min_price=parsed.min_price, max_price=parsed.max_price, min_rating=parsed.min_rating,
            )),
            semantics.semantics, source, lifecycle="ready_to_search",
        )
        request = merge_numeric_filters(active, draft)
        if request is None:
            return {"stop": PipelineStop("INVALID_INPUT", "The price bounds could not be combined.")}
        result = QueryUnderstandingResult(
            query=source.text, output=QueryUnderstandingOutput(semantic_query=semantic), token_usage=usage,
        )
        if answer is None:
            update = await self._ask_catalog_question(request, context)
            update["query_result"] = result
            return update
        fields = request.fields.model_copy(update={"audience": answer.audience})
        saved_evidence = {field: item for field, item in request.evidence.items() if field != "audience"}
        skipped = [field for field in request.skipped_fields if field != "audience"]
        if answer.audience is None:
            skipped.append("audience")
        else:
            saved_evidence["audience"] = source.model_copy(update={"text": answer.evidence})
        ready = ShoppingRequest(
            request_id=request.request_id, lifecycle="ready_to_search", fields=fields, evidence=saved_evidence,
            skipped_fields=skipped, questions_asked=request.questions_asked,
        )
        return self._ready_shopping_update(result, ready, semantic)

    async def _catalog_fields(
        self, category: str, source: FieldEvidence, context: PipelineContext,
    ) -> tuple[CatalogFields | None, TokenUsageMetadata | None]:
        if self.catalog_fields_gateway is None:
            return None, None
        try:
            response = await self.catalog_fields_gateway.complete(GatewayRequest(
                task=TaskType.QUERY_UNDERSTANDING, profile=CATALOG_FIELDS_PROFILE, schema_id=CATALOG_FIELDS_SCHEMA_ID,
                response_schema=CatalogFields, request_id=context.gateway_request_id, task_id=uuid.uuid4().hex,
                system_prompt=catalog_fields_prompt(self.catalog_audience.field_context(category)),
                user_prompt=normalize("NFC", source.text),
                parent_deadline_mono=context.parent_deadline_mono,
            ))
        except GatewayError as exc:
            if exc.deadline_scope == "parent":
                raise
            logger.debug("[%s] Catalog field extraction unavailable.", context.request_id)
            return None, None
        usage = TokenUsageMetadata(
            prompt_tokens=response.usage.input_tokens or 0, candidates_tokens=response.usage.output_tokens or 0,
            total_tokens=response.usage.total_tokens or 0,
        )
        return response.payload, usage

    @staticmethod
    def _with_catalog_usage(result: QueryUnderstandingResult, usage: TokenUsageMetadata | None) -> QueryUnderstandingResult:
        if usage is None:
            return result
        previous = result.token_usage
        if previous is not None:
            usage = TokenUsageMetadata(
                prompt_tokens=previous.prompt_tokens + usage.prompt_tokens,
                candidates_tokens=previous.candidates_tokens + usage.candidates_tokens,
                total_tokens=previous.total_tokens + usage.total_tokens,
            )
        return result.model_copy(update={"token_usage": usage})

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
