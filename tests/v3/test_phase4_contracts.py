from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from pydantic import ValidationError

from shopassist.advice import resolver
from shopassist.advice.session_store import SessionStore
from shopassist.api.v3_schemas import OpenAskRequest, OpenSessionRequest


def _product(pid: str, category: str = "Computers"):
    return {
        "product_id": pid,
        "pid": pid[:8],
        "product_name": f"Product {pid[:4]}",
        "category": category,
        "product_url": f"https://catalog.example/{pid}",
    }


def test_session_request_accepts_two_to_five_product_refs_and_legacy_single_ref():
    shopper = {"chat_id": 11, "user_id": 12}
    single = OpenSessionRequest.model_validate({"shopper": shopper, "product_ref": "one"})
    multiple = OpenSessionRequest.model_validate({"shopper": shopper, "product_refs": ["one", "two"]})
    assert single.product_ref == "one"
    assert multiple.product_refs == ["one", "two"]
    with pytest.raises(ValidationError):
        OpenSessionRequest.model_validate({"shopper": shopper})
    with pytest.raises(ValidationError):
        OpenSessionRequest.model_validate({"shopper": shopper, "product_refs": ["one"]})
    with pytest.raises(ValidationError):
        OpenSessionRequest.model_validate({"shopper": shopper, "product_refs": ["1", "2", "3", "4", "5", "6"]})
    with pytest.raises(ValidationError):
        OpenSessionRequest.model_validate({"shopper": shopper, "product_ref": "one", "product_refs": ["two", "three"]})


def test_open_ask_request_supports_multiple_products():
    payload = OpenAskRequest.model_validate({
        "shopper": {"chat_id": 11, "user_id": 12},
        "product_refs": ["keyboard-a", "keyboard-b"],
        "message": "Which is better for a quiet office?",
        "request_key": "telegram:11:13",
    })
    assert payload.product_refs == ["keyboard-a", "keyboard-b"]


def test_resolve_products_requires_two_to_five_distinct_products_in_same_category(monkeypatch):
    products = {
        "a": _product("a" * 32),
        "b": _product("b" * 32),
        "watch": _product("c" * 32, "Watches"),
        "outside": _product("d" * 32, "Cameras & Accessories"),
    }

    async def fake_resolve(_connection, reference):
        if reference not in products:
            raise LookupError("missing product")
        result = products[reference]
        if result["category"] not in resolver.SUPPORTED_CATEGORIES:
            raise PermissionError("outside scope")
        return result

    monkeypatch.setattr(resolver, "resolve_product", fake_resolve)

    async def run():
        connection = object()
        selected = await resolver.resolve_products(connection, ["a", "b"])
        assert [item["product_id"] for item in selected] == ["a" * 32, "b" * 32]
        for refs, error in [
            (["a"], ValueError),
            (["a", "a"], ValueError),
            (["a", "b", "a"], ValueError),
            (["a", "watch"], ValueError),
            (["a", "outside"], PermissionError),
            (["unknown", "b"], LookupError),
        ]:
            with pytest.raises(error):
                await resolver.resolve_products(connection, refs)
        with pytest.raises(ValueError):
            await resolver.resolve_products(connection, ["a", "b", "a", "b", "a", "b"])

    asyncio.run(run())


def test_phase4_response_exposes_product_list_without_breaking_single_product_shape():
    from shopassist.api.v3_schemas import AdvisoryResponse

    first = _product("a" * 32)
    response = AdvisoryResponse(session_id=uuid4(), product=first, products=[first, _product("b" * 32)], outcome="selected")
    assert response.product == first
    assert len(response.products) == 2


class _Result:
    def __init__(self, scalar=None, rows=None):
        self.scalar = scalar
        self.rows = rows or []

    def scalar_one(self):
        return self.scalar

    def mappings(self):
        return self

    def all(self):
        return self.rows


class _Connection:
    def __init__(self, products=()):
        self.products = products
        self.inserted = []
        self.session_id = uuid4()

    async def execute(self, statement, params=None):
        sql = str(statement)
        if "INSERT INTO advice_sessions" in sql:
            return _Result(scalar=self.session_id)
        if "INSERT INTO advice_session_products" in sql:
            self.inserted.append(params)
            return _Result()
        if "SELECT s.session_id,p.product_id" in sql:
            return _Result(rows=self.products)
        raise AssertionError(f"Unexpected SQL in SessionStore test: {sql}")


class _ConnectionContext:
    def __init__(self, connection):
        self.connection = connection

    async def __aenter__(self):
        return self.connection

    async def __aexit__(self, *_args):
        return None


class _StoreEngine:
    def __init__(self, connection):
        self.connection = connection

    def begin(self):
        return _ConnectionContext(self.connection)

    def connect(self):
        return _ConnectionContext(self.connection)


def test_session_store_persists_comparison_order_and_returns_whole_latest_session():
    products = [_product("a" * 32), _product("b" * 32)]
    connection = _Connection()
    store = SessionStore(_StoreEngine(connection))
    session_id = asyncio.run(store.open_session("1:2", products))
    assert session_id == connection.session_id
    assert [row["position"] for row in connection.inserted] == [1, 2]
    assert [row["product"] for row in connection.inserted] == [products[0]["product_id"], products[1]["product_id"]]

    connection.products = [
        {"session_id": session_id, **product, "position": index, "sub_domain": "keyboard"}
        for index, product in enumerate(products, 1)
    ]
    current = asyncio.run(store.current_session_with_product("1:2"))
    assert current["session_id"] == session_id
    assert len(current["products"]) == 2
    assert current["product"] == current["products"][0]


def test_session_store_rejects_mixed_category_selection_before_database_write():
    products = [_product("a" * 32), _product("b" * 32, "Watches")]
    connection = _Connection()
    with pytest.raises(ValueError, match="same category"):
        asyncio.run(SessionStore(_StoreEngine(connection)).open_session("1:2", products))
    assert connection.inserted == []

