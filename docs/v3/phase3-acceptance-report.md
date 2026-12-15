# Phase 3 implementation and acceptance status

## Implemented

- Exact product resolver for `product_id`, `pid`, and normalized product URLs, with the three-category allow-list.
- PostgreSQL session/turn/criteria/citation store with owner checks, sliding TTL, idempotent `request_key`, conflict rejection, and active-session preservation on invalid selection or failed one-shot generation.
- Turn Understanding with verbatim quote validation and one retry; slot-specific clarification with a two-question cap and `insufficient_evidence` outcome.
- Deterministic compatibility and budget checks, source-conflict reporting, active rubric/fact scoping, Grounded Advice, citation verification, and a fact-backed fallback.
- The deterministic fallback now selects only fact keys relevant to the current question; fallback telemetry records whether Task 2 failed or citation verification rejected its output.
- FastAPI endpoints: open session, open-and-ask, current session, and follow-up turn.
- Telegram V3 commands `/start`, `/new`, `/select`, plus product-reference and question messages.

## Verification completed

- `python -m pytest tests/v3 -q`: 26 passed.
- `python -m compileall -q src/shopassist scripts`: passed.
- Live Modal smoke: both configured structured tasks returned HTTP 200 using `Qwen/Qwen2.5-7B-Instruct`; Turn Understanding validated as `clarification_reply`, Grounded Advice validated as `insufficient_evidence`, and each emitted provider/model/attempt/token/latency telemetry.
- Modal cold-start warm-up now has a 180-second timeout in API startup and the live smoke script.
- Live FastAPI runtime on Windows: `/health` returned healthy with PostgreSQL and the Modal Gateway configured; a catalog lookup against PostgreSQL returned the expected 404 for a nonexistent product reference.
- Live API one-shot against a Golden laptop returned HTTP 200 with `outcome=answered`. Turn Understanding took 6.5 seconds; Grounded Advice took 57 seconds. The runtime verifier selected deterministic fallback and returned 12 fact citations. The temporary session was deleted and a follow-up DB query confirmed no smoke session remained.
- Live API follow-up smoke reproduced the reported duplicate-answer defect, then verified the fix: the system-memory/storage question returned only `system_memory` and `hdd_capacity`; the Bluetooth question returned only `bluetooth`. Both turns returned HTTP 200 in the same session, and the temporary session was deleted.
- Live PostgreSQL API smoke with stubbed generation: open-and-ask succeeded; follow-up returned the stored reply on retry; changed content under the same key returned HTTP 409; test sessions were deleted afterward.
- Live PostgreSQL orchestration smoke with stubbed LLM: grounded single-product advice was returned; clarification transitioned to `insufficient_evidence` at the configured cap; temporary rows were removed afterward.
- Telegram Bot API `getMe`: HTTP 200, configured bot token is authorized. Bot polling startup now uses the supported `ApplicationBuilder.post_shutdown` hook and suppresses HTTPX request URL logs. No conversation was sent by or received from a user.

## Acceptance still pending

- **Manual Telegram conversation:** the token has been rotated, and bot polling is running with URL logging suppressed. Repeat `/select COMEAZ945RHFFGUS`, the system-memory/storage question, then the Bluetooth question to verify the updated fallback through Telegram. Also try `/select ACBEGNRDC8MDNRCW` and `/new`.

The manual Telegram conversation is the remaining Phase 3 exit criterion in `implementation-plan.md`.
