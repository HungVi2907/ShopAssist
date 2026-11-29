# Phase 18.7 Telegram integration report

2026-11-27, Asia/Saigon. **All 16 planned cases executed through actual Telegram. The supervised prototype is experimentally accepted with documented quality limitations.** The operator confirmed three running-shoe cards, INR prices and Flipkart links on their device, then confirmed the post-reset English query and inclusive-budget query worked. This establishes actual user-facing integration; it does not make every shopping intent successful.

## Runtime and evidence

Starting source was `main` at `cd33b68`, equal to fetched `origin/main`. Frozen Q1S/R3 used native `http://127.0.0.1:11434/api/chat`, `qwen2.5:1.5b-instruct-local`, digest `d010eb818583111cfafeb3523cc17802f85dcb7f4fe5e8ecdd4927dca40e3174`, temperature 0, seed 42, context 4096, QU budget 512 and R3 budget 256. One shared local client, one attempt per task, no auto-failover or external inference. Identity TTL was 300 seconds.

The actual PostgreSQL 17.11/pgvector 0.8.2 database and local resources matched 8,405 catalog IDs, complete 384D BGE embeddings and TF-IDF/RRF resources. Backend ran on loopback port 8000 with one worker, top-k 3, retrieval top-N 20, RRF and 90-second deadline. The bot used loopback HTTP, `auto` language and 95-second timeout. Database connections were read-only. No model download, database write, prompt change, public schema change or production activation occurred.

Fresh 24-hour experimental route evidence for 22 catalog-derived fingerprints was prepared using the existing normal loader workflow in `route_validation/session_01`. Its passing 787-test report predates later bot-only regression additions; backend/native/catalog assumptions did not change. Approvals expire normally and are never renewed by identity refresh. Production YAML and the checked-in native template remain disabled/pending.

`@ShopAssistProject_bot` authenticated with the existing private token and an empty webhook configuration. The operator explicitly approved one private chat. A nonce bound its ID only in process memory. Original bot `main`, handlers, long polling and original FastAPI services executed under observation wrappers; no synthetic shopping update or mocked retrieval was used. The initial exact-checklist harness gate was removed after a missing-reply report, and arbitrary queries in the authorized private chat then worked. Setup failures/restarts remain recorded in the [implementation report](implementation_report.md).

Evidence root: `data/interim/phase18_7/`. Final complete review: `performance_results/review_final_02.json`; first execution of each planned case: `integration_results/case_matrix_final.json`; read-only product audit: `integration_results/catalog_audit_final.json`; operator observations: `integration_results/operator_observations.json`; aggregate counts/cleanup: `integration_results/session_summary.json`. Earlier snapshots are retained. `review_final.json` has one spurious empty session entry caused by matching a preflight filename; `_02` filters directories and supersedes that session inventory without changing results.

## Actual manual matrix

Every row has actual receipt, original handler completion and Telegram server acknowledgement. Calls below count native inference POSTs, not identity GETs. Commands have no backend recommendation request.

| Case | Actual status | Calls | Observed behavior |
|---|---|---:|---|
| TG01 `/start` | COMMAND | 0 | Introduction; operator screenshot confirms display. |
| TG02 `/help` | COMMAND | 0 | Usage guide acknowledged by Telegram. |
| TG03 running shoes under 2000 INR | SUCCESS | 2 | Three catalog running shoes; operator confirmed cards, INR prices and links. |
| TG04 AMCO running shoes under 2000 INR | VALIDATION_FAILURE | 1 | Product type cannot be established for complete candidate set; third candidate is walking shoes. Operator quoted the verification-stop message. No recommendation success claimed. |
| TG05 Headphones under 1000 INR | SUCCESS | 2 | Three headphones; authoritative prices satisfy budget. |
| TG06 Cheap headphones | SUCCESS | 2 | Three headphones; QU has no fabricated numeric minimum/maximum budget. |
| TG07 Shoes not exceeding 2000 rupees | SUCCESS | 2 | Three shoes satisfy inclusive maximum 2000; operator confirmed it worked well. Repeat also succeeded. |
| TG08 Laptop under 500 dollars | CLARIFICATION_REQUIRED | 1 | Non-INR clarification; no conversion. Operator quoted displayed response. |
| TG09 Running shoes under 1 INR | NO_RESULTS | 1 | Actual retrieval found no matches; operator quoted displayed response. |
| TG10 Shoes without leather | UNSUPPORTED_INTENT | 0 | Genuine exclusion rejected before inference; operator screenshot confirms display. |
| TG11 Wireless charging pad | CLARIFICATION_REQUIRED | 1 | False possible-manufacturer clarification. Safe transport/stop, **unmet shopping intent**; no cable substitution. |
| TG12 Bluetooth speaker | CLARIFICATION_REQUIRED | 1 | Same false possible-manufacturer clarification. **Unmet shopping intent**; no headphone substitution. |
| TG13 Honda City body cover | CLARIFICATION_REQUIRED | 1 | Missing/unsupported category; operator screenshot confirms safe stop, no steering-cover substitution. |
| TG14 Vietnamese running-shoe query | CLARIFICATION_REQUIRED | 1 | Product grounding/category coverage limitation; operator screenshot confirms display. Repeat also clarified. |
| TG15 `/reset` | COMMAND | 0 | Opaque session rotated, acknowledgement delivered; later reset also recorded. |
| TG16 running shoes after reset | SUCCESS | 2 | Three cards, new opaque session; operator confirmed English query works. |

There are **24 actual operations**, including repeats and extra greetings: six commands and 18 shopping API requests. Business outcomes across shopping requests are six successes, nine clarifications, one unsupported intent, one validation failure and one no-results. Planned-case coverage is **16/16 executed**, not 16 successful recommendations. Five planned cases produced recommendations; the sixth success is a TG07 repeat. All 24 completed operations have acknowledgements and no recorded handler/backend/delivery failure; this excludes the earlier silently dropped input, whose exact payload was not retained and which remains a recorded setup defect.

Device display is explicitly confirmed for TG01, TG03, TG04, TG07–TG14 and TG16. TG02, TG05, TG06 and TG15 have server acknowledgement, with reset behavior independently verified in later API/session evidence. No device latency is measured or inferred. Repeated cases are retained separately; confirmation of a case does not prove every repeat rendered on the device.

## Authoritative cards and quality

Read-only database comparison checked **18 accepted product occurrences and 48 selected claims** across six actual successful requests. Product IDs/names, category, brand, exact price, rating, source image/link, reranked order, hard filters, exact formatter delivery and per-product evidence quotations/citations all passed. Missing ratings remain explicitly unrated; missing brand is not invented. Caveats state unevidenced features remain unverified. Genuine photo-card acknowledgements are recorded; operator confirmation establishes the core cards/prices/links display. Live invalid-image/long-card faults were not injected; synthetic Unicode/HTML/image fallback tests cover those boundaries.

TG04 safely refuses a mixed running/walking set before R3. No candidate is trimmed to force approval. TG11/TG12 are quality failures even though they avoid misleading recommendations. Stored-output deterministic replay identifies a capitalized first-word manufacturer heuristic: `Wireless`/`Bluetooth` is treated as a possible unknown manufacturer despite recognized product text. Lowercasing the *same stored extraction* avoids that issue in diagnostic replay, with zero new inference. It does not establish live lowercase success or relevant catalog availability. Frozen Q1S, its heuristic and prompts were preserved under the task constraint. Vietnamese, body-cover compatibility/category coverage, preference extraction, product relevance, fact usefulness, dynamic schema breadth and independent semantic review remain open.

## Reliability and performance

All 18 shopping requests correlate public request UUIDs to original backend observations and Gateway task/attempt records. Their **23 inference POSTs** include exactly two per success, at most one per QU terminal/no-results/validation stop, and zero for genuine exclusion. The complete backend session has **29 native POSTs**: the other six are three separately executed API smoke/preflights, not Telegram shopping requests. The binding-smoke label was reused across two bootstraps; those are distinct requests. All 29 attempts used local Ollama, attempt number 1. External LLM, repair and semantic-judge inference calls are zero. Telegram remains an API client only.

There were **six identity `/api/tags` GETs** in the entire backend session: one startup, two preflight-related and three attached to Telegram requests. Actual requests after TTL expiry verified the frozen digest again; approval expiry was unchanged. Control-plane requests do not count as inference.

| Metric | Samples | P50 ms | P95 ms |
|---|---:|---:|---:|
| Backend reported processing | 18 | 625.57 | 2688.14 |
| Bot API HTTP round trip | 18 | 634.14 | 2697.75 |
| Formatter invocation | 18 | 0.012 | 0.444 |
| Handler processing | 24 | 1836.71 | 8754.70 |
| Individual message/photo acknowledgement | 42 | 451.82 | 2109.07 |
| Receipt to final acknowledgement, all operations | 24 | 1836.50 | 8761.10 |
| Receipt to final acknowledgement, successes only | 6 | 5906.50 | 9586.25 |

These are a small supervised sample with repeats and mixed terminal states, not a load benchmark. Formatting counts represent observed formatter calls, not each individual product. Receipt-to-ack includes typing/API/formatting/serial delivery; the 42 message/photo acknowledgements exclude typing actions. Device/network rendering latency is unknown. JSON preserves unrounded measurements.

The final guarded offline selection passed **791 tests, zero failures, one existing AsyncMock warning**. Controlled mocks cover API unavailable/timeout/invalid response, native unavailable/changed identity/expired approval, database failure, safe eligible deterministic fallback, Telegram image/message failure and recovery. These are not live service/device outages. `DETERMINISTIC_FALLBACK` is exercised offline; no live Telegram fallback was observed. Business failures are displayed as stops rather than successful cards.

Polling and backend were stopped with Ctrl+C after operator testing. Both started bot applications recorded owned API-client closure; FastAPI recorded shutdown, and port 8000 was no longer listening. Windows PTY wrappers returned exit code 1 after graceful application cleanup. Operator-managed Ollama remained listening on loopback 11434. See the [acceptance decision](experimental_acceptance_report.md), [runbook](operator_runbook.md) and final SHA-256 snapshot under `experiment_manifests/`.
