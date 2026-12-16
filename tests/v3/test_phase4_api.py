from __future__ import annotations

from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from shopassist.api.routes import advice


def _product(reference: str, category: str = "Computers"):
    return {
        "product_id": reference * 32,
        "pid": reference,
        "product_name": f"{reference.upper()} keyboard",
        "category": category,
        "product_url": f"https://catalog.example/{reference}",
    }


class FakeStore:
    def __init__(self):
        self.sessions = {}

    async def open_session(self, owner, products):
        session_id = uuid4()
        if isinstance(products, dict):
            products = [products]
        self.sessions[str(session_id)] = {
            "owner": owner,
            "products": [{**product, "position": index, "sub_domain": "keyboard"}
                         for index, product in enumerate(products, 1)],
        }
        return session_id

    async def discard_session(self, session_id, owner):
        self.sessions.pop(str(session_id), None)

    async def get_products(self, session_id, owner):
        session = self.sessions.get(str(session_id))
        if session is None or session["owner"] != owner:
            from shopassist.advice.session_store import SessionNotFound
            raise SessionNotFound()
        return session["products"]

    async def current_session_with_product(self, owner):
        matches = [session for session in self.sessions.values() if session["owner"] == owner]
        if not matches:
            return None
        products = matches[-1]["products"]
        return {"session_id": "latest", "product": products[0], "products": products}


class FakeOrchestrator:
    async def answer(self, session_id, owner, key, message):
        return {"reply_text": "Comparison reply", "outcome": "answered", "citations": [], "request_key": key}


def _client(monkeypatch):
    app = FastAPI()
    app.include_router(advice.router)
    app.state.engine = object()
    app.state.session_store = FakeStore()
    app.state.orchestrator = FakeOrchestrator()
    products = {
        "a": _product("a"),
        "b": _product("b"),
        "watch": _product("c", "Watches"),
        "outside": _product("d", "Cameras & Accessories"),
    }

    async def resolve(_engine, reference):
        if reference not in products:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="not found")
        product = products[reference]
        if product["category"] == "Cameras & Accessories":
            from fastapi import HTTPException
            raise HTTPException(status_code=422, detail="outside scope")
        return product

    monkeypatch.setattr(advice, "_resolve", resolve)
    return TestClient(app), app


def test_open_multi_product_session_returns_all_products_and_keeps_legacy_product(monkeypatch):
    client, app = _client(monkeypatch)
    response = client.post("/v3/advice/sessions", json={
        "shopper": {"chat_id": 1, "user_id": 2}, "product_refs": ["a", "b"]
    })
    assert response.status_code == 201
    payload = response.json()
    assert len(payload["products"]) == 2
    assert payload["product"]["product_id"] == payload["products"][0]["product_id"]
    assert [product["position"] for product in app.state.session_store.sessions[payload["session_id"]]["products"]] == [1, 2]


def test_multi_product_open_and_ask_creates_session_and_runs_first_turn(monkeypatch):
    client, _ = _client(monkeypatch)
    response = client.post("/v3/advice/open-and-ask", json={
        "shopper": {"chat_id": 1, "user_id": 2},
        "product_refs": ["a", "b"],
        "message": "Which is better for a quiet office?",
        "request_key": "tg:1:4",
    })
    assert response.status_code == 200
    assert len(response.json()["products"]) == 2
    assert response.json()["turn"]["reply_text"] == "Comparison reply"


def test_cross_category_comparison_is_rejected_without_creating_a_session(monkeypatch):
    client, app = _client(monkeypatch)
    response = client.post("/v3/advice/sessions", json={
        "shopper": {"chat_id": 1, "user_id": 2}, "product_refs": ["a", "watch"]
    })
    assert response.status_code == 422
    assert app.state.session_store.sessions == {}


def test_out_of_scope_or_unresolved_comparison_does_not_create_a_partial_session(monkeypatch):
    client, app = _client(monkeypatch)
    for ref, status in (("outside", 422), ("missing", 404)):
        response = client.post("/v3/advice/sessions", json={
            "shopper": {"chat_id": 1, "user_id": 2}, "product_refs": ["a", ref]
        })
        assert response.status_code == status
        assert app.state.session_store.sessions == {}


def test_follow_up_turn_accepts_a_multi_product_session(monkeypatch):
    client, app = _client(monkeypatch)
    opened = client.post("/v3/advice/sessions", json={
        "shopper": {"chat_id": 1, "user_id": 2}, "product_refs": ["a", "b"]
    })
    sid = opened.json()["session_id"]
    response = client.post(f"/v3/advice/sessions/{sid}/turns", json={
        "shopper": {"chat_id": 1, "user_id": 2}, "request_key": "tg:1:5", "message": "Keep it under 1,500 INR"
    })
    assert response.status_code == 200
    assert len(response.json()["products"]) == 2


def test_current_session_exposes_all_selected_products(monkeypatch):
    client, _ = _client(monkeypatch)
    opened = client.post("/v3/advice/sessions", json={
        "shopper": {"chat_id": 1, "user_id": 2}, "product_refs": ["a", "b"]
    })
    assert opened.status_code == 201
    current = client.get("/v3/advice/sessions/current", params={"chat_id": 1, "user_id": 2})
    assert current.status_code == 200
    assert len(current.json()["products"]) == 2
    assert current.json()["product"]["product_id"] == current.json()["products"][0]["product_id"]
