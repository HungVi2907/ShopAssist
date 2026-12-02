# Clarification audit evidence

The [audit report](../clarification_mechanism_audit.md) links to JSONL records by line number. [The trace index](trace_index.tsv) maps case/step to a line, state change, stage entry and call counts. [cases.py](cases.py) defines every synthetic utterance and controlled reply. [run_audit.py](run_audit.py) runs FastAPI requests and writes the diagnostic traces. Rows with `telegram_replies` contain messages rendered by the bot through a local Bot API transport fixture. All other rows represent an HTTP turn.

## Reproduce

Use Python 3.12 with the repository's dependencies and pytest installed. The workspace's original `.venv` referenced a missing Python 3.10 installation. This run used the existing portable interpreter and dependency directories shown below. With a functioning installed environment, use its `python` and set only `PYTHONPATH=src;.` on PowerShell. Run commands from the repository root. The harness expects the effective configuration to select LangGraph with memory checkpoints, an enabled native Ollama loopback profile, current route evidence, and offline BGE weights plus the local catalog and TF-IDF artifacts.

```powershell
$env:PYTHONPATH = 'src;.;.deps/query-redesign-test-deps;.deps/v2-stage02-deps;.deps/v2-stage08-deps;.deps/phase13-win-venv/Lib/site-packages'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONDONTWRITEBYTECODE = '1'
$python = '.\.deps\python312\python.exe'
& $python docs/audits/clarification/run_audit.py controlled --out docs/audits/clarification/controlled.jsonl
& $python docs/audits/clarification/run_audit.py live --out docs/audits/clarification/live.jsonl
& $python docs/audits/clarification/index_evidence.py
```

Use `--cases C06 C11 C25` for a narrower run and point `--out` to a new file. The full commands overwrite the audit traces. IDs, times and live structured output can vary. With the audit's Windows dependency setup, progress written to stderr by the embedding loader can appear in PowerShell as a `NativeCommandError` when merging streams. Direct invocations and the trace row counts distinguish that wrapper output from a Python exception.

Controlled execution uses the real Gateway, structured schemas, adapter and route checks with the Ollama HTTP transport replaced. The provider health object starts empty for each controlled case and for explicitly independent fault steps, so the cooldown of one injected failure does not mask another. The immediate C18 retry retains cooldown deliberately. A06–A09 inject specific post-QU or downstream statuses and identify them in the trace. Live execution uses the same configured Ollama models, adapter and route bindings. The harness checks that only credential-free loopback Ollama can be contacted. Runtime diagnostic output records synthetic prompts and responses while ordinary gateway telemetry is suppressed in the harness.

Both modes run the real API router, graph, memory checkpointer, source validation, preference representation, BGE embedding, hybrid filters and TF-IDF, reranking and recommendation fallback. The two dense SQL reads are substituted with equivalents on the 8,405-row Parquet artifact and its saved embeddings. Product URL and image enrichment is omitted. PostgreSQL checkpoint tests were executed separately against a disposable local instance. No Telegram account, configured product database, paid API, or real shopper message is used by the harness.

Trace decision records capture state-producing and validation return values, while `nodes` records the actual stage order and timings. `model_dispatches` counts requests at the adapter HTTP boundary and `gateway_calls` also includes requests rejected before dispatch. Each model event includes the synthetic prompt, structured payload or sanitized failure category, and raw provider content when it was received. `embedding` and `dense` contain the underlying call evidence. `checkpoint_after` includes persisted `shopping_request` and the latest replayable completed turn if present. A replay can return an earlier response while the checkpoint remains at a later turn. A flat diagnostic without an unresolved field has no product or question evidence to log for that field.

## Existing tests executed

```powershell
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
& $python -m pytest -q --basetemp=.deps/clarification-audit-pytest -p no:cacheprovider -m 'not live_api and not postgres' tests/test_v2_catalog_clarification.py tests/test_v2_catalog_audience.py tests/test_v2_single_turn_baseline.py tests/test_v2_shopping_turn_gateway.py tests/test_v2_turn_idempotency.py tests/test_v2_telegram.py tests/test_api_session.py tests/test_api_orchestrator.py tests/test_api_integration_mocked.py tests/test_query_understanding.py tests/test_ollama_query_understanding.py tests/test_api_price_adapter.py tests/test_bot_client.py tests/test_bot_formatters.py tests/test_bot_sessions.py tests/test_v2_postgres_checkpoint.py
```

**Configured LangGraph run** returned 238 passes, 1 failure and 10 deselections. The prior collection attempt omitted `.deps/v2-stage02-deps` and could not import `langchain_core` for two modules. The measured failure was `tests/test_api_orchestrator.py::test_deterministic_fallback_flow` at test line 408. It passed the absolute deadline `12345.0`; the running monotonic clock exceeded it at `recommendation_graph.py:182`.

**Legacy rerun** of that one test with `API_ORCHESTRATION=legacy` in the diagnostic process returned 1 pass and an unawaited `AsyncMock` warning.

**PostgreSQL checkpoint and restart** ran the following against a new, disposable local test database. `pg_ctl start` hit a Windows scheduled/sandbox account restricted-token error, so the bundled `postgres.exe` was started directly on loopback. The test process ran 9 passes and 5 deselections, including atomic checkpoint/replay and bot restart. The disposable server was stopped at the end.

```powershell
# Set SHOPASSIST_TEST_POSTGRES_DSN in this process to a dedicated local test database.
& $python -m pytest -q --basetemp=.deps/clarification-audit-pg-pytest -p no:cacheprovider -m postgres tests/test_v2_postgres_checkpoint.py tests/test_v2_telegram.py
```
