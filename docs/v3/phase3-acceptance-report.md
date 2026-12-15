# Phase 3 implementation and acceptance status

## Implemented

- Exact product resolver for `product_id`, `pid`, and normalized product URLs, with the three-category allow-list.
- PostgreSQL session/turn/criteria/citation store with owner checks, sliding TTL, idempotent `request_key`, conflict rejection, and active-session preservation on invalid selection or failed one-shot generation.
- Turn Understanding with verbatim quote validation and one retry; slot-specific clarification with a two-question cap and `insufficient_evidence` outcome.
- Deterministic compatibility and budget checks, source-conflict reporting, active rubric/fact scoping, Grounded Advice, citation verification, and a fact-backed fallback.
- FastAPI endpoints: open session, open-and-ask, current session, and follow-up turn.
- Telegram V3 commands `/start`, `/new`, `/select`, plus product-reference and question messages.

## Verification completed

- `python -m pytest tests/v3 -q`: 25 passed.
- Live PostgreSQL API smoke with stubbed generation: open-and-ask succeeded; follow-up returned the stored reply on retry; changed content under the same key returned HTTP 409; test sessions were deleted afterward.
- Live PostgreSQL orchestration smoke with stubbed LLM: grounded single-product advice was returned; clarification transitioned to `insufficient_evidence` at the configured cap; temporary rows were removed afterward.
- Telegram Bot API `getMe`: HTTP 200, configured bot token is authorized. No message was sent to a user.

## Acceptance still pending

- **Modal live inference:** the configured Modal endpoint did not answer `/models` within an 8-second probe. Both Task 1 attempts then timed out at 45 seconds. No successful live structured response or Modal telemetry can be claimed. Once the service responds, run `python scripts/smoke_v3_modal.py` to verify both task schemas and telemetry.
- **Manual Telegram conversation:** the bot account is authorized, but a person still needs to send a product ID/URL and question to the bot and confirm the reply. The project agent did not send a Telegram message. Suggested sequence: `/select <Golden product_id>`, ask for a documented spec, then send a second question; also try a product from an unsupported category and `/new`.

These two checks are Phase 3 exit criteria in `implementation-plan.md`; Phase 3 remains pending their successful completion.
