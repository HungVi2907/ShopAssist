"""Local dependency fakes shared by API lifecycle and checkpoint tests."""

from unittest.mock import AsyncMock, MagicMock

from shopassist.llm_gateway.config import GatewaySettings, ROOT


class InertAdapter:
    def __init__(self):
        self.close_count = 0

    def prepare(self, request, route):
        raise AssertionError("Lifecycle tests must not dispatch providers")

    async def complete_once(self, prepared, *, timeout_s, on_dispatch):
        raise AssertionError("Lifecycle tests must not dispatch providers")

    async def aclose(self):
        self.close_count += 1


def patch_local_dependencies(monkeypatch, tmp_path, *, gateway_enabled=True, fail_dense=False):
    import shopassist.api.main as main

    engine = MagicMock()
    engine.dispose = AsyncMock()
    monkeypatch.setattr(main, "get_async_engine", lambda **kwargs: engine)
    monkeypatch.setattr(main, "ensure_windows_event_loop_policy", lambda: None)
    monkeypatch.setattr(main, "DEFAULT_TFIDF_ARTIFACT_DIR", tmp_path / "missing-tfidf")
    monkeypatch.setattr(main, "PROCESSED_DATA_DIR", tmp_path / "missing-data")

    class Dense:
        def __init__(self):
            if fail_dense:
                raise RuntimeError("synthetic startup failure")

    monkeypatch.setattr(main, "DenseQueryEncoder", Dense)
    monkeypatch.setattr(main, "PreferenceQueryEncoder", lambda **kwargs: object())
    monkeypatch.setattr(main, "PreferenceRepresentationService", lambda **kwargs: object())
    monkeypatch.setattr(main, "HybridRetrievalService", lambda **kwargs: object())
    monkeypatch.setattr(main, "RerankingService", lambda **kwargs: object())
    adapters = {name: InertAdapter() for name in ("gemini", "gemini_recommendation", "groq")}
    gemini_adapter_instances = iter((adapters["gemini"], adapters["gemini_recommendation"]))
    monkeypatch.setattr(main, "GeminiAdapter", lambda credential_provider=None: next(gemini_adapter_instances))
    monkeypatch.setattr(main, "GroqAdapter", lambda credential_provider=None: adapters["groq"])
    gw_settings = GatewaySettings(
        _env_file=None, enabled=gateway_enabled,
        config_path=ROOT / "config" / "llm_gateway.yaml",
        telemetry_dir=tmp_path / "telemetry",
    )
    monkeypatch.setattr(main, "GatewaySettings", lambda: gw_settings)
    return main, engine, adapters, gw_settings
