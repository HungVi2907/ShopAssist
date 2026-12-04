"""In-process state shared by recommendation stages and their runners."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import time
from typing import Any, TypedDict
import uuid

from shopassist.api.schemas import ClarificationDetails, RecommendationRequest, RecommendationResponse
from shopassist.api.services.shopping_request import FieldEvidence, ShoppingRequest
from shopassist.llm.schemas import QueryUnderstandingResult
from shopassist.preferences.schemas import PreferenceRepresentationResult
from shopassist.recommendation.schemas import RecommendationResult
from shopassist.reranking.core import RerankingResult
from shopassist.retrieval.hybrid import HybridRetrievalResult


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

    def field_evidence(self) -> FieldEvidence:
        return FieldEvidence(turn_id=self.gateway_request_id, text=self.request.query.strip())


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
