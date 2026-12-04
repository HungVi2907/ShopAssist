"""Exercise catalog-derived questions and filtering through the recommendation API."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unicodedata import normalize
from unittest.mock import AsyncMock

import httpx
import pytest
import yaml

from shopassist.api.services.catalog_audience import AudiencePolicy, CatalogAudience
from shopassist.llm.shopping_turn import CatalogFields, CatalogQuestion
from shopassist.llm_gateway.schemas import GatewayUsage
from shopassist.reranking import MappingProductTextProvider
from shopassist.retrieval.tfidf import SearchResult
from v2_support import case, orchestration, post_shopping_turn, saved_request


def audience_policy():
    return AudiencePolicy.model_validate(yaml.safe_load(Path("config/catalog_audience.yaml").read_text(encoding="utf-8")))


def test_choices_depend_on_config_and_catalog_not_product_ids():
    policy = audience_policy().model_copy(update={"categories": {"Watches"}, "max_choices": 3})
    facets = CatalogAudience(policy, [
        ("random-a", "Watches", [{"key": "Ideal For", "value": "Women"}]),
        ("random-b", "Watches", [{"key": "Ideal For", "value": "Men, Boys"}]),
        ("random-c", "Footwear", [{"key": "Ideal For", "value": "Men"}]),
    ])
    assert facets.product_ids("Watches", "men") == {"random-b"}
    assert facets.product_ids("Watches", "women") == {"random-a"}
    assert not facets.supported("Footwear")
    assert set(facets.option_labels("Watches", "vi")) == {"nam", "nữ", "bé trai"}
    assert facets.product_hint("watch") == "watch"


def attach_catalog_gateways(baseline_app, proposals, generated):
    app, _, dense, _ = baseline_app
    dense.return_value = ([], 0.0, 0.0, 0)
    orchestrator = app.state.orchestrator
    audience = {
        "puma-a": "Men", "puma-z": "Men", "puma-boundary": "Men",
        "nike-women": "Women", "nike-men": "Men",
    }
    orchestrator.catalog_audience = CatalogAudience(audience_policy(), [
        (pid, "Footwear", [{"key": "Ideal For", "value": value}]) for pid, value in audience.items()
    ])

    async def generate_question(request):
        assert json.loads(request.user_prompt)["field"] == "audience"
        return SimpleNamespace(payload=CatalogQuestion(question=generated))

    question_gateway = SimpleNamespace(complete=AsyncMock(side_effect=generate_question))
    orchestrator.catalog_question_gateway = question_gateway
    fields_gateway = SimpleNamespace(complete=AsyncMock(side_effect=[
        SimpleNamespace(payload=proposal, usage=GatewayUsage()) for proposal in proposals
    ]))
    orchestrator.catalog_fields_gateway = fields_gateway
    return orchestrator, question_gateway.complete, fields_gateway.complete, audience


def test_first_budget_keeps_audience_and_full_query_reads_the_same_price(baseline_app):
    app, *_ = baseline_app
    orchestrator, _, _, audience = attach_catalog_gateways(baseline_app, [
        CatalogFields(product="giày", audience=None, budget=None),
        CatalogFields(product=None, audience="men", budget=None),
        CatalogFields(product="giày", audience="men", budget="giá dưới 1600 INR"),
    ], "Bạn dự định mua sản phẩm này cho ai?")

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            asked = await post_shopping_turn(client, normalize("NFD", "tôi muốn mua giày"), "footwear")
            assert asked.json()["clarification"]["field"] == "audience"
            answer = await post_shopping_turn(client, "cho nam", "footwear")
            assert answer.json()["status"] == "SUCCESS", answer.json()
            before = await saved_request(orchestrator._graph, "footwear")
            assert before.fields.max_price is None

            price = "giá dưới 1600 INR"
            followup = await post_shopping_turn(client, normalize("NFD", price), "footwear")
            after = await saved_request(orchestrator._graph, "footwear")
            assert after.request_id == before.request_id and after.fields.audience == "men"
            assert after.evidence["audience"] == before.evidence["audience"]

            standalone = await post_shopping_turn(client, normalize("NFD", f"giày nam {price}"), "standalone")
            for response in (followup, standalone):
                body = response.json()
                assert body["status"] == "SUCCESS", body
                assert body["metadata"]["applied_constraints"]["audience"] == "men"
                assert [p["product_id"] for p in body["products"]] == ["nike-men"]
                assert all(audience[p["product_id"]] == "Men" and p["discounted_price"] < 1600 for p in body["products"])

    asyncio.run(run())


@pytest.mark.parametrize("answer, expected_audience", [("Nam nhé, dưới 2.000 thôi", "men"), ("Mình thấy ai cũng được hết", None)])
def test_audience_answer_keeps_product_and_applies_filters(baseline_app, answer, expected_audience):
    app, _, dense, _ = baseline_app
    wording = "Bạn dự định mua sản phẩm này cho ai?" if expected_audience else "What is your budget?"
    orchestrator, generate_question, extract_fields, audience = attach_catalog_gateways(baseline_app, [
        CatalogFields(product="giày", audience=None, budget=None),
        CatalogFields(product=None, audience=expected_audience or "any", budget="under 2 VND" if expected_audience else None),
    ], wording)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            first = (await post_shopping_turn(client, "Tôi muốn mua giày", "chat")).json()
            assert first["clarification"]["field"] == "audience", first
            assert "nam" in first["clarification"]["question"] and "nữ" in first["clarification"]["question"]
            labels = orchestrator.catalog_audience.option_labels("Footwear", "vi")
            expected_question = (
                f"{wording} (nam, nữ hay loại nào cũng được)" if expected_audience
                else orchestrator.catalog_audience.fallback_question(labels, "vi", 0)
            )
            assert first["clarification"]["question"] == expected_question
            draft = await saved_request(orchestrator._graph, "chat")
            dense.assert_not_awaited()
            found = (await post_shopping_turn(client, answer, "chat")).json()
            assert found["status"] == "SUCCESS", found
            assert found["products"]
            saved = await saved_request(orchestrator._graph, "chat")
            assert saved.request_id == draft.request_id
            assert saved.pending_question is None
            assert saved.fields.audience == expected_audience
            params = dense.await_args.args[-1]
            if expected_audience:
                assert found["metadata"]["applied_constraints"]["audience"] == expected_audience
                assert all(audience[p["product_id"]] == "Men" and p["discounted_price"] < 2000 for p in found["products"])
                assert set(params["audience_product_ids"]) == {pid for pid, value in audience.items() if value == "Men"}
                assert params["max_price"] == 2000 and saved.fields.max_price.operator == "<"
            else:
                assert saved.skipped_fields == ["audience"]
                assert "audience_product_ids" not in params
            generate_question.assert_awaited_once()
            assert [call.args[0].user_prompt for call in extract_fields.await_args_list] == ["Tôi muốn mua giày", answer]

    asyncio.run(run())


def test_short_audience_reply_keeps_valid_products_when_a_candidate_title_is_ambiguous(baseline_app):
    app, _, _, lexical_search = baseline_app
    orchestrator, _, extract_fields, audience = attach_catalog_gateways(baseline_app, [
        CatalogFields(product="giày", audience=None, budget=None),
        CatalogFields(product=None, audience="women", budget=None),
    ], "Bạn mua cho ai?")
    rows = [
        SearchResult(1, "uncertain", "Everyday Collection", "Footwear", None, 500, 1.0),
        SearchResult(2, "canvas", "Canvas Shoes", "Footwear", None, 800, 0.8),
    ]
    lexical_search.return_value = rows + lexical_search.return_value
    specs = [{"key": "Ideal For", "value": "Women"}]
    catalog_rows = [(row.product_id, row.category, specs) for row in rows]
    catalog_rows.extend(
        (pid, "Footwear", [{"key": "Ideal For", "value": value}]) for pid, value in audience.items()
    )
    orchestrator.catalog_audience = CatalogAudience(audience_policy(), catalog_rows)
    texts = orchestrator.reranking_service.text_provider.texts
    orchestrator.reranking_service.text_provider = MappingProductTextProvider({
        **texts,
        **{row.product_id: f"Product: {row.product_name} | Specifications: Ideal For: Women" for row in rows},
    })

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            first = (await post_shopping_turn(client, "Tôi muốn mua giày", "chat")).json()
            assert first["clarification"]["field"] == "audience"
            result = (await post_shopping_turn(client, "nữ", "chat")).json()
            assert result["status"] == "SUCCESS", result
            assert result["metadata"]["applied_constraints"]["audience"] == "women"
            assert {p["product_id"] for p in result["products"]} == {"canvas", "nike-women"}
            assert extract_fields.await_args.args[0].user_prompt == "nữ"

    asyncio.run(run())


def test_unverified_reply_stays_pending_and_does_not_apply_model_value(baseline_app):
    app, _, dense, _ = baseline_app
    orchestrator, generate_question, extract_fields, _ = attach_catalog_gateways(baseline_app, [
        CatalogFields(product="giày", audience="men", budget=None),
        CatalogFields(product=None, audience=None, budget=None),
        CatalogFields(product=None, audience="men", budget=None),
        CatalogFields(product=None, audience="men", budget=None),
    ], "Bạn mua cho ai?")

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            first = (await post_shopping_turn(client, "Tôi muốn mua giày", "chat")).json()
            assert first["clarification"]["field"] == "audience"
            draft = await saved_request(orchestrator._graph, "chat")
            second = (await post_shopping_turn(client, "Nam nhé", "chat")).json()
            assert second["clarification"]["questions_asked"] == 2
            assert second["clarification"]["question"] != first["clarification"]["question"]
            waiting = (await post_shopping_turn(client, "Không phải nam", "chat")).json()
            assert waiting["clarification"]["mode"] == "waiting_for_input"
            dense.assert_not_awaited()
            saved = await saved_request(orchestrator._graph, "chat")
            assert saved.request_id == draft.request_id and saved.fields.audience is None
            resumed = (await post_shopping_turn(client, "Mình mua cho nam", "chat")).json()
            assert resumed["status"] == "SUCCESS", resumed
            saved = await saved_request(orchestrator._graph, "chat")
            assert saved.evidence["audience"].text == "nam"
            assert generate_question.await_count == 2 and extract_fields.await_count == 4

    asyncio.run(run())


def test_new_product_during_audience_question_starts_a_fresh_request(baseline_app):
    app, _, dense, _ = baseline_app
    orchestrator, generate_question, extract_fields, _ = attach_catalog_gateways(baseline_app, [
        CatalogFields(product="giày", audience=None, budget=None),
        CatalogFields(product=None, audience=None, budget="dưới 2.000 INR"),
        CatalogFields(product="laptop sleeve", audience=None, budget="under 1000 INR"),
    ], "Bạn mua cho ai?")

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            first = (await post_shopping_turn(client, "Tôi muốn mua giày", "chat")).json()
            assert first["clarification"]["field"] == "audience"
            second = (await post_shopping_turn(client, "dưới 2.000 INR", "chat")).json()
            assert second["clarification"]["field"] == "audience"
            draft = await saved_request(orchestrator._graph, "chat")
            assert draft.fields.max_price.amount == 2000
            replacement = (await post_shopping_turn(client, "laptop sleeve under 1000 INR", "chat")).json()
            assert replacement["status"] == "SUCCESS", replacement
            assert replacement["products"][0]["product_id"] == "sleeve"
            assert "audience" not in replacement["metadata"]["applied_constraints"]
            saved = await saved_request(orchestrator._graph, "chat")
            assert saved.request_id != draft.request_id and saved.fields.max_price.amount == 1000
            assert saved.pending_question is None
            assert extract_fields.await_count == 3 and generate_question.await_count == 2
            assert "audience_product_ids" not in dense.await_args.args[-1]

    asyncio.run(run())
