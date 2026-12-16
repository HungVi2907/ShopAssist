# Phase 4 Acceptance Report

**Status: Complete**  
**Date:** 2026-12-16  
**Baseline:** Phase 3 commit `eb0f01f` (`feat(v3): complete Phase 3 advisory and Telegram flow`).

## Delivered

- Backward-compatible API selection: `product_ref` remains valid; `product_refs` opens an ordered comparison session with 2?5 unique products from one supported category. Responses retain the legacy first `product` and expose all `products`.
- Comparison sessions persist all selected products. Invalid, duplicate, or cross-category selections are rejected before session replacement.
- Pre-checks align requested facts across products, normalize supported units, report per-product missing/conflicting values, filter rubrics by scope and requested facts, and evaluate each product against a stated budget.
- Structured comparison generation runs through the configured Modal Gateway profile. Runtime verification checks selected-product scope, fact ownership, citations covering every compared product, and rubric applicability. Model abstentions with partial evidence and generation/verification failures use the deterministic comparison renderer.
- Telegram supports `/compare <ref1> <ref2> [ref3...] [-- question]` and natural comparison intent. Replies carry source IDs and preserve missing-evidence limits.
- Modal warm-up now retries temporary redirects, throttling, and server/network failures until its configured deadline; permanent authentication/configuration errors fail fast.

## Verification

| Check | Result |
| --- | --- |
| `python -m pytest tests/v3 -q` | **77 passed** |
| `python -m pytest -q` | **318 passed, 2 skipped** |
| `python -m compileall -q src/shopassist scripts/smoke_v3_modal.py` | **Passed** |
| `python scripts/smoke_v3_modal.py` | **Passed** against live Modal: turn understanding, grounded-advice abstention, and cited comparison |
| PostgreSQL + Modal Watches scenario | **Passed, read-only**; 66 actual product facts reduced to a 4.8 KB requested-key matrix; deterministic fallback cited 8 facts across water-resistance depth, strap material, `ideal_for`, and water-resistance flag |

The live synthetic keyboard comparison showed both `35 dB` and `40 dB` with citations for both products. The model labeled that complete comparison `insufficient_evidence`; the runtime corrected the outcome only after verifying a cited cross-product claim with no missing evidence or conflict notes.

For the real Watches scenario (`WATECE855W5YFE3H` and `WATEBVHAWSYYS8EY`), the model abstained and omitted some available strap facts. The verified fallback supplied the actual `30 m`/`100 m` depths and metal/stainless-steel strap facts, while leaving the overall rainy-commute suitability as `insufficient_evidence`. No database writes were performed.

The two skipped tests are the repository's existing opt-in skips. The live Telegram handler is covered by automated tests; no external Telegram message was sent for this acceptance run. Phase 5 remains responsible for the broader Golden Eval and final live Telegram sign-off.

## Review Notes

The Phase 4 model route and schema are enabled in `config/llm_gateway_v3_modal.yaml`; schema evidence hashes match the updated shared Modal artifact. The implementation-plan exit criteria and Telegram usage notes are updated alongside this report.
