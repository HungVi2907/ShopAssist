"""HTTP-level tests for V3 session open, 1-shot advice, retries and scope errors."""

from __future__ import annotations

from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from shopassist.advice.llm_tasks import TemporaryLLMFailure
from shopassist.advice.session_store import RequestKeyConflict, SessionNotFound
from shopassist.api.routes import advice


PRODUCT = {"product_id":"a"*32,"pid":"P-1","product_name":"Sample router","category":"Computers","product_url":"https://shop.example/p1"}


class FakeStore:
    def __init__(self):
        self.sessions = {}
        self.discarded = []

    async def open_session(self, owner, product):
        session_id = uuid4()
        products = product if isinstance(product, list) else [product]
        self.sessions[str(session_id)] = (owner, products)
        return session_id

    async def discard_session(self, session_id, owner):
        self.discarded.append(str(session_id))
        self.sessions.pop(str(session_id), None)

    async def get_products(self, session_id, owner):
        item = self.sessions.get(str(session_id))
        if not item or item[0] != owner:
            raise SessionNotFound()
        return [{**product,"position":index,"sub_domain":"router"}
                for index, product in enumerate(item[1], 1)]


class FakeOrchestrator:
    def __init__(self):
        self.seen = {}

    async def answer(self, session_id, owner, key, message):
        old = self.seen.get((str(session_id),key))
        if old:
            if old["input_text"] != message:
                raise RequestKeyConflict()
            return {**old,"replayed":True}
        if message == "gateway failure":
            raise TemporaryLLMFailure()
        result = {"input_text":message,"reply_text":"Grounded test reply","outcome":"answered","fallback_used":False,"citations":[]}
        self.seen[(str(session_id),key)] = result
        return {**result,"replayed":False}


def _test_app(monkeypatch):
    app = FastAPI()
    app.include_router(advice.router)
    app.state.engine = object()
    app.state.session_store = FakeStore()
    app.state.orchestrator = FakeOrchestrator()

    async def resolve(_engine, reference):
        if reference == "outside":
            raise __import__("fastapi").HTTPException(422, detail="outside scope")
        return PRODUCT

    monkeypatch.setattr(advice, "_resolve", resolve)
    return app


def test_open_then_ask_replays_idempotently_and_conflicts(monkeypatch):
    app = _test_app(monkeypatch)
    with TestClient(app) as client:
        opened = client.post("/v3/advice/sessions",json={"shopper":{"chat_id":1,"user_id":2},"product_ref":PRODUCT["product_id"]})
        assert opened.status_code == 201
        sid = opened.json()["session_id"]
        body = {"shopper":{"chat_id":1,"user_id":2},"request_key":"m-1","message":"Tell me about Wi-Fi"}
        path = f"/v3/advice/sessions/{sid}/turns"
        first = client.post(path,json=body)
        second = client.post(path,json=body)
        assert first.status_code == second.status_code == 200
        assert second.json()["turn"]["replayed"] is True
        changed = client.post(path,json={**body,"message":"different text"})
        assert changed.status_code == 409


def test_one_shot_open_and_ask_and_failed_selection_preserves_existing(monkeypatch):
    app = _test_app(monkeypatch)
    with TestClient(app) as client:
        base = {"shopper":{"chat_id":10,"user_id":20},"product_ref":PRODUCT["product_id"]}
        created = client.post("/v3/advice/open-and-ask",json={**base,"message":"Tell me about Wi-Fi","request_key":"one"})
        assert created.status_code == 200 and created.json()["outcome"] == "answered"
        previous = created.json()["session_id"]
        failed = client.post("/v3/advice/open-and-ask",json={**base,"message":"gateway failure","request_key":"two"})
        assert failed.status_code == 503
        assert previous in app.state.session_store.sessions
        assert len(app.state.session_store.discarded) == 1


def test_out_of_scope_reference_is_rejected_before_session_creation(monkeypatch):
    app = _test_app(monkeypatch)
    with TestClient(app) as client:
        response = client.post("/v3/advice/sessions",json={"shopper":{"chat_id":1,"user_id":2},"product_ref":"outside"})
        assert response.status_code == 422
        assert not app.state.session_store.sessions


def test_turn_does_not_disclose_product_for_another_shopper(monkeypatch):
    app = _test_app(monkeypatch)
    with TestClient(app) as client:
        opened = client.post("/v3/advice/sessions",json={
            "shopper":{"chat_id":1,"user_id":2},"product_ref":PRODUCT["product_id"]})
        sid = opened.json()["session_id"]
        response = client.post(f"/v3/advice/sessions/{sid}/turns",json={
            "shopper":{"chat_id":9,"user_id":8},"request_key":"unauthorized","message":"question"})
        assert response.status_code == 404
        assert "product" not in response.json()
