"""LLM Gateway factory for ShopAssist (Modal-hosted vLLM)."""
from __future__ import annotations

import os
from pathlib import Path
import httpx
from dotenv import load_dotenv

from shopassist.advice.schemas import advisory_schema_bindings
from shopassist.llm_gateway.adapters.modal_vllm import ModalVllmAdapter
from shopassist.llm_gateway.config import GatewaySettings
from shopassist.llm_gateway.gateway import Gateway
from shopassist.llm_gateway.registry import ProviderRegistry
from shopassist.llm_gateway.telemetry import TelemetrySink
from shopassist.llm_gateway.schemas import TaskType


def build_modal_gateway(
    settings: GatewaySettings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    schema_bindings: dict | None = None,
) -> Gateway:
    """Construct a Gateway wired to ModalVllmAdapter and advisory schema bindings."""
    load_dotenv(Path(__file__).resolve().parents[3] / ".env", override=False)
    bindings = schema_bindings if schema_bindings is not None else advisory_schema_bindings()
    registry = ProviderRegistry(settings, bindings)
    adapter = ModalVllmAdapter(
        lambda: os.environ.get("MODAL_VLLM_API_KEY", ""),
        transport=transport,
    )
    return Gateway(
        settings,
        registry,
        {"modal_vllm": adapter},
        telemetry=TelemetrySink(settings),
    )


async def warm_modal_gateway(gateway: Gateway, *, timeout_seconds: float = 180.0) -> bool:
    """Wake the configured model before the API begins accepting requests."""
    route = gateway.registry.primary_route(TaskType.QUERY_UNDERSTANDING)
    if route is None:
        return False
    adapter = gateway.adapters.get(route.provider)
    warm_up = getattr(adapter, "warm_up", None)
    if not callable(warm_up):
        return False
    return await warm_up(route.endpoint, timeout_s=timeout_seconds)
