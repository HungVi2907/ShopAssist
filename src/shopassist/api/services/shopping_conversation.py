"""Interpret shopping turns and resolve grounded clarification before retrieval."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any
from unicodedata import normalize
import uuid

from shopassist.api.price_adapter import PriceBoundaryAdapter
from shopassist.api.services.catalog_clarification import (
    is_unsupported_clothing_inquiry, merge_catalog_draft, resolve_catalog_clarification, start_catalog_clarification,
)
from shopassist.api.services.clarification import clarify_request, greeting_overview, is_vague_reply, question_language
from shopassist.api.services.pipeline import PipelineContext, PipelineState, PipelineStop
from shopassist.api.services.shopping_followup import (
    bare_budget_text, can_parse_independent_query, merge_sporting_restatement, resolve_explicit_budget_update,
    resolve_sporting_goods_reply, start_sporting_goods_request, unresolved_sporting_reply, validate_shopping_proposal,
)
from shopassist.api.services.shopping_request import (
    MAX_CLARIFICATION_QUESTIONS, FieldEvidence, ShoppingRequest, confirmed_request, merge_numeric_filters,
)
from shopassist.llm.constraints import parse_constraints
from shopassist.llm.query_understanding import QueryUnderstandingEngine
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
from shopassist.llm_gateway.schemas import GatewayRequest, GatewayUsage, TaskType
from shopassist.preferences.safety import find_unsafe_query_exclusions

if TYPE_CHECKING:
    from shopassist.api.services.catalog_audience import CatalogAudience, Language

logger = logging.getLogger(__name__)


def _query_token_usage(usage: GatewayUsage) -> TokenUsageMetadata:
    return TokenUsageMetadata(
        prompt_tokens=usage.input_tokens or 0,
        candidates_tokens=usage.output_tokens or 0,
        total_tokens=usage.total_tokens or 0,
    )


def _add_query_usage(result: QueryUnderstandingResult, usage: TokenUsageMetadata | None) -> QueryUnderstandingResult:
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


class ShoppingConversation:
    """Run the query and clarification stages for either recommendation runner."""

    def __init__(
        self,
        query_engine: QueryUnderstandingEngine,
        *,
        enabled: bool,
        shopping_turn_gateway: Gateway | None,
        catalog_audience: CatalogAudience | None,
        catalog_fields_gateway: Gateway | None,
        catalog_question_gateway: Gateway | None,
    ) -> None:
        self.enabled = enabled
        self.query_engine = query_engine
        self.shopping_turn_gateway = shopping_turn_gateway
        self.catalog_audience = catalog_audience
        self.catalog_fields_gateway = catalog_fields_gateway
        self.catalog_question_gateway = catalog_question_gateway

    async def guard_input(self, state: PipelineState, context: PipelineContext) -> PipelineState:
        active = context.shopping_request
        text = state["query_text"]
        if self.enabled:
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

    async def understand_query(self, state: PipelineState, context: PipelineContext) -> PipelineState:
        started_at = time.perf_counter()
        try:
            sporting_goods = None
            if self.enabled and context.request.session_id:
                source = context.field_evidence()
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
                if active and active.lifecycle == "ready_to_search" and active.fields.category:
                    budget = resolve_explicit_budget_update(active, source)
                    if budget and budget.request and budget.semantic_query:
                        result = QueryUnderstandingResult(
                            query=f"{budget.semantic_query} {source.normalized_text}",
                            output=QueryUnderstandingOutput(semantic_query=budget.semantic_query),
                        )
                        return self._ready_shopping_update(result, budget.request, budget.semantic_query)
                    if amount := bare_budget_text(source.text):
                        origin = (
                            active.evidence.get("semantic_query") or active.evidence.get("product_type")
                            or active.evidence["category"]
                        )
                        overview = (
                            f"Bạn muốn giá dưới {amount} hay tối đa {amount}? Hãy gửi lại cả mức giá."
                            if question_language(origin.text, context.request.language) == "vi"
                            else f"Do you mean under {amount} or up to {amount}? Please include the amount in your reply."
                        )
                        return {"stop": PipelineStop("CLARIFICATION_REQUIRED", overview)}
                has_context = active is not None and bool(active.evidence or active.unresolved_field)
                if self.shopping_turn_gateway and (has_context or sporting_goods is not None):
                    independent_query = (
                        sporting_goods is None and sports_reply is None and can_parse_independent_query(source.normalized_text)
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
            normalize("NFC", text), request_id=context.gateway_request_id, task_id=context.query_task_id,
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
                    source.normalized_text, active.fields.model_dump(exclude_defaults=True) if active else {}, pending,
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
        usage = _query_token_usage(response.usage)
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
            return {"query_result": _add_query_usage(result, usage)}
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

        if proposal.action == "revise":
            result = result.model_copy(update={"query": f"{decision.semantic_query} {source.normalized_text}"})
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

    async def validate_constraints(self, state: PipelineState, context: PipelineContext) -> PipelineState:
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

        if self.enabled and context.request.session_id:
            source = context.field_evidence()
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

    async def clarify_catalog(self, state: PipelineState, context: PipelineContext) -> PipelineState:
        catalog = self.catalog_audience
        if catalog is None or self.catalog_fields_gateway is None or not self.enabled or not context.request.session_id:
            return {}
        result = state["query_result"]
        output = result.output
        constraints = output.hard_constraints
        if not catalog.supported(constraints.category):
            return {}

        source = context.field_evidence()
        if state.get("shopping_request_update") is not None:
            return {}
        request = confirmed_request(
            output, state.get("price_boundary_semantics", {}), source, lifecycle="ready_to_search",
        )
        if request.fields.category != constraints.category:
            return {}
        hint = catalog.product_hint(source.normalized_text)
        if hint is None and request.fields.semantic_query is None:
            return {}
        semantic = catalog.semantic_query(output.semantic_query, hint)
        proposal, usage = await self._catalog_fields(constraints.category, source, context)
        result = _add_query_usage(result, usage)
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
        message = source.normalized_text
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
                "query_result": _add_query_usage(result, usage),
                "sporting_goods_draft": start_sporting_goods_request(source),
            }

        answer = catalog.validate_answer(proposal, message, active.fields.category) if proposal else None
        parsed = parse_constraints(message)
        semantics = PriceBoundaryAdapter.resolve(message, parsed.min_price, parsed.max_price)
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
                user_prompt=source.normalized_text,
                parent_deadline_mono=context.parent_deadline_mono,
            ))
        except GatewayError as exc:
            if exc.deadline_scope == "parent":
                raise
            logger.debug("[%s] Catalog field extraction unavailable.", context.request_id)
            return None, None
        usage = _query_token_usage(response.usage)
        return response.payload, usage
