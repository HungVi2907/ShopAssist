"""FastAPI Gateway lifecycle tests use local config and inert adapters."""
import asyncio

import pytest
from fastapi import FastAPI

from api_lifespan_support import patch_local_dependencies
from shopassist.api.config import APISettings
from shopassist.api.main import lifespan
from shopassist.llm_gateway.config import GatewaySettings
from shopassist.llm_gateway.schemas import TaskType


@pytest.mark.parametrize("orchestration", ["legacy", "langgraph"])
def test_lifespan_injects_one_gateway_and_closes_owned_adapters_once(tmp_path, monkeypatch, orchestration):
    async def run():
        main, engine, adapters, _ = patch_local_dependencies(monkeypatch, tmp_path)
        app = main.create_app(APISettings(API_ORCHESTRATION=orchestration))
        async with lifespan(app):
            gateway = app.state.gateway
            assert gateway is not None
            assert app.state.query_engine.gateway is gateway
            assert app.state.recommendation_service.gateway is gateway
            assert app.state.orchestrator.query_engine is app.state.query_engine
            assert app.state.orchestrator.recommendation_service is app.state.recommendation_service
            assert (app.state.orchestrator._graph is not None) is (orchestration == "langgraph")
            assert gateway.primary_provider(TaskType.QUERY_UNDERSTANDING) == "gemini"
        assert all(adapter.close_count == 1 for adapter in adapters.values())
        engine.dispose.assert_awaited_once()
        assert gateway.telemetry._closed

    asyncio.run(run())


def test_lifespan_closes_gateway_and_database_if_later_startup_fails(tmp_path, monkeypatch):
    async def run():
        main, engine, adapters, _ = patch_local_dependencies(monkeypatch, tmp_path, fail_dense=True)
        app = main.create_app(APISettings())
        with pytest.raises(RuntimeError, match="synthetic startup failure"):
            async with lifespan(app):
                raise AssertionError("Startup should have failed before lifespan yield")
        assert all(adapter.close_count == 1 for adapter in adapters.values())
        engine.dispose.assert_awaited_once()

    asyncio.run(run())


def test_gateway_disabled_keeps_legacy_injection_and_creates_no_gateway_adapters(tmp_path, monkeypatch):
    async def run():
        main, engine, adapters, _ = patch_local_dependencies(
            monkeypatch, tmp_path, gateway_enabled=False,
        )
        app = main.create_app(APISettings())
        async with lifespan(app):
            assert app.state.gateway is None
            assert app.state.query_engine.gateway is None
            assert app.state.recommendation_service.gateway is None
        assert all(adapter.close_count == 0 for adapter in adapters.values())
        engine.dispose.assert_awaited_once()

    asyncio.run(run())


def test_enabled_gateway_rejects_missing_yaml_before_allocating_database_or_adapters(tmp_path, monkeypatch):
    async def run():
        main, engine, adapters, _ = patch_local_dependencies(monkeypatch, tmp_path)
        invalid_settings = GatewaySettings(
            _env_file=None, enabled=True, config_path=tmp_path / "missing.yaml",
            telemetry_dir=tmp_path / "telemetry",
        )
        monkeypatch.setattr(main, "GatewaySettings", lambda: invalid_settings)
        app = main.create_app(APISettings())
        with pytest.raises(ValueError, match="Invalid or unavailable gateway configuration"):
            async with lifespan(app):
                raise AssertionError("Invalid config must reject startup")
        assert all(adapter.close_count == 0 for adapter in adapters.values())
        engine.dispose.assert_not_awaited()

    asyncio.run(run())
