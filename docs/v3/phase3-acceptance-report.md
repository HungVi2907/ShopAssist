# Phase 3 implementation and acceptance status

## Implemented

- Exact product resolver for `product_id`, `pid`, and normalized product URLs, with the three-category allow-list.
- PostgreSQL session/turn/criteria/citation store with owner checks, sliding TTL, idempotent `request_key`, conflict rejection, and active-session preservation on invalid selection or failed one-shot generation.
- Turn Understanding with verbatim quote validation and one retry; slot-specific clarification with a two-question cap and `insufficient_evidence` outcome.
- Deterministic compatibility and budget checks, source-conflict reporting, active rubric/fact scoping, Grounded Advice, citation verification, and a fact-backed fallback.
- FastAPI endpoints: open session, open-and-ask, current session, and follow-up turn.
- Telegram V3 commands `/start`, `/new`, `/select`, plus product-reference and question messages.

## Verification completed

- `python -m pytest tests/v3 -q`: 26 passed.
- `python -m compileall -q src/shopassist scripts`: passed.
- Live Modal smoke: both configured structured tasks returned HTTP 200 using `Qwen/Qwen2.5-7B-Instruct`; Turn Understanding validated as `clarification_reply`, Grounded Advice validated as `insufficient_evidence`, and each emitted provider/model/attempt/token/latency telemetry.
- Live FastAPI runtime on Windows: `/health` returned healthy with PostgreSQL and the Modal Gateway configured; a catalog lookup against PostgreSQL returned the expected 404 for a nonexistent product reference.
- Live API one-shot against a Golden laptop was attempted. The product-scoped Turn Understanding call hit the Gateway's 60-second deadline and the API returned 503; this does not count as successful live API acceptance. The API's session-open endpoint itself returned 201 for the same product, and its temporary test session was deleted.
- Live PostgreSQL API smoke with stubbed generation: open-and-ask succeeded; follow-up returned the stored reply on retry; changed content under the same key returned HTTP 409; test sessions were deleted afterward.
- Live PostgreSQL orchestration smoke with stubbed LLM: grounded single-product advice was returned; clarification transitioned to `insufficient_evidence` at the configured cap; temporary rows were removed afterward.
- Telegram Bot API `getMe`: HTTP 200, configured bot token is authorized. Bot polling startup now uses the supported `ApplicationBuilder.post_shutdown` hook and suppresses HTTPX request URL logs. No conversation was sent by or received from a user.

## Acceptance still pending

- **Live API + Telegram conversation:** repeat the one-shot after the Modal Task 1 request completes within the configured 60-second Gateway deadline. Then start `python scripts/run_v3_api.py` and `python scripts/run_v3_bot.py`; send `/select <Golden product_id>`, a documented question, and a follow-up question. Also try a product from an unsupported category and `/new`.

The manual Telegram conversation is the Phase 3 exit criterion in `implementation-plan.md`; the live API timeout currently prevents a successful end-to-end run.
