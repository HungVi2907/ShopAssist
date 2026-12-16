"""Modal-hosted vLLM OpenAI-compatible Gateway adapter."""
from __future__ import annotations

import asyncio

import httpx

from shopassist.llm_gateway.adapters.chat_completion import ChatCompletionAdapter


class ModalVllmAdapter(ChatCompletionAdapter):
    """Single-dispatch adapter for Modal-hosted vLLM (/v1/chat/completions)."""

    kind = "modal_vllm"

    async def warm_up(self, endpoint: str, *, timeout_s: float = 180.0) -> bool:
        """Poll GET /models until a cold-started Modal container is ready."""
        if self._closed or timeout_s <= 0:
            return False
        key = self._credential()
        if not key or not key.strip():
            return False
        headers = {"Authorization": f"Bearer {key}"}
        deadline = asyncio.get_running_loop().time() + timeout_s
        url = endpoint.rstrip("/") + "/models"
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return False
            try:
                response = await asyncio.wait_for(
                    self._client.get(url, headers=headers, timeout=min(10.0, remaining)),
                    timeout=remaining,
                )
                if response.status_code == 200:
                    return True
                # Modal may return a temporary redirect while its container starts.
                # Retry redirects, rate limits, and server errors within the caller's
                # warm-up budget; fail fast for permanent client/auth errors.
                if response.status_code not in {301, 302, 303, 307, 308, 429} and response.status_code < 500:
                    return False
            except (asyncio.TimeoutError, httpx.TransportError):
                pass
            except Exception:
                return False
            await asyncio.sleep(min(1.0, max(0.0, deadline - asyncio.get_running_loop().time())))
