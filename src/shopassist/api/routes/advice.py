"""V3 single-product and multi-product advisory endpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status

from shopassist.advice.llm_tasks import TemporaryLLMFailure
from shopassist.advice.resolver import resolve_product
from shopassist.advice.session_store import RequestKeyConflict, SessionNotFound
from shopassist.api.v3_schemas import AdvisoryResponse, OpenAskRequest, OpenSessionRequest, TurnRequest


router = APIRouter(prefix="/v3/advice", tags=["V3 Advisory"])


def _deps(request: Request):
    engine = getattr(request.app.state, "engine", None)
    store = getattr(request.app.state, "session_store", None)
    orchestrator = getattr(request.app.state, "orchestrator", None)
    if engine is None or store is None or orchestrator is None:
        raise HTTPException(status_code=503, detail="V3 advisory dependencies are unavailable")
    return engine, store, orchestrator


async def _resolve(engine, reference):
    async with engine.connect() as conn:
        try:
            return await resolve_product(conn, reference)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except PermissionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None


async def _resolve_many(engine, references: list[str]) -> list[dict]:
    if not 1 <= len(references) <= 5:
        raise HTTPException(status_code=422, detail="Select between 1 and 5 products")
    products = [await _resolve(engine, reference) for reference in references]
    if len({product["product_id"] for product in products}) != len(products):
        raise HTTPException(status_code=422, detail="A session cannot contain duplicate products")
    if len({product["category"] for product in products}) != 1:
        raise HTTPException(status_code=422, detail="All products in a comparison must belong to the same category")
    return products


@router.post("/sessions", response_model=AdvisoryResponse, status_code=status.HTTP_201_CREATED)
async def open_session(payload: OpenSessionRequest, request: Request):
    engine, store, _ = _deps(request)
    products = await _resolve_many(engine, payload.references)
    session_id = await store.open_session(payload.shopper.ref, products)
    return AdvisoryResponse(session_id=session_id, product=products[0], products=products, outcome="selected")


@router.get("/sessions/current")
async def current_session(chat_id: int, user_id: int, request: Request):
    _, store, _ = _deps(request)
    result = await store.current_session_with_product(f"{chat_id}:{user_id}")
    if result is None:
        raise HTTPException(status_code=404, detail="No active advisory session")
    return result


@router.post("/open-and-ask", response_model=AdvisoryResponse)
async def open_and_ask(payload: OpenAskRequest, request: Request):
    engine, store, orchestrator = _deps(request)
    products = await _resolve_many(engine, payload.references)
    session_id = await store.open_session(payload.shopper.ref, products)
    try:
        turn = await orchestrator.answer(session_id, payload.shopper.ref, payload.request_key, payload.message)
    except TemporaryLLMFailure:
        await store.discard_session(session_id, payload.shopper.ref)
        raise HTTPException(status_code=503, detail="LLM Gateway temporarily unavailable; retry the request") from None
    except Exception:
        await store.discard_session(session_id, payload.shopper.ref)
        raise
    return AdvisoryResponse(session_id=session_id, product=products[0], products=products,
                            turn=turn, outcome=turn["outcome"])


@router.post("/sessions/{session_id}/turns", response_model=AdvisoryResponse)
async def create_turn(session_id: UUID, payload: TurnRequest, request: Request):
    _, store, orchestrator = _deps(request)
    try:
        products = await store.get_products(session_id, payload.shopper.ref)
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    if not products:
        raise HTTPException(status_code=404, detail="Session not found or has no selected products")
    try:
        turn = await orchestrator.answer(session_id, payload.shopper.ref, payload.request_key, payload.message)
    except RequestKeyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except TemporaryLLMFailure:
        raise HTTPException(status_code=503, detail="LLM Gateway temporarily unavailable; retry with the same request_key") from None
    return AdvisoryResponse(session_id=session_id, product=products[0], products=products,
                            turn=turn, outcome=turn["outcome"])
