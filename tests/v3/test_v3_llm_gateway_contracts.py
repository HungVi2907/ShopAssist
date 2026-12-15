"""V3 LLM Gateway contract and schema binding tests."""

from __future__ import annotations

from pathlib import Path
import inspect
from shopassist.advice.schemas import (
    GroundedAdviceOutput,
    TurnUnderstandingOutput,
    v3_schema_bindings,
)
from shopassist.llm_gateway.adapters.ollama import OllamaAdapter
from shopassist.llm_gateway.config import GatewaySettings
from shopassist.llm_gateway.registry import ProviderRegistry
from shopassist.llm_gateway.schemas import GatewayRequest, TaskType


def test_v3_gateway_request_validation() -> None:
    req = GatewayRequest[TurnUnderstandingOutput](
        task=TaskType.QUERY_UNDERSTANDING,
        profile="v3_turn_understanding",
        request_id="req-1",
        task_id="task-1",
        system_prompt="Extract customer criteria.",
        user_prompt="Will this battery work with my Lenovo laptop?",
        schema_id="v3.turn-understanding.v1",
        response_schema=TurnUnderstandingOutput,
    )
    assert req.schema_fingerprint
    assert len(req.schema_fingerprint) == 64


def test_v3_ollama_config_loads_and_binds_schemas() -> None:
    config_path = (
        Path(__file__).resolve().parents[2] / "config" / "llm_gateway_v3_ollama.yaml"
    )
    settings = GatewaySettings(
        enabled=True,
        runtime="ollama_experimental",
        config_path=config_path,
    )
    registry = ProviderRegistry(settings, v3_schema_bindings())
    assert registry.resolve("v3_turn_understanding").model == "qwen2.5:7b"
    assert registry.resolve("v3_grounded_advice").model == "qwen2.5:7b"
    assert GroundedAdviceOutput.model_json_schema()["type"] == "object"


def test_ollama_cold_start_timeout_defaults() -> None:
    settings = GatewaySettings(enabled=True, runtime="ollama_experimental")
    assert settings.ollama_verify_timeout_seconds == 60
    assert inspect.signature(OllamaAdapter.verify_model).parameters["timeout_s"].default == 60
    assert inspect.signature(OllamaAdapter.ensure_identity).parameters["timeout_s"].default == 60

    custom = GatewaySettings(
        enabled=True,
        runtime="ollama_experimental",
        ollama_verify_timeout_seconds=90,
        attempt_timeout_seconds=90,
    )
    assert custom.ollama_verify_timeout_seconds == 90
    assert custom.attempt_timeout_seconds == 90
