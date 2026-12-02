"""Exercise contextual shopping updates through the native Gateway and API."""

import asyncio
import json
import os
from pathlib import Path
from unicodedata import normalize

import httpx
import pytest

from ollama_support import DIGEST, MODEL, envelope, native_config
from shopassist.llm_gateway.config import GatewaySettings
from shopassist.llm_gateway.native_runtime import build_native_gateway, verify_native_gateway
from shopassist.recommendation.local import selection_schema
from shopassist.retrieval.tfidf import SearchResult
from test_v2_single_turn_baseline import (
    SPORTS_REQUEST, STRICT_BUDGET_CASE, baseline_app, catalog, post_shopping_turn, saved_request,
)


@pytest.fixture
def orchestration():
    return "langgraph"


@pytest.fixture
def case():
    return STRICT_BUDGET_CASE


def proposal(action, *updates):
    return {
        "action": action,
        "updates": [{"field": field, "value": value, "evidence": evidence} for field, value, evidence in updates],
    }


INITIAL = proposal("new_request", ("use_case", "sports", "đồ thể thao"))
SHOES = proposal("supplement", ("product_type", "shoes", "giày"), ("audience", "men", "nam"),
                 ("use_case", "sports", "đồ thể thao"))
REVISION = "tăng lên 3.000 INR"
EXPLICIT = "đổi ngân sách thành tối đa 3.500 INR"
NEW_TOPIC = "Thôi, tìm tai nghe"


def wire_gateway(baseline, gateway):
    app, _, dense, lexical = baseline
    orchestrator = app.state.orchestrator
    orchestrator.shopping_turn_gateway = gateway
    orchestrator.query_engine.gateway = gateway
    orchestrator.recommendation_service.local_generator.gateway = gateway
    lexical.return_value = [row for row in lexical.return_value if row.product_id == "puma-z"]
    shoes = dense.return_value

    def dense_rows(_count, _query, params, _dense_params):
        return shoes if params.get("category") == "Footwear" else ([], 0.0, 0.0, 0)

    dense.side_effect = dense_rows
    return app, orchestrator._graph


@pytest.mark.parametrize("headphones_in_catalog", [False, True])
def test_native_shopping_turn_proposals_are_verified_before_checkpoint_update(
    tmp_path, baseline_app, catalog, headphones_in_catalog,
):
    payloads = {
        SPORTS_REQUEST: INITIAL,
        "giày nam": SHOES,
        REVISION: proposal("revise", ("max_price", "3000", "3.000 INR")),
        EXPLICIT: proposal("revise", ("max_price", "3500", "tối đa 3.500 INR")),
        "tăng lên 4.000 INR": proposal("revise", ("max_price", "9000", "4.000 INR")),
        "tăng lên 5.000 INR": proposal("revise", ("max_price", "5000", "3.000 INR")),
        "tăng lên 6.000 INR": {"action": "overwrite", "updates": []},
        NEW_TOPIC: proposal("new_request", ("product_type", "tai nghe", "tai nghe")),
    }
    calls = []

    def transport(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODEL, "digest": DIGEST}]})
        assert request.url.path == "/api/chat"
        body = json.loads(request.content)
        properties = body["format"]["properties"]
        if "action" in properties:
            user_input = json.loads(body["messages"][1]["content"])
            message = user_input["message"]
            calls.append(("shopping_turn", user_input))
            if message == "tăng lên 7.000 INR":
                raise httpx.ReadTimeout("simulated timeout", request=request)
            return httpx.Response(200, json=envelope(payloads[message]))
        if "product" in properties:
            calls.append(("query", body["messages"][1]["content"]))
            return httpx.Response(200, json=envelope({
                "product": "earphones", "brand": "null", "budget": None, "rating": None, "preferences": [],
            }))
        calls.append(("recommendation", None))
        return httpx.Response(200, json=envelope({key: [1] for key in properties}))

    async def run():
        schemas = [selection_schema({"shoe": [None] * 5}), selection_schema({"headphones": [None] * 4})]
        settings = native_config(tmp_path, schemas=schemas, shopping_turn=True)
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as provider:
            gateway = build_native_gateway(settings, client=provider)
            health_time = 0.0
            gateway.health.clock = lambda: health_time
            try:
                assert await verify_native_gateway(gateway)
                app, graph = wire_gateway(baseline_app, gateway)
                if headphones_in_catalog:
                    category = "Mobiles & Accessories"
                    audio = [
                        SearchResult(1, "case", "Case for Wireless Headphones", category, "Example", 299, 1.0),
                        SearchResult(2, "earphones", "Wireless Earphones", category, "Example", 3999, 0.5),
                    ]
                    baseline_app[3].return_value += audio
                    catalog[1].update({item.product_id: f"Product: {item.product_name}" for item in audio})
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                    async def post(query, status):
                        reply = await post_shopping_turn(client, query, "shopping")
                        assert reply.status_code == 200 and reply.json()["status"] == status, reply.json()
                        return reply.json()

                    first = await post(SPORTS_REQUEST, "CLARIFICATION_REQUIRED")
                    assert first["overview"].count("?") == 1
                    draft = await saved_request(graph, "shopping")
                    assert baseline_app[2].await_count == 0

                    await post("giày nam", "SUCCESS")
                    ready = await saved_request(graph, "shopping")
                    assert ready.request_id == draft.request_id and ready.questions_asked == 1
                    assert ready.fields.audience == "men" and ready.evidence["max_price"] == draft.evidence["max_price"]
                    assert calls[1][1]["pending"]["field"] == "product_type"
                    assert calls[1][1]["active"]["max_price"]["amount"] == 2000

                    await post(REVISION, "SUCCESS")
                    revised = await saved_request(graph, "shopping")
                    assert revised.request_id == ready.request_id and revised.questions_asked == 1
                    assert revised.fields.max_price.amount == 3000 and revised.fields.max_price.operator == "<"
                    assert revised.evidence["max_price"].text == REVISION
                    assert revised.evidence["max_price"].operator_source.turn_id == draft.evidence["max_price"].turn_id
                    assert "discounted_price < :max_price" in str(baseline_app[2].await_args.args[1])

                    await post(EXPLICIT, "SUCCESS")
                    revised = await saved_request(graph, "shopping")
                    assert revised.fields.max_price.amount == 3500 and revised.fields.max_price.operator == "<="
                    assert revised.evidence["max_price"].operator_source is None
                    assert "discounted_price <= :max_price" in str(baseline_app[2].await_args.args[1])

                    for message in ("tăng lên 4.000 INR", "tăng lên 5.000 INR", "tăng lên 6.000 INR", "tăng lên 7.000 INR"):
                        await post(message, "INVALID_INPUT")
                        assert calls[-1][1]["message"] == message
                        assert await saved_request(graph, "shopping") == revised
                        health_time += 120.0
                    assert baseline_app[2].await_count == 3

                    changed = await post(NEW_TOPIC, "SUCCESS" if headphones_in_catalog else "NO_RESULTS")
                    if headphones_in_catalog:
                        assert [product["product_id"] for product in changed["products"]] == ["earphones"]
                    replacement = await saved_request(graph, "shopping")
                    assert replacement.request_id != revised.request_id
                    assert replacement.fields.category == "Mobiles & Accessories" and replacement.fields.max_price is None
                    assert replacement.pending_question is None and replacement.questions_asked == 0
                    assert calls[-2 if headphones_in_catalog else -1] == ("query", NEW_TOPIC)
            finally:
                await gateway.aclose()

    asyncio.run(run())


def test_standalone_search_survives_context_errors_in_the_same_session(tmp_path, baseline_app, catalog):
    footwear_query = "running shoes under 2000 INR"
    camera_query = "lens hood under 1500 INR"
    computer_query = "keyboard"
    products = {
        "i want to buy shosse": "shoes",
        "i want to buy shose": "shoes",
        footwear_query: "running shoes",
        camera_query: "lens hood",
        computer_query: "keyboard",
    }
    calls = []

    def transport(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODEL, "digest": DIGEST}]})
        body = json.loads(request.content)
        properties = body["format"]["properties"]
        message = body["messages"][1]["content"]
        if "action" in properties:
            message = json.loads(message)["message"]
            calls.append(("shopping_turn", message))
            if message == computer_query:
                return httpx.Response(200, json=envelope({"action": "unknown", "updates": []}))
            assert message == camera_query
            ungrounded = proposal("supplement", ("product_type", "shoes", "giày"))
            return httpx.Response(200, json=envelope(ungrounded))
        if "product" in properties:
            calls.append(("query", message))
            return httpx.Response(200, json=envelope({
                "product": products[message], "brand": None, "budget": None,
                "rating": None, "preferences": [],
            }))
        return httpx.Response(200, json=envelope({key: [1] for key in properties}))

    async def run():
        settings = native_config(tmp_path, schemas=[selection_schema({"catalog": [None] * 4})], shopping_turn=True)
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as provider:
            gateway = build_native_gateway(settings, client=provider)
            try:
                app, graph = wire_gateway(baseline_app, gateway)
                rows = [
                    SearchResult(1, "lens-hood", "Lens Hood", "Cameras & Accessories", None, 1000, 1.0),
                    SearchResult(2, "keyboard", "Keyboard", "Computers", None, 2900, 0.9),
                ]
                baseline_app[3].return_value += rows
                catalog[1].update({row.product_id: f"Product: {row.product_name}" for row in rows})
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                    async def post(message):
                        response = await post_shopping_turn(client, message, "same-chat")
                        assert response.status_code == 200
                        return response.json()

                    assert (await post("i want to buy shosse"))["status"] == "CLARIFICATION_REQUIRED"
                    assert not (await saved_request(graph, "same-chat")).evidence
                    shoes = await post("i want to buy shose")
                    assert shoes["products"][0]["category"] == "Footwear", shoes
                    assert (await post(footwear_query))["products"]
                    previous = await saved_request(graph, "same-chat")
                    assert previous.fields.max_price.amount == 2000

                    camera = await post(camera_query)
                    assert [item["product_id"] for item in camera["products"]] == ["lens-hood"], camera
                    camera_request = await saved_request(graph, "same-chat")
                    assert camera_request.request_id != previous.request_id
                    assert camera_request.fields.max_price.amount == 1500
                    assert camera_request.fields.max_price.operator == "<"

                    computer = await post(computer_query)
                    assert [item["product_id"] for item in computer["products"]] == ["keyboard"], computer
                    computer_request = await saved_request(graph, "same-chat")
                    assert computer_request.request_id != camera_request.request_id
                    assert computer_request.fields.max_price is None
                    assert calls == [
                        ("query", "i want to buy shosse"),
                        ("query", "i want to buy shose"),
                        ("query", footwear_query),
                        ("shopping_turn", camera_query),
                        ("query", camera_query),
                        ("shopping_turn", computer_query),
                        ("query", computer_query),
                    ]
            finally:
                await gateway.aclose()

    asyncio.run(run())


@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_broad_sports_request_after_search_discards_unverified_proposal(tmp_path, baseline_app, form):
    message = normalize(form, "tôi muốn tìm đồ thể thao")
    answer = normalize(form, "giày nam")

    def transport(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODEL, "digest": DIGEST}]})
        body = json.loads(request.content)
        properties = body["format"]["properties"]
        if "action" in properties:
            latest = json.loads(body["messages"][1]["content"])
            assert latest["message"] == normalize("NFC", latest["message"])
            if latest["pending"] is not None:
                assert latest["message"] == "giày nam"
                return httpx.Response(200, json=envelope(SHOES))
            assert latest["message"] == "tôi muốn tìm đồ thể thao"
            invented = proposal("new_request", ("product_type", "sneakers", "giày"), ("audience", "men", "nam"))
            return httpx.Response(200, json=envelope(invented))
        if "product" in properties:
            return httpx.Response(200, json=envelope({
                "product": "running shoes", "brand": None, "budget": None, "rating": None, "preferences": [],
            }))
        return httpx.Response(200, json=envelope({key: [1] for key in properties}))

    async def run():
        settings = native_config(tmp_path, schemas=[selection_schema({"shoe": [None] * 5})], shopping_turn=True)
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as provider:
            gateway = build_native_gateway(settings, client=provider)
            try:
                assert await verify_native_gateway(gateway)
                app, graph = wire_gateway(baseline_app, gateway)
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                    first = await post_shopping_turn(client, STRICT_BUDGET_CASE.query, "sports")
                    assert first.json()["status"] == "SUCCESS", first.json()
                    previous = await saved_request(graph, "sports")
                    assert previous.fields.max_price.amount == 2000

                    asked = await post_shopping_turn(client, message, "sports")
                    assert asked.json()["status"] == "CLARIFICATION_REQUIRED", asked.json()
                    assert asked.json()["clarification"]["field"] == "product_type"
                    assert asked.json()["clarification"]["questions_asked"] == 1
                    draft = await saved_request(graph, "sports")
                    assert draft.request_id != previous.request_id and draft.fields.use_case == "sports"
                    assert draft.fields.product_type is None and draft.fields.audience is None and draft.fields.max_price is None
                    assert draft.evidence["use_case"].text == message
                    baseline_app[2].assert_awaited_once()

                    found = await post_shopping_turn(client, answer, "sports")
                    assert found.json()["status"] == "SUCCESS", found.json()
                    ready = await saved_request(graph, "sports")
                    assert ready.request_id == draft.request_id and ready.fields.audience == "men"
                    assert ready.evidence["audience"].text == answer
                    assert ":max_price" not in str(baseline_app[2].await_args.args[1])
            finally:
                await gateway.aclose()

    asyncio.run(run())


@pytest.mark.live_api
def test_live_ollama_sporting_goods_resumes_after_clarification_limit(baseline_app, tmp_path):
    config = os.environ.get("SHOPASSIST_V2_LIVE_GATEWAY_CONFIG")
    if not config:
        pytest.skip("Set SHOPASSIST_V2_LIVE_GATEWAY_CONFIG to an experimental configuration with live evidence")

    async def run():
        gateway = build_native_gateway(GatewaySettings(
            _env_file=None, enabled=True, runtime="ollama_experimental", config_path=Path(config).resolve(),
            auto_failover=False, max_attempts_per_task=1, telemetry_dir=tmp_path / "telemetry",
        ))
        try:
            assert await verify_native_gateway(gateway)
            app, graph = wire_gateway(baseline_app, gateway)
            app.state.settings.api_request_timeout_seconds = 90
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                first = await post_shopping_turn(client, SPORTS_REQUEST, "shopping")
                assert first.json()["status"] == "CLARIFICATION_REQUIRED", first.json()
                assert first.json()["overview"].count("?") == 1 and baseline_app[2].await_count == 0
                draft = await saved_request(graph, "shopping")
                second_question = await post_shopping_turn(client, "đồ để tập", "shopping")
                assert second_question.json()["clarification"]["questions_asked"] == 2
                waiting = await post_shopping_turn(client, "đồ để tập", "shopping")
                assert waiting.json()["clarification"] == {
                    "mode": "waiting_for_input", "field": "product_type", "question": None,
                    "questions_asked": 2, "questions_this_turn": 0,
                }
                assert baseline_app[2].await_count == 0
                second = await post_shopping_turn(client, "giày nam", "shopping")
                assert second.json()["status"] == "SUCCESS", second.json()
                assert [product["discounted_price"] for product in second.json()["products"]] == [1999]
                ready = await saved_request(graph, "shopping")
                assert ready.request_id == draft.request_id and ready.questions_asked == 2
                assert ready.fields.max_price.amount == 2000 and ready.fields.max_price.operator == "<"
                assert ready.evidence["max_price"] == draft.evidence["max_price"]

                revision = await post_shopping_turn(client, REVISION, "shopping")
                assert revision.json()["status"] == "SUCCESS", revision.json()
                revised = await saved_request(graph, "shopping")
                assert revised.request_id == ready.request_id
                assert revised.fields.max_price.amount == 3000 and revised.fields.max_price.operator == "<"
                assert revised.evidence["max_price"].operator_source.turn_id == draft.evidence["max_price"].turn_id

                new_topic = await post_shopping_turn(client, NEW_TOPIC, "shopping")
                assert new_topic.json()["status"] == "NO_RESULTS", new_topic.json()
                replacement = await saved_request(graph, "shopping")
                assert replacement.request_id != revised.request_id
                assert replacement.fields.category == "Mobiles & Accessories" and replacement.fields.max_price is None

                equipment = await post_shopping_turn(client, SPORTS_REQUEST, "equipment")
                assert equipment.json()["clarification"]["questions_asked"] == 1
                second_equipment = await post_shopping_turn(client, "dụng cụ tập", "equipment")
                assert second_equipment.json()["clarification"]["questions_asked"] == 2
                equipment_result = await post_shopping_turn(client, "tạ tay", "equipment")
                assert equipment_result.json()["status"] == "NO_RESULTS", equipment_result.json()
                equipment_request = await saved_request(graph, "equipment")
                assert equipment_request.fields.category == "Sports & Fitness"
                assert equipment_request.fields.max_price.amount == 2000 and equipment_request.fields.max_price.operator == "<"
        finally:
            await gateway.aclose()

        events = [json.loads(line) for line in (tmp_path / "telemetry/gateway.jsonl").read_text().splitlines()]
        attempts = [event for event in events if event["event"] == "attempt"]
        assert [event["schema_id"] for event in attempts] == [
            "v2.shopping-turn.v1", "v2.shopping-turn.v1", "phase12.catalog-selection.v2",
            "v2.shopping-turn.v1", "phase12.catalog-selection.v2", "v2.shopping-turn.v1", "phase8.intent.flat.v1",
            "v2.shopping-turn.v1",
        ]
        assert all(event["provider"] == "ollama" and event["outcome"] == "success" for event in attempts)

    asyncio.run(run())
