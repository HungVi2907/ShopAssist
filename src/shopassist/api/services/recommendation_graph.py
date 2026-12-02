"""LangGraph runner for stateless and checkpointed shopping requests."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from time import monotonic
from typing import TYPE_CHECKING, Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command

from shopassist.api.exceptions import TurnConflictException
from shopassist.api.schemas import RecommendationResponse
from shopassist.api.services.orchestrator import PipelineContext, PipelineStage
from shopassist.api.services.shopping_request import FieldEvidence, ShoppingRequest, confirmed_request

if TYPE_CHECKING:
    from langchain_core.runnables import RunnableConfig
    from shopassist.api.services.postgres_checkpoint import PostgresCheckpointStore

logger = logging.getLogger(__name__)
_COMPLETED_STATUSES = frozenset({
    "SUCCESS", "DETERMINISTIC_FALLBACK", "NO_RESULTS", "CLARIFICATION_REQUIRED", "UNSUPPORTED_INTENT", "GREETING",
})


class CompletedTurn(TypedDict):
    turn_id: str
    fingerprint: str
    response: dict[str, Any]


class CheckpointState(TypedDict, total=False):
    shopping_request: dict[str, Any]
    completed_turn: CompletedTurn


@dataclass(frozen=True)
class _TurnEntry:
    fingerprint: str
    response: dict[str, Any] | None = None


@dataclass
class _SessionAccess:
    last_access: float
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    active_calls: int = 0
    turns: dict[str, _TurnEntry] = field(default_factory=dict)


class RecommendationGraph:
    def __init__(
        self,
        stages: Mapping[str, PipelineStage],
        build_response: PipelineStage,
        ttl_seconds: int,
        record_turn: Callable[[PipelineContext], Awaitable[None]],
        postgres_checkpoint: PostgresCheckpointStore | None = None,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._record_turn = record_turn
        self._postgres_checkpoint = postgres_checkpoint
        self._sessions: dict[str, _SessionAccess] = {}
        self._stateless = _build_graph(stages, build_response).compile()
        self._session_workflow = _build_graph(stages, build_response, persistent=True)
        if postgres_checkpoint is None:
            self._checkpointer = InMemorySaver()
            self._session_graph = self._session_workflow.compile(checkpointer=self._checkpointer)

    async def run(self, context: PipelineContext) -> None:
        if self._postgres_checkpoint is None:
            self._expire_sessions(monotonic())
        session_id = context.request.session_id
        if not session_id:
            await self._stateless.ainvoke({}, context=context)
            return

        config: RunnableConfig = {"configurable": {"thread_id": session_id}}
        if self._postgres_checkpoint is not None:
            await self._run_postgres(context, config, session_id, self._postgres_checkpoint)
        else:
            await self._run_memory(context, config, session_id)

    async def _run_memory(self, context: PipelineContext, config: RunnableConfig, session_id: str) -> None:
        access = self._sessions.get(session_id)
        if access is None:
            access = self._sessions[session_id] = _SessionAccess(last_access=monotonic())
        access.active_calls += 1
        try:
            async with access.lock:
                _check_deadline(context)
                turn_id = context.request.turn_id
                if turn_id is not None and await self._replay_or_bind(context, access, config, turn_id):
                    return
                await self._session_graph.ainvoke(
                    {}, config, context=context, durability="exit",
                )
                await self._record_completed_turn(context)
        finally:
            access.last_access = monotonic()
            access.active_calls -= 1

    async def _run_postgres(
        self, context: PipelineContext, config: RunnableConfig, session_id: str, store: PostgresCheckpointStore,
    ) -> None:
        from psycopg import Rollback

        async with store.session(session_id) as session:
            _check_deadline(context)
            turn_id = context.request.turn_id
            if turn_id is not None:
                cached = await session.bind_turn(turn_id, _fingerprint(context))
                _check_deadline(context)
                if cached is not None:
                    _restore_response(context, cached)
                    return

            graph = self._session_workflow.compile(checkpointer=session.saver)
            # The key binding survives a failed attempt. The checkpoint and response
            # commit together using the same connection and transaction.
            async with session.connection.transaction():
                await graph.ainvoke({}, config, context=context, durability="exit")
                _check_deadline(context)
                response = context.turn_state["response"]
                if response.status not in _COMPLETED_STATUSES:
                    raise Rollback()
                if turn_id is not None:
                    await session.complete_turn(turn_id, _response_payload(response))
                _check_deadline(context)
            await self._record_completed_turn(context)

    async def _record_completed_turn(self, context: PipelineContext) -> None:
        if context.turn_state["response"].status in _COMPLETED_STATUSES:
            try:
                await self._record_turn(context)
            except Exception as exc:
                logger.warning("[%s] Could not record completed turn history (%s)", context.request_id, type(exc).__name__)

    async def _replay_or_bind(
        self, context: PipelineContext, access: _SessionAccess, config: RunnableConfig, turn_id: str,
    ) -> bool:
        fingerprint = _fingerprint(context)
        entry = access.turns.get(turn_id)
        if entry is None or entry.response is None:
            # Index the latest committed result before a new turn can replace it in the graph state.
            checkpoint = await self._checkpointer.aget_tuple(config)
            committed = checkpoint.checkpoint["channel_values"].get("completed_turn") if checkpoint else None
            if committed:
                access.turns[committed["turn_id"]] = _TurnEntry(committed["fingerprint"], committed["response"])
            entry = access.turns.get(turn_id)
        _check_deadline(context)
        if entry is not None and entry.fingerprint != fingerprint:
            raise TurnConflictException()
        if entry is not None and entry.response is not None:
            _restore_response(context, entry.response)
            return True

        access.turns[turn_id] = _TurnEntry(fingerprint)
        context.turn_fingerprint = fingerprint
        return False

    def _expire_sessions(self, now: float) -> None:
        expired = [
            session_id for session_id, access in self._sessions.items()
            if access.active_calls == 0 and now - access.last_access >= self._ttl_seconds
        ]
        for session_id in expired:
            self._checkpointer.delete_thread(session_id)
            del self._sessions[session_id]


def _check_deadline(context: PipelineContext) -> None:
    if context.parent_deadline_mono is not None and time.monotonic() >= context.parent_deadline_mono:
        raise asyncio.TimeoutError


def _fingerprint(context: PipelineContext) -> str:
    payload = context.request.model_dump_json(exclude={"session_id", "turn_id"})
    return sha256(payload.encode("utf-8")).hexdigest()


def _response_payload(response: RecommendationResponse) -> dict[str, Any]:
    return response.model_dump(mode="json", exclude={"request_id"})


def _restore_response(context: PipelineContext, payload: dict[str, Any]) -> None:
    context.turn_state["response"] = RecommendationResponse.model_validate({**payload, "request_id": context.request_id})
    logger.info("[%s] Replayed completed recommendation turn.", context.request_id)


def _build_graph(stages: Mapping[str, PipelineStage], build_response: PipelineStage, *, persistent: bool = False):
    graph = StateGraph(CheckpointState, context_schema=PipelineContext)
    stage_names = (*stages, "build_response")
    after_response = END
    if not persistent:
        graph.add_edge(START, stage_names[0])
    else:
        graph.add_node("load_request", _load_request)
        graph.add_node("save_request", _save_request)
        graph.add_edge(START, "load_request")
        graph.add_edge("load_request", stage_names[0])
        graph.add_edge("save_request", END)
        after_response = "save_request"

    for (name, stage), next_node in zip(stages.items(), stage_names[1:]):
        destinations = (next_node, "build_response") if next_node != "build_response" else (next_node,)
        graph.add_node(name, _graph_node(name, stage, next_node), destinations=destinations)

    graph.add_node(
        "build_response", _graph_node("build_response", build_response, after_response), destinations=(after_response,),
    )
    return graph


async def _load_request(state: CheckpointState, runtime: Runtime[PipelineContext]) -> CheckpointState:
    context = runtime.context
    saved = state.get("shopping_request")
    context.shopping_request = ShoppingRequest.model_validate(saved) if saved is not None else None
    reason = context.shopping_request.lifecycle if context.shopping_request else "empty"
    logger.debug("[%s] LangGraph node=load_request next=guard_input reason=%s", context.request_id, reason)
    return {}


async def _save_request(state: CheckpointState, runtime: Runtime[PipelineContext]) -> CheckpointState:
    context = runtime.context
    turn = context.turn_state
    response = turn["response"]
    _check_deadline(context)
    if response.status not in _COMPLETED_STATUSES:
        return {}

    update: CheckpointState = {}
    if context.request.turn_id is not None and context.turn_fingerprint is not None:
        update["completed_turn"] = CompletedTurn(
            turn_id=context.request.turn_id, fingerprint=context.turn_fingerprint,
            response=_response_payload(response),
        )

    request = turn.get("shopping_request_update")
    if request is None:
        needs_clarification = response.status == "CLARIFICATION_REQUIRED"
        if turn.get("constraints_validated") and response.status != "UNSUPPORTED_INTENT":
            request = confirmed_request(
                turn["query_result"].output,
                turn.get("price_boundary_semantics", {}),
                FieldEvidence(turn_id=context.gateway_request_id, text=turn["query_text"]),
                lifecycle="clarifying" if needs_clarification else "ready_to_search",
            )
        elif context.shopping_request is None and needs_clarification:
            request = ShoppingRequest()

    if request is None:
        return update
    logger.debug("[%s] LangGraph node=save_request next=%s reason=%s", context.request_id, END, request.lifecycle)
    update["shopping_request"] = request.model_dump(mode="json", exclude_none=True)
    return update


def _graph_node(name: str, stage: PipelineStage, next_node: str):
    async def run(state: CheckpointState, runtime: Runtime[PipelineContext]) -> Command:
        context = runtime.context
        update = await stage(context.turn_state, context)
        context.turn_state.update(update)
        if stop := update.get("stop"):
            destination, reason = "build_response", stop.status
        elif response := update.get("response"):
            destination, reason = next_node, response.status
        else:
            destination, reason = next_node, "continue"
        logger.debug("[%s] LangGraph node=%s next=%s reason=%s", context.request_id, name, destination, reason)
        return Command(goto=destination)

    return run
