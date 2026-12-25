from __future__ import annotations

import asyncio
from types import SimpleNamespace

from shopassist.advice.orchestrator import AdvisoryOrchestrator
from shopassist.advice.schemas import ComparisonClaim, GroundedComparisonOutput, TurnUnderstandingOutput


PRODUCTS = [
    {"product_id": "keyboard-a", "product_name": "Keyboard A", "category": "Computers", "sub_domain": "keyboard", "position": 1},
    {"product_id": "keyboard-b", "product_name": "Keyboard B", "category": "Computers", "sub_domain": "keyboard", "position": 2},
]
FACTS = [
    {"product_id": "keyboard-a", "fact_id": "a-noise", "fact_key": "noise_level", "value": 35, "unit": "dB",
     "source_kind": "catalog_record", "source_ref": "catalog"},
    {"product_id": "keyboard-b", "fact_id": "b-noise", "fact_key": "noise_level", "value": 40, "unit": "dB",
     "source_kind": "catalog_record", "source_ref": "catalog"},
]


class Connection:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None


class Engine:
    def connect(self):
        return Connection()


class Store:
    def __init__(self, criteria=None):
        self.criteria = criteria or {}
        self.saved = []

    async def replay_or_conflict(self, *_args):
        return None

    async def load_context(self, *_args):
        return PRODUCTS, self.criteria, []

    async def save_turn(self, *_args):
        values = _args
        result = {"reply_text": values[4], "outcome": values[5], "pending_field": values[6],
                  "citations": values[10], "criteria": values[9]}
        self.saved.append(result)
        return result


class CompareTasks:
    def __init__(self, budget=None):
        self.budget = budget
        self.generated = None
        self.telemetry = []

    async def understand(self, *_args):
        criteria = []
        if self.budget:
            criteria = [{"criterion_key": "budget", "value": self.budget, "source_quote": "Keep it under 1,500 INR"}]
        return TurnUnderstandingOutput(intent="compare", extracted_criteria=criteria, requested_fact_keys=["noise_level"])

    async def generate_comparison(self, message, products, matrix, findings, conflicts, rubrics, criteria):
        self.generated = {"message": message, "products": products, "matrix": matrix,
                          "findings": findings, "criteria": criteria}
        return GroundedComparisonOutput(
            outcome="answered", reply_text="Keyboard A has a lower listed noise level than Keyboard B.",
            claims=[ComparisonClaim(claim_ref="noise", statement="A has a lower listed noise level than B.",
                                    product_ids=["keyboard-a", "keyboard-b"], fact_ids=["a-noise", "b-noise"])],
        )


def test_orchestrator_runs_grounded_multi_product_comparison_and_saves_both_citations(monkeypatch):
    import shopassist.advice.orchestrator as module

    async def knowledge(_conn, products, requested_keys=None):
        assert [product["product_id"] for product in products] == ["keyboard-a", "keyboard-b"]
        return FACTS, []

    monkeypatch.setattr(module, "load_product_knowledge", knowledge)
    store = Store()
    tasks = CompareTasks()
    result = asyncio.run(AdvisoryOrchestrator(Engine(), store, tasks).answer(
        "session", "owner", "request-1", "Which is quieter for a quiet office?"))
    assert result["outcome"] == "answered"
    assert "lower listed noise level" in result["reply_text"]
    assert {citation["fact"] for citation in result["citations"]} == {"a-noise", "b-noise"}
    assert len(tasks.generated["matrix"]) > 0
    assert store.saved[0]["citations"] == result["citations"]


def test_orchestrator_applies_budget_update_and_keeps_it_in_session_criteria(monkeypatch):
    import shopassist.advice.orchestrator as module

    async def knowledge(_conn, _products, requested_keys=None):
        return FACTS + [
            {"product_id": "keyboard-a", "fact_id": "a-price", "fact_key": "discounted_price", "value": 1200,
             "unit": "INR", "source_kind": "catalog_record", "source_ref": "catalog"},
            {"product_id": "keyboard-b", "fact_id": "b-price", "fact_key": "discounted_price", "value": 1800,
             "unit": "INR", "source_kind": "catalog_record", "source_ref": "catalog"},
        ], []

    monkeypatch.setattr(module, "load_product_knowledge", knowledge)
    store = Store({"use_case": "quiet office"})
    tasks = CompareTasks("under 1,500 INR")
    result = asyncio.run(AdvisoryOrchestrator(Engine(), store, tasks).answer(
        "session", "owner", "request-2", "Keep it under 1,500 INR"))
    assert tasks.generated["criteria"] == {"use_case": "quiet office", "budget": "under 1,500 INR"}
    budget = [finding for finding in tasks.generated["findings"] if finding["check"] == "budget"]
    assert [finding["status"] for finding in budget] == ["within_budget", "over_budget"]
    assert store.saved[0]["criteria"] == tasks.generated["criteria"]
    assert result["outcome"] == "answered"


def test_orchestrator_rejects_invalid_mixed_category_session_without_llm(monkeypatch):
    import shopassist.advice.orchestrator as module

    async def knowledge(*_args, **_kwargs):
        raise AssertionError("invalid persisted session must be rejected before knowledge loading")

    monkeypatch.setattr(module, "load_product_knowledge", knowledge)

    class InvalidStore(Store):
        async def load_context(self, *_args):
            return [PRODUCTS[0], {**PRODUCTS[1], "category": "Watches"}], {}, []

    tasks = CompareTasks()
    try:
        asyncio.run(AdvisoryOrchestrator(Engine(), InvalidStore(), tasks).answer(
            "session", "owner", "request-3", "compare"))
    except ValueError as exc:
        assert "same category" in str(exc)
    else:
        raise AssertionError("cross-category comparison must be rejected")


def test_orchestrator_renders_partial_watch_evidence_when_model_abstains(monkeypatch):
    import shopassist.advice.orchestrator as module

    watches = [
        {"product_id":"watch-a","product_name":"Watch A","category":"Watches","sub_domain":"analog_watch","position":1},
        {"product_id":"watch-b","product_name":"Watch B","category":"Watches","sub_domain":"analog_watch","position":2},
    ]
    facts = [
        {"product_id":"watch-a","fact_id":"depth-a","fact_key":"water_resistance_depth","value":30,"unit":"m","source_kind":"catalog_record","source_ref":"catalog"},
        {"product_id":"watch-b","fact_id":"depth-b","fact_key":"water_resistance_depth","value":100,"unit":"m","source_kind":"catalog_record","source_ref":"catalog"},
        {"product_id":"watch-a","fact_id":"strap-a","fact_key":"strap_material","value":"Metal Strap","unit":None,"source_kind":"catalog_record","source_ref":"catalog"},
        {"product_id":"watch-b","fact_id":"strap-b","fact_key":"strap_material","value":"Stainless Steel Strap","unit":None,"source_kind":"catalog_record","source_ref":"catalog"},
    ]

    async def knowledge(_conn, _products, requested_keys=None):
        return facts, []

    monkeypatch.setattr(module, "load_product_knowledge", knowledge)

    class WatchTasks(CompareTasks):
        async def understand(self, *_args):
            return TurnUnderstandingOutput(
                intent="compare", requested_fact_keys=["water_resistance_depth", "strap_material"]
            )

        async def generate_comparison(self, *_args):
            return GroundedComparisonOutput(
                outcome="insufficient_evidence", reply_text="I cannot compare these watches.",
                missing_evidence_notes=["rainy commute suitability"],
            )

    class WatchStore(Store):
        async def load_context(self, *_args):
            return watches, {}, []

    result = asyncio.run(AdvisoryOrchestrator(Engine(), WatchStore(), WatchTasks()).answer(
        "session", "owner", "watch-comparison", "Compare for rainy daily commuting."))
    assert result["outcome"] == "insufficient_evidence"
    assert "30 m" in result["reply_text"] and "100 m" in result["reply_text"]
    assert "Metal Strap" in result["reply_text"] and "Stainless Steel Strap" in result["reply_text"]
    assert {citation["fact"] for citation in result["citations"]} == {"depth-a", "depth-b", "strap-a", "strap-b"}

