# Phase 18.7 implementation report

2026-11-27, Asia/Saigon. Starting `main`: `cd33b68`, equal to `origin/main` after fetch. Reviewed README/current status, Phase 18 handover, Phase 18.6 implementation/API/handover reports, Phase 16 Telegram documentation and the actual bot/API/tests.

The actual backend, model digest, database and Telegram token have been verified. **All 16 planned Telegram cases executed; the operator confirmed all three running-shoe cards, INR prices and links on their device.** Post-reset English and inclusive-budget requests also succeeded. Six requests including a repeat returned recommendations; speaker/pad false clarifications remain quality failures. The supervised prototype is experimentally accepted with these limitations. The operator authorized a single-private-chat allowlist. A nonce identifies that chat in memory; raw chat IDs and credentials are excluded from artifacts.

## Corrections

| File | Demonstrated change |
|---|---|
| `bot/config.py`, `bot/application.py` | Optional strict `BOT_ALLOWED_CHAT_IDS`, applied before every command/message/typing/backend operation. Explicit `[]` denies all; omitted preserves legacy private-chat mode. Group commands are now also rejected by the common gate. Only a positively identified operator chat is used by the supervised launcher. |
| `bot/config.py`, `bot/main.py` | Token excluded from model string/repr fields; validation hides input values. Startup errors log exception types rather than raw details. No real token is written to reports or commands. |
| `bot/handlers/commands.py` | Escape personal display name before HTML. Reset logs no private chat ID. |
| `bot/formatters/products.py` | Escape URL attributes and citation strings; preserve fractional catalog prices instead of rounding them to integer INR. Give `VALIDATION_FAILURE` a clear product-verification stop message. Do not expose arbitrary backend 422/internal error details. |
| `bot/formatters/products.py`, `bot/handlers/messages.py` | Long cards convert complete HTML to plain text before chunking, preserving content/links and avoiding split tags/entities. Conservative UTF-16 unit budgets handle non-BMP Unicode. Bad HTML falls back to readable plain text. Photo delivery failure retains existing text fallback without repeating backend inference. |
| `bot/clients/recommendation.py` | Generate a safe request UUID in `X-Request-ID` for API/Gateway correlation; no backend retry. Reject non-finite/nonpositive prices, invalid ratings, non-INR product payloads and duplicate IDs before card display. A degraded/non-200 health response now raises the documented readiness error. Owned loopback clients ignore environment proxies and redirects. |
| `bot/session.py`, handler logs | Opaque `tg_<uuid>` session IDs replace IDs containing private chat numbers. Stable per-chat mapping, isolation, lock release and reset remain; no conversational reformulation is added. Existing session tests now assert the opaque representation with the same behavioral guarantees. |
| `bot/application.py` | Content-free error handler prevents raw update/exception details in default application error logging; polling can continue after a failed update. |
| `.env.example` | Documents optional chat restriction with a synthetic example. No actual `.env` change or production activation. |

Q1S/R3 prompts, model, inference options, internal schema fingerprints, retrieval/reranking algorithms, public schemas and historical evidence are unchanged. The bot remains presentation plus an HTTP API client; it performs no direct inference or database query. Existing Windows event-loop setup is reused.

## Verification

The selected network-guarded offline suite passed **791 tests with one existing unawaited AsyncMock warning**. It extends the unchanged Phase 18.6 runner with `tests/test_phase18_7.py`, including operator gating, HTML/price fidelity, long Unicode/plain fallback, degraded health, invalid backend catalog metadata, exception-detail privacy, delivery-failure recovery and arbitrary operator queries through the actual supervised harness gate. Earlier 787/790-test passes are preserved. Tests use synthetic credentials, mocked transports and existing guarded fixtures, not live Telegram/database/model downloads.

Read-only resource audit reconfirmed 8,405 catalog/database records, complete BGE 384D embeddings, PostgreSQL 17.11/pgvector 0.8.2 and the frozen native model digest. Telegram `getMe` authenticated `@ShopAssistProject_bot`; webhook configuration is empty. No other local bot polling process was found before setup. This does not by itself prove the absence of a remote poller; bootstrap also refuses an unsuccessful/conflicting update probe.

Fresh 24-hour experimental route evidence was generated with the existing normal loader workflow for the 22 catalog-derived fingerprints. Production YAML and the checked-in native template remain disabled/pending. Backend liveness/readiness passed and an actual catalog-backed API smoke returned `SUCCESS` with three products and exactly two native inference POSTs.

The supervised launcher instruments original handlers/API calls/formatters and real Telegram acknowledgements. It accepts only the approved private chat, rejects historical updates through a cutoff, and does not fabricate user updates. After a reproduced workflow defect, arbitrary queries in that authorized chat are accepted; test labels do not restrict bot functionality. The welcome's personal display name is not retained in message artifacts. Telegram server acknowledgements and operator-confirmed device display are recorded separately. Both polling applications recorded owned-client cleanup; the actual backend shut down and port 8000 stopped listening. Operator-managed Ollama remained running on 11434. Windows PTY wrappers returned exit code 1 after Ctrl+C and observed graceful application cleanup.

Phase-specific scripts are `audit_phase18_7.py` (read-only readiness), `validate_phase18_7_telegram.py` (real supervised polling), `review_phase18_7.py` (request/attempt/delivery correlation), `audit_phase18_7_results.py` (read-only authoritative metadata/filters), `diagnose_phase18_7_queries.py` (stored-output replay, zero inference), and `finalize_phase18_7.py` (assertions, aggregates, privacy scan and SHA-256 inventory). Reports/runbook and current README/status/handover were updated. New artifacts stay under `data/interim/phase18_7`; exact changed/new file hashes are in `experiment_manifests/`. Earlier historical evidence is untouched.

## Failed setup and recovery

The first nonce probe found no identification message and started no polling. After operator binding, `/start` and `/help` received actual Telegram acknowledgements. The initial harness also restricted message text to exact checklist strings. The operator reported a shopping message receiving no reply, and no corresponding shopping API call was present. The exact dropped payload was not retained, so that specific report is not attributed conclusively to one cause; the exact-string gate was independently reproducible and inappropriate for a usable prototype.

The gate was removed while retaining the private-chat allowlist and historical-update cutoff. Polling was stopped cleanly, its owned API client closed, and the operator resent the nonce to rebind without writing a private ID to disk. A functional offline regression now verifies arbitrary authorized queries pass while other chats/old updates remain blocked. Real shopping then succeeded, including photo cards and operator-confirmed display. Extra greetings received safe clarification instead of disappearing. All setup/restart evidence is preserved. Personal welcome text accidentally captured for a repeated start was removed from that current-session evaluation file; acknowledgement/timing records remain, and future repeated welcomes are omitted automatically.

See [Telegram results](telegram_integration_report.md), [acceptance decisions](experimental_acceptance_report.md) and [operator runbook](operator_runbook.md). Overall Phase 18 remains `IMPLEMENTED_PENDING_BACKUP_VALIDATION`; no commit or push is authorized.
