from __future__ import annotations

import asyncio
import json
from uuid import uuid4

import pytest

from shopassist.advice.llm_tasks import LLMTasks
from shopassist.advice.fallback import deterministic_comparison_fallback, requested_comparison_fact_keys
from shopassist.advice.prechecks import run_prechecks
from shopassist.advice.schemas import ComparisonClaim, GroundedComparisonOutput
from shopassist.advice.verifier import (
    InvalidGrounding, effective_comparison_outcome, verify_comparison_output,
)


def _facts():
    return [
        {"product_id": "keyboard-a", "fact_id": "a-noise", "fact_key": "noise_level", "value": 35, "unit": "dB",
         "source_kind": "catalog_record", "source_ref": "catalog"},
        {"product_id": "keyboard-b", "fact_id": "b-noise", "fact_key": "noise_level", "value": 40, "unit": "dB",
         "source_kind": "catalog_record", "source_ref": "catalog"},
        {"product_id": "keyboard-a", "fact_id": "a-price", "fact_key": "discounted_price", "value": 1200, "unit": "INR",
         "source_kind": "catalog_record", "source_ref": "catalog"},
        {"product_id": "keyboard-b", "fact_id": "b-price", "fact_key": "discounted_price", "value": 1800, "unit": "INR",
         "source_kind": "catalog_record", "source_ref": "catalog"},
        {"product_id": "keyboard-a", "fact_id": "a-color", "fact_key": "color", "value": "red", "unit": None,
         "source_kind": "catalog_record", "source_ref": "catalog"},
        {"product_id": "watch-a", "fact_id": "foreign", "fact_key": "color", "value": "red", "unit": None,
         "source_kind": "catalog_record", "source_ref": "other"},
    ]


def _products():
    return [
        {"product_id": "keyboard-a", "product_name": "Keyboard A", "category": "Computers", "sub_domain": "keyboard", "position": 1},
        {"product_id": "keyboard-b", "product_name": "Keyboard B", "category": "Computers", "sub_domain": "keyboard", "position": 2},
    ]


def test_comparison_matrix_aligns_each_fact_key_and_flags_per_product_gaps():
    checks = run_prechecks(_products(), _facts(), [], {"budget": "under 1,500 INR"})
    matrix = {row["fact_key"]: row for row in checks["comparison_matrix"]}
    assert matrix["noise_level"]["comparable"] is True
    assert [cell["value"] for cell in matrix["noise_level"]["products"]] == [35, 40]
    assert [cell["status"] for cell in matrix["noise_level"]["products"]] == ["available", "available"]
    assert [cell["status"] for cell in matrix["discounted_price"]["products"]] == ["available", "available"]
    assert [item["status"] for item in checks["findings"] if item["check"] == "budget"] == ["within_budget", "over_budget"]
    assert checks["findings"][1]["fact_ids"] == ["b-price"]
    assert matrix["color"]["products"][1]["status"] == "missing"


def test_comparison_matrix_limits_rows_to_requested_facts_and_budget():
    checks = run_prechecks(
        _products(), _facts(), [], {"budget": "under 1,500 INR"}, requested_keys=["noise_level"]
    )
    assert {row["fact_key"] for row in checks["comparison_matrix"]} == {"noise_level", "discounted_price"}


def test_comparison_matrix_normalizes_known_units_and_marks_unknown_unit_mismatch():
    products = _products()
    facts = [
        {"product_id": "keyboard-a", "fact_id": "a-size", "fact_key": "case_length", "value": 2, "unit": "cm",
         "source_kind": "catalog_record", "source_ref": "catalog"},
        {"product_id": "keyboard-b", "fact_id": "b-size", "fact_key": "case_length", "value": 25, "unit": "mm",
         "source_kind": "catalog_record", "source_ref": "catalog"},
        {"product_id": "keyboard-a", "fact_id": "a-odd", "fact_key": "switch_profile", "value": "low", "unit": "profile-x",
         "source_kind": "catalog_record", "source_ref": "catalog"},
        {"product_id": "keyboard-b", "fact_id": "b-odd", "fact_key": "switch_profile", "value": "low", "unit": "profile-y",
         "source_kind": "catalog_record", "source_ref": "catalog"},
    ]
    matrix = {row["fact_key"]: row for row in run_prechecks(products, facts, [], {})["comparison_matrix"]}
    assert matrix["case_length"]["unit"] == "mm"
    assert [cell["normalized_value"] for cell in matrix["case_length"]["products"]] == ["20", "25"]
    assert matrix["switch_profile"]["comparable"] is False
    assert matrix["switch_profile"]["status"] == "unit_mismatch"


def test_comparison_matrix_marks_conflicting_product_values_in_row_status():
    products = _products()
    facts = [
        {"product_id": "keyboard-a", "fact_id": "a-noise-1", "fact_key": "noise_level", "value": 35,
         "unit": "dB", "source_kind": "catalog_record", "source_ref": "catalog"},
        {"product_id": "keyboard-a", "fact_id": "a-noise-2", "fact_key": "noise_level", "value": 38,
         "unit": "dB", "source_kind": "manufacturer_doc", "source_ref": "datasheet"},
        {"product_id": "keyboard-b", "fact_id": "b-noise", "fact_key": "noise_level", "value": 40,
         "unit": "dB", "source_kind": "catalog_record", "source_ref": "catalog"},
    ]
    row = run_prechecks(products, facts, [], {})["comparison_matrix"][0]
    assert row["status"] == "conflicting"
    assert [cell["status"] for cell in row["products"]] == ["conflict", "available"]


def test_comparison_fallback_shows_each_products_evidence_and_marks_missing_value():
    products = _products()
    facts = _facts()
    checks = run_prechecks(products, facts, [], {}, requested_keys=["noise_level"])
    reply, outcome, citations = deterministic_comparison_fallback(
        products, checks["comparison_matrix"], checks["findings"], checks["conflicts"],
        "Which is quieter for a quiet office?",
    )
    assert "Keyboard A" in reply and "35 dB" in reply
    assert "Keyboard B" in reply and "40 dB" in reply
    assert outcome == "answered"
    assert {citation["fact"] for citation in citations} == {"a-noise", "b-noise"}


def test_comparison_fallback_does_not_infer_a_winner_from_missing_noise_evidence():
    products = _products()
    facts = [fact for fact in _facts() if fact["fact_key"] != "noise_level"]
    checks = run_prechecks(products, facts, [], {}, requested_keys=["noise_level"])
    reply, outcome, citations = deterministic_comparison_fallback(
        products, checks["comparison_matrix"], checks["findings"], checks["conflicts"],
        "Which is quieter for a quiet office?",
    )
    assert outcome == "insufficient_evidence"
    assert "cannot determine quietness fairly" in reply
    assert citations == []


def test_rainy_commute_fallback_does_not_infer_suitability_from_demographic_ideal_for():
    products = [
        {**product, "category": "Watches", "sub_domain": "analog_watch"} for product in _products()
    ]
    facts = [
        {"product_id":"keyboard-a","fact_id":"depth-a","fact_key":"water_resistance_depth","value":30,"unit":"m","source_kind":"catalog_record","source_ref":"catalog"},
        {"product_id":"keyboard-b","fact_id":"depth-b","fact_key":"water_resistance_depth","value":100,"unit":"m","source_kind":"catalog_record","source_ref":"catalog"},
        {"product_id":"keyboard-a","fact_id":"ideal-a","fact_key":"ideal_for","value":"Boys, Men","unit":None,"source_kind":"catalog_record","source_ref":"catalog"},
        {"product_id":"keyboard-b","fact_id":"ideal-b","fact_key":"ideal_for","value":"Boys, Men","unit":None,"source_kind":"catalog_record","source_ref":"catalog"},
    ]
    keys = requested_comparison_fact_keys("Compare these for rainy daily commuting.")
    checks = run_prechecks(products, facts, [], {}, requested_keys=keys)
    reply, outcome, _ = deterministic_comparison_fallback(
        products, checks["comparison_matrix"], checks["findings"], checks["conflicts"],
        "Compare these for rainy daily commuting.",
    )
    assert outcome == "insufficient_evidence"
    assert "30 m" in reply and "100 m" in reply
    assert "do not establish suitability" in reply


def test_comparison_rubrics_are_scoped_to_selected_products_and_relevant_facts():
    products = _products()
    rubrics = [
        {"rubric_id": "quiet", "category": "Computers", "sub_domain": "keyboard", "rubric_kind": "interpretation_rule",
         "rubric_key": "noise", "definition": {"fact_keys": ["noise_level"]}},
        {"rubric_id": "water", "category": "Watches", "sub_domain": "general", "rubric_kind": "tradeoff_pair",
         "rubric_key": "rain", "definition": {"fact_keys": ["water_resistance_depth"]}},
    ]
    checks = run_prechecks(products, _facts(), rubrics, {})
    assert len(checks["rubrics"]) == 1
    assert checks["rubrics"][0]["rubric_id"] == "quiet"
    assert checks["rubrics"][0]["applies_to_product_ids"] == ["keyboard-a", "keyboard-b"]


def test_comparison_verifier_requires_citations_covering_each_compared_product():
    products = _products()
    facts = _facts()[:2]
    output = GroundedComparisonOutput(
        outcome="answered", reply_text="Keyboard A is quieter than Keyboard B.",
        claims=[ComparisonClaim(claim_ref="quiet", statement="A is quieter than B.",
                                product_ids=["keyboard-a", "keyboard-b"], fact_ids=["a-noise", "b-noise"])],
    )
    assert verify_comparison_output(output, products, facts, [], []) == [
        {"claim": "quiet", "fact": "a-noise", "rubric": None},
        {"claim": "quiet", "fact": "b-noise", "rubric": None},
    ]
    undercited = output.model_copy(update={"claims": [ComparisonClaim(
        claim_ref="quiet", statement="A is quieter than B.", product_ids=["keyboard-a", "keyboard-b"], fact_ids=["a-noise"]
    )]})
    with pytest.raises(InvalidGrounding, match="each compared product"):
        verify_comparison_output(undercited, products, facts, [], [])


def test_comparison_verifier_rejects_fact_from_unselected_product_and_requires_conflict_notes():
    products = _products()
    facts = _facts()
    foreign = GroundedComparisonOutput(
        outcome="answered", reply_text="Color comparison.",
        claims=[ComparisonClaim(claim_ref="color", statement="Color is red.", product_ids=["keyboard-a"], fact_ids=["foreign"])],
    )
    with pytest.raises(InvalidGrounding, match="outside the selected products"):
        verify_comparison_output(foreign, products, facts, [], [])

    conflict = [{"product_id": "keyboard-a", "fact_key": "noise_level", "values": []}]
    with pytest.raises(InvalidGrounding, match="conflict"):
        verify_comparison_output(
            GroundedComparisonOutput(outcome="answered", reply_text="noise", claims=[
                ComparisonClaim(claim_ref="noise", statement="Noise data.", product_ids=["keyboard-a"], fact_ids=["a-noise"])
            ]), products, facts, [], conflict,
        )


def test_effective_outcome_corrects_model_abstention_for_complete_cited_comparison():
    output = GroundedComparisonOutput(
        outcome="insufficient_evidence", reply_text="Noise levels are 35 and 40 dB.",
        claims=[ComparisonClaim(claim_ref="noise", statement="A is 35 dB and B is 40 dB.",
                                product_ids=["keyboard-a", "keyboard-b"],
                                fact_ids=["a-noise", "b-noise"])],
    )
    assert effective_comparison_outcome(output, _products(), []) == "answered"
    with_missing = output.model_copy(update={"missing_evidence_notes": ["battery life"]})
    assert effective_comparison_outcome(with_missing, _products(), []) == "insufficient_evidence"
    assert effective_comparison_outcome(output, _products(), [{"product_id": "keyboard-a"}]) == "insufficient_evidence"


def test_comparison_claim_requires_a_product_scope_and_one_or_more_citations():
    with pytest.raises(Exception):
        ComparisonClaim(claim_ref="x", statement="claim", product_ids=[], fact_ids=[], rubric_ids=[])


def test_comparison_schema_is_registered_and_modal_profile_is_eligible():
    from pathlib import Path

    from shopassist.advice.schemas import advisory_schema_bindings
    from shopassist.llm_gateway.config import GatewaySettings
    from shopassist.llm_gateway.registry import ProviderRegistry
    from shopassist.llm_gateway.schemas import TaskType

    config = Path(__file__).resolve().parents[2] / "config" / "llm_gateway_modal.yaml"
    registry = ProviderRegistry(GatewaySettings(enabled=True, runtime="standard", config_path=config), advisory_schema_bindings())
    assert registry.profile_schema_id(TaskType.RECOMMENDATION_GENERATION, "comparison") == "advisory.grounded-comparison.v1"
    assert registry.ineligibility("grounded_comparison", TaskType.RECOMMENDATION_GENERATION, "comparison") is None


def test_llm_tasks_generate_comparison_uses_matrix_and_comparison_schema():
    captured = {}

    async def stub(schema_id, system, user):
        captured.update(schema_id=schema_id, system=system, user=json.loads(user))
        return {"outcome": "insufficient_evidence", "reply_text": "Insufficient shared noise facts.", "claims": [],
                "missing_evidence_notes": ["noise_level"]}

    products = _products()
    matrix = run_prechecks(products, _facts(), [], {})["comparison_matrix"]
    result = asyncio.run(LLMTasks(None, stub=stub).generate_comparison(
        "Which is better for a quiet office?", products, matrix, [], [], [], {}))
    assert result.outcome == "insufficient_evidence"
    assert captured["schema_id"] == "advisory.grounded-comparison.v1"
    assert captured["user"]["products"] == products
    assert captured["user"]["comparison_matrix"] == matrix
    assert "Do not declare an overall winner" in captured["system"]
    assert "A budget limit does not erase a product's available comparison facts" in captured["system"]
    assert "Use outcome answered when the requested comparison is supported by available matrix cells" in captured["system"]
    assert "if none applies, leave rubric_ids empty" in captured["system"]


def test_llm_tasks_routes_comparison_through_its_configured_gateway_profile():
    class Gateway:
        def __init__(self):
            self.request = None

        async def complete(self, request):
            self.request = request
            payload = GroundedComparisonOutput(
                outcome="insufficient_evidence", reply_text="Insufficient shared evidence.", claims=[]
            )
            return type("Response", (), {
                "payload": payload,
                "model": "test-model",
                "provider": "modal_vllm",
                "attempts": (),
                "usage": type("Usage", (), {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2})(),
            })()

    gateway = Gateway()
    products = _products()
    matrix = run_prechecks(products, _facts(), [], {})["comparison_matrix"]
    asyncio.run(LLMTasks(gateway).generate_comparison("compare", products, matrix, [], [], [], {}))
    assert gateway.request.profile == "comparison"
    assert gateway.request.schema_id == "advisory.grounded-comparison.v1"
