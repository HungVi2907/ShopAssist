"""LLM Gateway contract, Modal vLLM adapter, and config binding tests."""

from __future__ import annotations

import json
from pathlib import Path
import httpx
import pytest

from shopassist.advice.gateway import build_modal_gateway
from shopassist.advice.schemas import (
    GroundedAdviceOutput,
    TurnUnderstandingOutput,
    advisory_schema_bindings,
)
from shopassist.llm_gateway.adapters.modal_vllm import ModalVllmAdapter
from shopassist.llm_gateway.config import GatewaySettings
from shopassist.llm_gateway.registry import ProviderRegistry
from shopassist.llm_gateway.schemas import GatewayRequest, GatewayResponse, TaskType


def test_modal_config_loads_and_routes_are_eligible() -> None:
    config_path = (
        Path(__file__).resolve().parents[2] / "config" / "llm_gateway_modal.yaml"
    )
    settings = GatewaySettings(
        enabled=True,
        runtime="standard",
        config_path=config_path,
        auto_failover=False,
        max_attempts_per_task=1,
    )
    registry = ProviderRegistry(settings, advisory_schema_bindings())
    turn_route = registry.resolve("turn_understanding")
    advice_route = registry.resolve("grounded_advice")

    assert turn_route.provider == "modal_vllm"
    assert turn_route.model == "Qwen/Qwen2.5-7B-Instruct"
    assert turn_route.options["context_limit_tokens"] == 16384
    assert registry.ineligibility("turn_understanding", TaskType.QUERY_UNDERSTANDING) is None
    assert registry.ineligibility("grounded_advice", TaskType.RECOMMENDATION_GENERATION) is None


def test_modal_vllm_adapter_prepares_strict_json_schema() -> None:
    config_path = (
        Path(__file__).resolve().parents[2] / "config" / "llm_gateway_modal.yaml"
    )
    settings = GatewaySettings(enabled=True, runtime="standard", config_path=config_path)
    registry = ProviderRegistry(settings, advisory_schema_bindings())
    route = registry.resolve("turn_understanding")

    req = GatewayRequest[TurnUnderstandingOutput](
        task=TaskType.QUERY_UNDERSTANDING,
        profile="default",
        request_id="req-1",
        task_id="task-1",
        system_prompt="Extract customer criteria.",
        user_prompt="Will this battery work with my Lenovo laptop?",
        schema_id="advisory.turn-understanding.v1",
        response_schema=TurnUnderstandingOutput,
    )
    adapter = ModalVllmAdapter(lambda: "test-key")
    prepared = adapter.prepare(req, route)
    payload = json.loads(prepared.body.decode("utf-8"))
    assert payload["model"] == "Qwen/Qwen2.5-7B-Instruct"
    assert payload["response_format"]["type"] == "json_schema"
    assert payload["response_format"]["json_schema"]["strict"] is True


@pytest.mark.asyncio
async def test_modal_gateway_dispatch_and_warmup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MODAL_VLLM_API_KEY", "test-modal-key")
    monkeypatch.setattr("shopassist.advice.gateway.load_dotenv", lambda *args, **kwargs: False)
    config_path = (
        Path(__file__).resolve().parents[2] / "config" / "llm_gateway_modal.yaml"
    )
    settings = GatewaySettings(
        enabled=True,
        runtime="standard",
        config_path=config_path,
        auto_failover=False,
        max_attempts_per_task=1,
        telemetry_enabled=False,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "Qwen/Qwen2.5-7B-Instruct"}]})
        body = json.loads(request.content.decode("utf-8"))
        schema_name = body["response_format"]["json_schema"]["name"]
        if "turn-understanding" in schema_name:
            content = json.dumps(
                {
                    "intent": "compatibility",
                    "extracted_criteria": [],
                    "requested_fact_keys": ["compatible_models"],
                    "clarification_needed": True,
                    "pending_field": "exact_laptop_model",
                    "clarification_question": "What is your exact Lenovo laptop model?",
                    "user_unable_to_answer": False,
                }
            )
        else:
            content = json.dumps(
                {
                    "outcome": "answered",
                    "reply_text": "Compatible with Lenovo IdeaPad Y430a.",
                    "claims": [
                        {
                            "claim_ref": "c1",
                            "statement": "Compatible with Y430a",
                            "fact_id": "f-101",
                            "rubric_id": None,
                        }
                    ],
                    "missing_evidence_notes": [],
                    "conflict_notes": [],
                }
            )
        return httpx.Response(
            200,
            json={
                "model": "Qwen/Qwen2.5-7B-Instruct",
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 40, "total_tokens": 90},
            },
        )

    transport = httpx.MockTransport(handler)
    gateway = build_modal_gateway(settings, transport=transport)
    adapter = gateway.adapters["modal_vllm"]
    assert await adapter.warm_up("https://workspaces2--qwen25-7b-service-qwenserver-serve.us-east.modal.run/v1")

    req1 = GatewayRequest[TurnUnderstandingOutput](
        task=TaskType.QUERY_UNDERSTANDING,
        profile="default",
        request_id="req-1",
        task_id="task-1",
        system_prompt="Understand turn.",
        user_prompt="Will this battery work with my Lenovo laptop?",
        schema_id="advisory.turn-understanding.v1",
        response_schema=TurnUnderstandingOutput,
    )
    res1 = await gateway.complete(req1)
    assert isinstance(res1, GatewayResponse)
    assert res1.provider == "modal_vllm"
    assert res1.payload.pending_field == "exact_laptop_model"

    req2 = GatewayRequest[GroundedAdviceOutput](
        task=TaskType.RECOMMENDATION_GENERATION,
        profile="default",
        request_id="req-2",
        task_id="task-2",
        system_prompt="Advise with citations.",
        user_prompt="My laptop is Lenovo IdeaPad Y430a.",
        schema_id="advisory.grounded-advice.v1",
        response_schema=GroundedAdviceOutput,
    )
    res2 = await gateway.complete(req2)
    await gateway.aclose()
    assert isinstance(res2, GatewayResponse)
    assert res2.payload.outcome == "answered"
    assert res2.payload.claims[0].fact_id == "f-101"
