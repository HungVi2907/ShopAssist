# Phase 3 implementation and acceptance status

## Implemented

- Exact product resolver for `product_id`, `pid`, and normalized product URLs, with the three-category allow-list.
- PostgreSQL session/turn/criteria/citation store with owner checks, sliding TTL, idempotent `request_key`, conflict rejection, and active-session preservation on invalid selection or failed one-shot generation.
- Turn Understanding with verbatim quote validation and one retry; slot-specific clarification with a two-question cap and `insufficient_evidence` outcome.
- Deterministic compatibility and budget checks, source-conflict reporting, active rubric/fact scoping, Grounded Advice, citation verification, and a fact-backed fallback.
- The deterministic fallback now selects only fact keys relevant to the current question; fallback telemetry records whether Task 2 failed or citation verification rejected its output.
- Specific questions with no matching evidence now abstain instead of listing unrelated product facts.
- Direct catalog fact questions (including Vietnamese product type and feature questions) now return the matching fact without LLM reinterpretation; explicit compatibility questions compare the requested model against catalog-listed models.
- Gateway attempt telemetry deduplicates by request ID so attempts from later requests retain provider status and normalized error details.
- Grounded Advice asks for exact supplied citation IDs, exactly one citation field per claim, and concise output.
- Modal warm-up, Gateway attempt/deadline, API task, bot request, and live smoke timeouts are configured for 180 seconds.
- FastAPI endpoints: open session, open-and-ask, current session, and follow-up turn.
- Telegram V3 commands `/start`, `/new`, `/select`, plus product-reference and question messages.

## Verification completed

- `python -m pytest tests/v3 tests/test_llm_gateway_telemetry.py -q`: 50 passed.
- `python -m compileall -q src/shopassist scripts`: passed.
- Live Modal smoke: both configured structured tasks returned HTTP 200 using `Qwen/Qwen2.5-7B-Instruct`; Turn Understanding validated as `clarification_reply`, Grounded Advice validated as `insufficient_evidence`, and each emitted provider/model/attempt/token/latency telemetry.
- Modal cold-start warm-up now has a 180-second timeout in API startup and the live smoke script.
- Live FastAPI runtime on Windows: `/health` returned healthy with PostgreSQL and the Modal Gateway configured; a catalog lookup against PostgreSQL returned the expected 404 for a nonexistent product reference.
- Live API one-shot against a Golden laptop returned HTTP 200 with `outcome=answered`. Turn Understanding took 6.5 seconds; Grounded Advice took 57 seconds. The runtime verifier selected deterministic fallback and returned 12 fact citations. The temporary session was deleted and a follow-up DB query confirmed no smoke session remained.
- Live API follow-up smoke reproduced the reported duplicate-answer defect, then verified the fix: the system-memory/storage question returned only `system_memory` and `hdd_capacity`; the Bluetooth question returned only `bluetooth`. Both turns returned HTTP 200 in the same session, and the temporary session was deleted.
- Live API smoke on a different product (`ACCE5RZ9BK7EJK5P`, ACM tempered glass): product type, target phone, and Vietnamese feature questions returned the corresponding catalog facts with citations; an Honor 7 compatibility question reported that only Honor 6 is listed and did not claim a fit. All requests returned HTTP 200 and the temporary session was deleted.
- Live API smoke on `ACCDSB6EJXB8B9GG` (Airplus Book Cover for iPad Air): the daily-commuting/protection question returned `case_or_cover` and `additional_features`, and explicitly abstained on unsupported commute suitability. A separate grounded question about reading and typing returned HTTP 200, `outcome=answered`, `fallback_used=false`, with Turn Understanding successful in 38.4 s and Grounded Advice successful in 20.7 s. Both calls used the configured Modal model and emitted attempt/task telemetry; temporary sessions were deleted.
- Local Telegram handler integration smoke: `V3TelegramBot.select` selected the Airplus cover, then `V3TelegramBot.message` forwarded a reading/typing question and returned the live Modal answer above. The temporary PostgreSQL session was deleted.
- Final user-originated Telegram client replay after the latest local API restart: selected `ACCDSB6EJXB8B9GG`, received a grounded response to the reading/typing question, then received the catalog color (`Red`). Local API logs recorded session creation and both turn requests as successful (HTTP 201/200); the Telegram client screenshot confirms the end-to-end replies.
- Earlier Telegram smoke exposed a Grounded Advice `GatewayError` after about 60 s. After tightening the grounded prompt and fixing telemetry attempt deduplication, the same product completed a later two-task live API smoke successfully.
- Live PostgreSQL API smoke with stubbed generation: open-and-ask succeeded; follow-up returned the stored reply on retry; changed content under the same key returned HTTP 409; test sessions were deleted afterward.
- Live PostgreSQL orchestration smoke with stubbed LLM: grounded single-product advice was returned; clarification transitioned to `insufficient_evidence` at the configured cap; temporary rows were removed afterward.
- Telegram Bot API `getMe`: HTTP 200, configured bot token is authorized. Bot polling startup now uses the supported `ApplicationBuilder.post_shutdown` hook and suppresses HTTPX request URL logs. No conversation was sent by or received from a user.

## Acceptance status

- Phase 3 exit criteria are met: the stubbed integration suite passed, live Modal-backed API flows were verified, and a user-originated Telegram client replay after the latest local API restart completed end-to-end.
