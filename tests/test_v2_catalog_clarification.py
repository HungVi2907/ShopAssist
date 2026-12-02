"""Clarification and late replies across catalog groups and price filters."""

import asyncio

import httpx
import pytest

from shopassist.retrieval.tfidf import SearchResult
from test_v2_single_turn_baseline import STRICT_BUDGET_CASE, baseline_app, catalog, post_shopping_turn, saved_request


@pytest.fixture
def orchestration():
    return "langgraph"


@pytest.fixture
def case():
    return STRICT_BUDGET_CASE


@pytest.mark.parametrize(
    ("query", "answer", "category", "name"),
    [
        ("Tìm đồ điện tử dưới 2.000 INR", "tai nghe", "Mobiles & Accessories", "On-Ear Headphones"),
        ("Shop có đồ điện tử dưới 2.000 INR không?", "tai nghe", "Mobiles & Accessories", "On-Ear Headphones"),
        ("Find accessories under 2000 INR", "laptop sleeve", "Bags, Wallets & Belts", "Sleeve for a Laptop"),
        ("Find furniture under 2000 INR", "chair", "Furniture", "Dining Chair"),
    ],
)
def test_product_type_late_reply_keeps_confirmed_budget(catalog, baseline_app, query, answer, category, name):
    app, gateway, dense, lexical = baseline_app
    dense.return_value = ([], 0.0, 0.0, 0)
    # One catalog hit and a product at exactly the user's ceiling.
    lexical.return_value = [
        SearchResult(1, "equal", name, category, None, 2000, 0.9),
        SearchResult(2, "match", name, category, None, 1999, 0.8),
    ]
    catalog[1].update({key: f"Product: {name}" for key in ("match", "equal")})
    graph = app.state.orchestrator._graph

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            first = (await post_shopping_turn(client, query, "other-domain")).json()
            assert first["status"] == "CLARIFICATION_REQUIRED"
            assert first["clarification"]["field"] == "product_type" and first["clarification"]["questions_asked"] == 1
            draft = await saved_request(graph, "other-domain")

            second = (await post_shopping_turn(client, "not sure", "other-domain")).json()
            assert second["clarification"]["mode"] == "ask" and second["clarification"]["questions_asked"] == 2
            assert second["overview"] != first["overview"]
            waiting = (await post_shopping_turn(client, query, "other-domain")).json()
            assert waiting["clarification"] == {
                "mode": "waiting_for_input", "field": "product_type", "question": None,
                "questions_asked": 2, "questions_this_turn": 0,
            }
            dense.assert_not_awaited()
            lexical.assert_not_called()
            gateway.complete.assert_not_awaited()

            result = (await post_shopping_turn(client, answer, "other-domain")).json()
            assert result["status"] == "SUCCESS", result
            assert [item["product_id"] for item in result["products"]] == ["match"]
            assert dense.await_args.args[2]["category"] == category and dense.await_args.args[2]["max_price"] == 2000
            ready = await saved_request(graph, "other-domain")
            assert ready.request_id == draft.request_id and ready.questions_asked == 2
            assert ready.evidence["max_price"] == draft.evidence["max_price"]
            assert ready.evidence["product_type"].text == answer
            assert ready.fields.max_price.operator == "<" and ready.fields.brand is None

    asyncio.run(run())


@pytest.mark.parametrize(("answer", "operator", "expected_ids"), [("dưới", "<", ["sleeve"]), ("tối đa", "<=", ["boundary", "sleeve"])])
def test_short_price_boundary_reply_keeps_product_and_source(catalog, baseline_app, answer, operator, expected_ids):
    app, _, dense, lexical = baseline_app
    dense.return_value = ([], 0.0, 0.0, 0)
    category = "Bags, Wallets & Belts"
    rows = {row.product_id: row for row in lexical.return_value}
    lexical.return_value = [
        rows["backpack"], SearchResult(2, "boundary", "Laptop Sleeve", category, None, 2000, 0.9), rows["sleeve"],
    ]
    catalog[1]["boundary"] = "Product: Laptop Sleeve"
    graph = app.state.orchestrator._graph
    query = "Tìm laptop sleeve khoảng 2.000 INR"

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            first = (await post_shopping_turn(client, query, "budget")).json()
            assert first["clarification"]["field"] == "max_price" and first["clarification"]["questions_asked"] == 1
            draft = await saved_request(graph, "budget")
            assert draft.fields.max_price is None and draft.fields.product_type == "laptop sleeve"
            second = (await post_shopping_turn(client, "chưa biết", "budget")).json()
            assert "Giá đúng bằng" in second["clarification"]["question"]
            wait = (await post_shopping_turn(client, "chưa biết", "budget")).json()
            assert wait["clarification"]["mode"] == "waiting_for_input" and wait["clarification"]["questions_this_turn"] == 0
            dense.assert_not_awaited()
            result = (await post_shopping_turn(client, answer, "budget")).json()
            assert result["status"] == "SUCCESS", result
            assert [item["product_id"] for item in result["products"]] == expected_ids
            assert f"discounted_price {operator} :max_price" in str(dense.await_args.args[1])
            ready = await saved_request(graph, "budget")
            assert ready.request_id == draft.request_id and ready.questions_asked == 2
            assert ready.fields.max_price.amount == 2000 and ready.fields.max_price.operator == operator
            assert ready.evidence["max_price"].text == answer
            assert ready.evidence["max_price"].amount_source.text == query

    asyncio.run(run())


def test_second_question_can_switch_from_product_type_to_budget(baseline_app):
    app, _, dense, _ = baseline_app
    dense.return_value = ([], 0.0, 0.0, 0)
    graph = app.state.orchestrator._graph

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            initial = (await post_shopping_turn(client, "Tìm phụ kiện dưới 3.000 INR", "accessories")).json()
            assert initial["clarification"]["field"] == "product_type"
            first = await saved_request(graph, "accessories")
            followup = "laptop sleeve khoảng 2.000 INR"
            second = (await post_shopping_turn(client, followup, "accessories")).json()
            assert second["clarification"]["field"] == "max_price" and second["clarification"]["questions_asked"] == 2
            draft = await saved_request(graph, "accessories")
            assert draft.request_id == first.request_id and draft.fields.product_type == "laptop sleeve"
            waiting = (await post_shopping_turn(client, "chưa biết", "accessories")).json()
            assert waiting["clarification"]["mode"] == "waiting_for_input" and waiting["clarification"]["questions_this_turn"] == 0
            result = (await post_shopping_turn(client, "dưới", "accessories")).json()
            assert result["status"] == "SUCCESS" and [item["product_id"] for item in result["products"]] == ["sleeve"]
            ready = await saved_request(graph, "accessories")
            assert ready.request_id == first.request_id and ready.questions_asked == 2
            assert ready.fields.max_price.amount == 2000 and ready.fields.max_price.operator == "<"
            assert ready.evidence["max_price"].amount_source.text == followup

    asyncio.run(run())
