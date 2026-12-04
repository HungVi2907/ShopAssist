"""Exercise the same budget update through the shopping API for every catalog category."""

import asyncio
from unicodedata import normalize

import httpx
import pytest

from shopassist.retrieval.tfidf import SearchResult
from v2_support import BaselineCase, orchestration, post_shopping_turn, saved_request


DOMAINS = [
    ("car mat", "Automotive"),
    ("reusable diaper", "Baby Care"),
    ("backpack", "Bags, Wallets & Belts"),
    ("lens hood", "Cameras & Accessories"),
    ("keyboard", "Computers"),
    ("running shoes", "Footwear"),
    ("pet bed", "Furniture"),
    ("showpiece", "Home Decor & Festive Needs"),
    ("window curtain", "Home Furnishing"),
    ("shower", "Home Improvement"),
    ("pressure cooker", "Kitchen & Dining"),
    ("charging cable", "Mobiles & Accessories"),
    ("pencil box", "Pens & Stationery"),
    ("dumbbell", "Sports & Fitness"),
    ("screwdriver", "Tools & Hardware"),
    ("analog watch", "Watches"),
]


@pytest.fixture
def case(domain):
    product, _ = domain
    return BaselineCase(product, product, None, 0)


@pytest.fixture
def catalog(domain):
    product, category = domain
    rows = [
        SearchResult(1, "at-limit", product, category, None, 700, 1.0),
        SearchResult(2, "under-limit", product, category, None, 699, 0.5),
    ]
    return rows, {row.product_id: f"Product: {row.product_name}" for row in rows}


@pytest.mark.parametrize("domain", DOMAINS, ids=[category for _, category in DOMAINS])
def test_budget_only_turn_adds_then_revises_ceiling_in_every_category(baseline_app, domain):
    product, category = domain
    app, *_ = baseline_app
    graph = app.state.orchestrator._graph

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            async def post(message):
                response = await post_shopping_turn(client, message, "budget")
                assert response.status_code == 200
                return response.json()

            initial = await post(product)
            assert initial["status"] == "SUCCESS", initial
            before = await saved_request(graph, "budget")

            for amount in ("700 INR", "₹700", "INR 700", "700 rupees", "700 INR."):
                ambiguous = await post(amount)
                assert ambiguous["status"] == "CLARIFICATION_REQUIRED", ambiguous
                assert "under" in ambiguous["overview"]
                assert amount.rstrip(".") in ambiguous["overview"]
                assert await saved_request(graph, "budget") == before

            budget_message = normalize("NFD", "giá dưới 700 INR")
            below = await post(budget_message)
            assert below["status"] == "SUCCESS", below
            assert [item["product_id"] for item in below["products"]] == ["under-limit"]
            assert below["metadata"]["applied_constraints"]["category"] == category
            after = await saved_request(graph, "budget")
            assert after.request_id == before.request_id
            assert after.fields.model_dump(exclude={"max_price"}) == before.fields.model_dump(exclude={"max_price"})
            assert after.fields.max_price.amount == 700 and after.fields.max_price.operator == "<"
            assert after.evidence["max_price"].text == budget_message

            inclusive = await post("price at most 700 INR")
            assert inclusive["status"] == "SUCCESS", inclusive
            assert {item["product_id"] for item in inclusive["products"]} == {"at-limit", "under-limit"}
            after = await saved_request(graph, "budget")
            assert after.request_id == before.request_id and after.fields.max_price.operator == "<="

    asyncio.run(run())


@pytest.mark.parametrize("domain", [("keyboard", "Computers")])
@pytest.mark.parametrize("lower, upper", [
    ("at least 700 INR", "under 700 INR"),
    ("over 700 INR", "at most 700 INR"),
])
def test_budget_followup_keeps_active_price_when_equal_limits_conflict(baseline_app, domain, lower, upper):
    app, *_ = baseline_app
    graph = app.state.orchestrator._graph

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            result = await post_shopping_turn(client, f"keyboard {lower}", "price-conflict")
            assert result.json()["status"] in {"SUCCESS", "NO_RESULTS"}, result.json()
            before = await saved_request(graph, "price-conflict")
            assert before.fields.min_price.amount == 700 and before.fields.max_price is None

            followup = await post_shopping_turn(client, upper, "price-conflict")
            assert followup.json()["status"] in {"CLARIFICATION_REQUIRED", "INVALID_INPUT"}, followup.json()
            assert await saved_request(graph, "price-conflict") == before

    asyncio.run(run())


@pytest.mark.parametrize("domain", [("keyboard", "Computers")])
def test_budget_followup_retains_mandatory_compatibility_check(baseline_app, domain):
    app, *_ = baseline_app

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            initial = await post_shopping_turn(client, "keyboard compatible with Windows under 699 INR", "compatibility")
            assert initial.json()["status"] == "NO_RESULTS", initial.json()
            updated = await post_shopping_turn(client, "at most 700 INR", "compatibility")
            body = updated.json()
            assert "independent verification" in body["overview"], body
            assert body["products"] == []

    asyncio.run(run())


@pytest.mark.parametrize("domain", [("keyboard", "Computers")])
def test_standalone_query_accepts_decomposed_vietnamese_budget(baseline_app, domain):
    app, *_ = baseline_app

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await post_shopping_turn(client, normalize("NFD", "keyboard giá dưới 700 INR"), "standalone")
            body = response.json()
            assert response.status_code == 200 and body["status"] == "SUCCESS", body
            assert [item["product_id"] for item in body["products"]] == ["under-limit"]
            request = await saved_request(app.state.orchestrator._graph, "standalone")
            assert request.fields.semantic_query == "keyboard"
            assert request.fields.max_price.amount == 700 and request.fields.max_price.operator == "<"

    asyncio.run(run())
