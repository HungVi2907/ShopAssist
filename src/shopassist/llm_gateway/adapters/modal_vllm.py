"""Modal-hosted vLLM OpenAI-compatible Gateway adapter."""
from __future__ import annotations

import asyncio

import httpx

from shopassist.llm_gateway.adapters.chat_completion import ChatCompletionAdapter


class ModalVllmAdapter(ChatCompletionAdapter):
    """Single-dispatch adapter for Modal-hosted vLLM (/v1/chat/completions)."""

    kind = "modal_vllm"

    async def warm_up(self, endpoint: str, *, timeout_s: float = 180.0) -> bool:
        """Send GET /models to wake a cold-started Modal container."""
        if self._closed or timeout_s <= 0:
            return False
        key = self._credential()
        if not key or not key.strip():
            return False
        headers = {"Authorization": f"Bearer {key}"}
        try:
            response = await asyncio.wait_for(
                self._client.get(
                    endpoint.rstrip("/") + "/models",
                    headers=headers,
                    timeout=timeout_s,
                ),
                timeout=timeout_s,
            )
            return response.status_code == 200
        except Exception:
            return False
