"""Offline checks for the historical API and Telegram catalog audits."""

import asyncio
from contextlib import asynccontextmanager
from decimal import Decimal
import json
import os
from pathlib import Path
import runpy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("script", [
    "review_phase18_6_results.py", "audit_phase18_7_results.py", "freeze_phase18_6.py",
])
def test_importing_audit_scripts_does_not_change_postgres_settings(script, monkeypatch):
    monkeypatch.setenv("PGCONNECT_TIMEOUT", "17")
    monkeypatch.setenv("PGOPTIONS", "-c application_name=fixture")

    runpy.run_path(str(ROOT / "scripts" / script))

    assert os.getenv("PGCONNECT_TIMEOUT") == "17"
    assert os.getenv("PGOPTIONS") == "-c application_name=fixture"


@pytest.fixture
def catalog_case():
    product = {
        "product_id": "shoe",
        "product_name": "Running shoes",
        "category": "Footwear",
        "brand": None,
        "discounted_price": 1999.0,
        "rating": 4.5,
        "product_url": "https://example.com/shoe",
        "image": "https://example.com/photo",
        "available_evidence": [{"evidence_id": "shoe-E1", "text": "Mesh upper"}],
        "strengths": [{"claim": "Catalog lists: Mesh upper", "evidence_ids": ["shoe-E1"]}],
    }
    catalog = {
        "shoe": {
            **product,
            "discounted_price": Decimal("1999.00"),
            "rating": Decimal("4.50"),
            "product_url": " https://example.com/shoe ",
            "image": '["https://:443/broken", "https://example.com/photo"]',
        },
    }
    observations = [
        {"stage": "startup", "monotonic": 1.0},
        {"stage": "native_http", "method": "GET", "monotonic": 2.0, "request_id": "req"},
        {"stage": "native_http", "method": "POST", "request_id": "req"},
        {"stage": "native_http", "method": "POST", "request_id": "req"},
        {
            "stage": "query_understanding", "request_id": "req", "elapsed_ms": 5.0,
            "result": {
                "query": "Running shoes under 2000 INR",
                "output": {"hard_constraints": {
                    "category": "Footwear", "brand": None, "min_price": None, "max_price": 2000, "min_rating": None,
                }},
            },
        },
        {"stage": "reranking", "request_id": "req", "result": {"products": [product]}},
    ]
    return product, catalog, observations


def _write_records(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_api_audit_preserves_report_and_handles_an_empty_warm_window(tmp_path, monkeypatch, catalog_case):
    from scripts import review_phase18_6_results as script

    product, catalog, observations = catalog_case
    monkeypatch.setattr(script, "OUT", tmp_path)
    loader = AsyncMock(side_effect=lambda ids: {key: catalog[key] for key in ids})
    monkeypatch.setattr(script, "read_audit_catalog", loader)
    _write_records(tmp_path / "api_test_results/live_api_02.jsonl", [{
        "case": {"id": "E01"}, "wall_ms": 15.0,
        "body": {"request_id": "req", "status": "SUCCESS", "products": [product], "usage": {"total_tokens": 10}},
    }])
    _write_records(tmp_path / "api_test_results/server_02/observations.jsonl", observations)
    _write_records(tmp_path / "api_test_results/server_02/telemetry/gateway.jsonl", [
        {"event": "attempt", "usage": {"total_tokens": 5, "input_tokens": 3, "output_tokens": 2}},
    ] * 2)
    report_path = tmp_path / "performance_results/review_02.json"
    report_path.parent.mkdir()
    asyncio.run(script.main())

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["checks"] == [{
        "case": "E01", "status": "SUCCESS", "inference_calls": 2, "at_most_two_calls": True,
        "public_usage_matches_reported_counts": True, "two_calls": True, "order": True,
        "metadata": True, "owned_exact_quotes": True, "mandatory_filters": True, "presentation_urls": True,
    }]
    assert report["counts"]["selected_claims"] == 1
    assert report["successful_http_wall"] == {"n": 1, "p50_ms": 15.0, "p95_ms": 15.0}
    assert report["warm_successful_http_wall"] == {"n": 0, "p50_ms": None, "p95_ms": None}
    with pytest.raises(FileExistsError):
        asyncio.run(script.main())


def test_telegram_audit_rejects_a_product_on_the_strict_price_boundary(tmp_path, monkeypatch, catalog_case):
    from scripts import audit_phase18_7_results as script

    product, catalog, observations = catalog_case
    monkeypatch.chdir(tmp_path)
    loader = AsyncMock(side_effect=lambda ids: {key: catalog[key] for key in ids})
    monkeypatch.setattr(script, "read_audit_catalog", loader)
    _write_records(tmp_path / "data/interim/phase18_7/integration_results/backend_01/observations.jsonl", observations)
    review = tmp_path / "review.json"
    product["discounted_price"] = 2000.0
    catalog["shoe"]["discounted_price"] = Decimal("2000.00")
    review.write_text(json.dumps({"results": [{
        "case": "TG03", "request_id": "req", "status": "SUCCESS", "products": [product],
        "cards_preserve_formatter_output": True, "citation_quotes_valid": True, "inference_calls": 2,
    }]}), encoding="utf-8")
    output = tmp_path / "audit.json"
    with pytest.raises(SystemExit) as error:
        asyncio.run(script.main(SimpleNamespace(review=review, out=output)))

    assert error.value.code == 1
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["results"][0]["checks"] == {
        "metadata": True, "constraints": False, "presentation_urls": True,
        "order": True, "formatter_fidelity": True, "citations": True, "two_inference_calls": True,
    }
    assert report["all_checks_pass"] is False


def test_catalog_query_is_read_only_and_disposes_connection_on_failure(monkeypatch):
    from shopassist.db import connection as db
    from shopassist.evaluation.catalog_audit import read_audit_catalog

    connection = SimpleNamespace(execute=AsyncMock(side_effect=[None, RuntimeError("fixture query failed")]), close=AsyncMock())
    @asynccontextmanager
    async def lease():
        try:
            yield connection
        finally:
            await connection.close()

    engine = SimpleNamespace(connect=Mock(side_effect=lease), dispose=AsyncMock())
    monkeypatch.setattr(db, "get_async_engine", Mock(return_value=engine))

    with pytest.raises(RuntimeError, match="fixture query failed"):
        asyncio.run(read_audit_catalog(["z", "a", "z"]))

    transaction_call, query_call = connection.execute.await_args_list
    assert str(transaction_call.args[0]) == "SET TRANSACTION READ ONLY"
    assert "product_id = ANY(:ids)" in str(query_call.args[0])
    assert query_call.args[1] == {"ids": ["a", "z"]}
    connection.close.assert_awaited_once()
    engine.dispose.assert_awaited_once()


def test_audit_connection_can_finish_closing_if_the_caller_is_cancelled(monkeypatch):
    from shopassist.db import connection as db

    async def run():
        started = asyncio.Event()
        release = asyncio.Event()
        closed = asyncio.Event()

        class Connection:
            execute = AsyncMock()

            async def __aenter__(self):
                return self

            def __await__(self):
                return self.__aenter__().__await__()

            async def __aexit__(self, exc_type, exc, traceback):
                await asyncio.shield(self.close())

            async def close(self):
                started.set()
                await release.wait()
                closed.set()

        engine = SimpleNamespace(connect=Mock(return_value=Connection()), dispose=AsyncMock())
        monkeypatch.setattr(db, "get_async_engine", Mock(return_value=engine))

        async def audit():
            async with db.read_only_connection():
                pass

        task = asyncio.create_task(audit())
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        release.set()
        assert await asyncio.wait_for(closed.wait(), timeout=1)
        engine.dispose.assert_awaited_once()

    asyncio.run(run())


def test_telegram_audit_without_successful_cases_exits_nonzero(tmp_path, monkeypatch):
    from scripts import audit_phase18_7_results as script

    monkeypatch.chdir(tmp_path)
    _write_records(tmp_path / "data/interim/phase18_7/integration_results/backend_01/observations.jsonl", [])
    review = tmp_path / "review.json"
    review.write_text(json.dumps({"results": [{"status": "NO_RESULTS"}]}), encoding="utf-8")
    output = tmp_path / "audit.json"
    with pytest.raises(SystemExit) as error:
        asyncio.run(script.main(SimpleNamespace(review=review, out=output)))

    assert error.value.code == 1
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["results"] == []
    assert report["all_checks_pass"] is False
