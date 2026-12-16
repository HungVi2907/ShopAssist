"""Phase 0 foundation tests for ShopAssist V3 FastAPI app and LLM contracts."""

from __future__ import annotations

from fastapi.testclient import TestClient

from shopassist.advice.schemas import (
    AdviceClaim,
    GroundedAdviceOutput,
    TurnUnderstandingOutput,
    v3_schema_bindings,
)
from shopassist.api.main import create_app


def test_v3_health_live_endpoint() -> None:
    app = create_app()
    client = TestClient(app)
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}


def test_v3_schema_bindings_and_json_schema() -> None:
    bindings = v3_schema_bindings()
    assert set(bindings) == {
        "v3.turn-understanding.v1", "v3.grounded-advice.v1", "v3.grounded-comparison.v1"
    }

    turn = TurnUnderstandingOutput(
        intent="compatibility",
        requested_fact_keys=["compatible_models"],
        clarification_needed=True,
        pending_field="exact_laptop_model",
        clarification_question="What is your exact Lenovo laptop model?",
    )
    assert turn.intent == "compatibility"

    advice = GroundedAdviceOutput(
        outcome="answered",
        reply_text="Compatible with Lenovo IdeaPad Y430a.",
        claims=[
            AdviceClaim(
                claim_ref="c1",
                statement="Designed For includes Lenovo IdeaPad Y430a.",
                fact_id="11111111-1111-1111-1111-111111111111",
            )
        ],
    )
    assert advice.claims[0].fact_id is not None
    assert "properties" in TurnUnderstandingOutput.model_json_schema()
    assert "properties" in GroundedAdviceOutput.model_json_schema()
