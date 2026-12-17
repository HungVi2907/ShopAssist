# Phase 5 Acceptance Report

**Date:** 2026-12-17
**Automated status:** Passed
**Phase status:** Complete (Telegram checklist user-reported passed on 2026-12-17)

## Golden Eval

- The user approved the 21 Golden Eval labels on 2026-12-16; the approval is recorded in [manifest.json](../../data/evaluation/v3/manifest.json).
- Read-only preflight checked all 21 cases against isolated PostgreSQL 15.2: **0 issues**.
- The live run used Modal `Qwen/Qwen2.5-7B-Instruct` and the loopback-only `shopassist_eval` database. All temporary sessions were cleaned up.
- Latest verification run: `20261216T120009Z-1a2b2d`; report and case evidence are under `data/evaluation/v3/runs/20261216T120007Z/`.

| Measure | Result | Gate |
| --- | ---: | --- |
| Golden cases | 21/21 passed | Pass |
| Citation precision | 30/30 supported (100%) | Pass; user confirmed |
| Abstention accuracy | 100% | Pass, threshold 90% |
| Idempotency | 100% | Pass |
| Comparison fairness | 2/2 consistent | Report-only; reviewed |
| Clarification efficiency | 1/1 resolved on expected follow-up | Report-only |
| Modal reliability | 0 failed calls / 5 (0%) | Report-only |

The user confirmed the 30/30 citation adjudication on 2026-12-16. The latest run's claim text, reply, cited fact content, source, and value match the reviewed run; only fact UUIDs changed because the isolated database was recreated. The 2 comparison replies also match the reviewed run. The user confirmation and adjudication status are recorded in `manifest.json`; row-level notes are in the run's `citation_review.jsonl` and `comparison_review.jsonl`.

## Verification and fixes

- Full test suite: **345 passed, 2 skipped**.
- `python scripts/v3_run_eval.py --validate-only`: passed.
- `python scripts/v3_run_eval.py --preflight`: 21 cases, 0 issues.
- `git diff --check`: passed.
- The eval runner now reloads session products with their sub-domain scope. Runtime fixes cover band-specific speed facts, source conflicts, compatibility follow-ups, unsupported detail abstention, comparison clarifications, and fallback telemetry.

## Telegram acceptance and sign-off

The user confirmed on 2026-12-17 that all 10 Telegram checklist cases passed using the local V3 bot and isolated evaluation database. Per-case reply transcripts were not supplied, so the checklist records this as user-reported acceptance. Phase 5 is closed based on that confirmation.
