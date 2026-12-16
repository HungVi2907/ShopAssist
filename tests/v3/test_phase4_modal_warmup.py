"""Modal warm-up retries transient cold-start responses."""

from __future__ import annotations

import asyncio

import httpx

from shopassist.llm_gateway.adapters.modal_vllm import ModalVllmAdapter


def test_warm_up_retries_redirect_then_succeeds(monkeypatch):
    calls = []

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr("shopassist.llm_gateway.adapters.modal_vllm.asyncio.sleep", no_wait)

    async def respond(request):
        calls.append(request.url.path)
        if len(calls) == 1:
            return httpx.Response(303, headers={"Location": "/queued"})
        return httpx.Response(200, json={"data": [{"id": "Qwen/Qwen2.5-7B-Instruct"}]})

    adapter = ModalVllmAdapter(lambda: "test-key", transport=httpx.MockTransport(respond))
    try:
        assert asyncio.run(adapter.warm_up("https://example.modal.run/v1", timeout_s=3)) is True
        assert calls == ["/v1/models", "/v1/models"]
    finally:
        asyncio.run(adapter.aclose())


def test_warm_up_does_not_retry_permanent_auth_error(monkeypatch):
    calls = []

    async def respond(_request):
        calls.append(1)
        return httpx.Response(401)

    adapter = ModalVllmAdapter(lambda: "test-key", transport=httpx.MockTransport(respond))
    try:
        assert asyncio.run(adapter.warm_up("https://example.modal.run/v1", timeout_s=3)) is False
        assert len(calls) == 1
    finally:
        asyncio.run(adapter.aclose())
