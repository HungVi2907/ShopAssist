# ShopAssist V3 — Overall Implementation Plan

This plan translates the finalized [ShopAssist V3 architecture](README.md), [Logical ERD](erd-logical.md), and [Vietnamese proposal](proposal.md) into a 6-phase engineering roadmap (`Phase 0` through `Phase 5`).

## 1. Locked Design Baseline

- **Retrieval Paradigm:** **Structured RAG only** — queries are scoped strictly by confirmed `product_id` values (`PRODUCT_FACTS`) and `sub_domain` (`DOMAIN_RUBRICS`) in PostgreSQL. No vector/chunk RAG on free-text documents in V3.
- **Scope & Rollout:** **3 supported categories** (`Computers` = 573, `Mobiles & Accessories` = 1,097, `Watches` = 528; **2,198 products total**). Out-of-scope categories (13 remaining categories) are rejected at session open.
- **V1/V2 Replacement:** V3 **completely replaces** the V1/V2 search/recommendation API routes and Telegram Bot handlers starting in `Phase 0`, while reusing the PostgreSQL database, `LLM Gateway`, and core utilities.
- **`sub_domain` Classification (`PRODUCT_PROFILES`):** Rule-based classification from `product_name` + spec keys (configured in YAML), falling back to `sub_domain = 'general'` per category.
- **Catalog & Description Ingestion:** Offline pipeline (`4.0`) normalizes `product_specifications`, materializes core catalog columns (`discounted_price`, `retail_price`, `brand`, `rating`), and extracts common attributes (warranty, water resistance, battery capacity, compatibility) from `products.description` via rule/regex (`source_locator = 'products.description'`) for all 2,198 products.
- **Revision Lifecycle:** `is_active BOOLEAN NOT NULL DEFAULT TRUE` on `EVIDENCE_SOURCES` and `DOMAIN_RUBRICS` preserves older revisions for historical `ADVICE_CITATIONS` audit while runtime queries only `is_active = TRUE`.
- **Telegram UX:** Supports **1-shot open+ask** (product refs + question → open session and run Turn 1 in the same reply) as well as 2-step open-then-ask.
- **Two-Tier Reasoning:**
  - *Deterministic Pre-Checks (Python):* Exact `compatible_models` matching, numeric/budget filtering (`discounted_price <= budget`), and active-source conflict detection (`conflicts[]`) computed before LLM Task 2.
  - *Qualitative Rubrics (LLM Task 2):* Python filters active `interpretation_rules` and `tradeoff_pairs` by `sub_domain` and available `fact_key`, then LLM Task 2 narrates grounded claims with mandatory `fact_id` / `rubric_id` citations.
- **LLM Runtime & Eval Thresholds:** All V3 LLM calls in development, acceptance, and production go through the Modal-hosted vLLM (**`Qwen/Qwen2.5-7B-Instruct`**, configured in `config/llm_gateway_v3_modal.yaml` with `MODAL_VLLM_API_KEY`, `16384` context window, and `/models` warm-up for cold starts). Deterministic stubs are permitted only for isolated CI tests; local model runtimes are not V3 providers or fallbacks. Acceptance targets: **Citation Precision ≥ 95%**, **Abstention Accuracy ≥ 90%**, **Idempotency = 100%**.

---

## 2. Target Repository & Module Map

| Action | Paths / Modules | Purpose |
| --- | --- | --- |
| **Remove (`Phase 0`)** | `src/shopassist/api/routes/recommendations.py`, V1/V2 `src/shopassist/api/services/*`, V1/V2 `src/shopassist/bot/*` handlers, obsolete V1/V2 tests (`test_v2_*`, `test_api_*`, `test_bot_*`) | Cleanly retire V1/V2 search/recommendation flows before building V3. |
| **Reuse** | `database/migrations/001_*`, `002_*`, `src/shopassist/db/`, `src/shopassist/llm_gateway/`, `src/shopassist/core/`, `data/processed/products.parquet` | Keep existing catalog schema, DB pool/helpers, `LLM Gateway` transport/telemetry, and processed catalog data. |
| **Add: Schema & Config** | `database/migrations/003_create_v3_advisory_schema.sql`<br>`config/domain_knowledge/{computers,mobiles_accessories,watches}.yaml`<br>`config/llm_gateway_v3_modal.yaml` | Add 9 V3 tables + normalized `product_url`/`pid` indexes; define Tier 2 rubrics & `sub_domain` dictionaries; configure Modal-hosted `Qwen/Qwen2.5-7B-Instruct` baseline. |
| **Add: Knowledge Sources** | `data/knowledge_sources/<category>/*.md` | Curated domain guides (`domain_guide`) and Golden Subset `manufacturer_doc` files (including 2–3 controlled conflict cases). |
| **Add: V3 Engine** | `src/shopassist/advice/` (`schemas.py`, `resolver.py`, `session_store.py`, `knowledge_store.py`, `prechecks.py`, `llm_tasks.py`, `verifier.py`, `fallback.py`, `orchestrator.py`, `ingestion/`) | Core V3 advisory engine, runtime verification, deterministic fallback, and offline ingestion pipeline. |
| **Add: Scripts & Tests** | `scripts/v3_profile_catalog.py`, `scripts/v3_ingest_knowledge.py`, `scripts/v3_run_eval.py`<br>`tests/v3/` | CLI scripts for profiling, ingestion, and Golden Eval Suite; unit, integration, Telegram, and eval tests. |

---

## 3. Phase Dependency Graph

```mermaid
flowchart LR
    P0["Phase 0<br/>V1/V2 Cleanup, Migration 003 & Modal vLLM"] --> P1["Phase 1<br/>3-Category Profiling & Golden Subset"]
    P1 --> P2["Phase 2<br/>Domain Rubrics & Offline Ingestion (4.0)"]
    P2 --> P3["Phase 3<br/>Advisory API, Single-Product & Telegram Bot"]
    P3 --> P4["Phase 4<br/>Multi-Product Comparison & Trade-Offs"]
    P4 --> P5["Phase 5<br/>Golden Eval Suite & Live Acceptance"]
```

---

## 4. Implementation Phases

### Phase 0 — V1/V2 Cleanup, DB Migration `003` & Modal vLLM Setup
- **Goal:** Establish a clean V3 codebase baseline, provision the 9 V3 PostgreSQL tables, and verify Modal-hosted `Qwen/Qwen2.5-7B-Instruct` structured `json_schema` calls via `LLM Gateway`.
- **Deliverables:**
  - Remove obsolete V1/V2 API routes/services, V1/V2 Telegram bot handlers, and obsolete V1/V2 API/bot tests.
  - Create `database/migrations/003_create_v3_advisory_schema.sql` implementing all 9 tables from [erd-logical.md](erd-logical.md), `is_active` columns, composite FK `(session_id, updated_in_turn_id)`, partial unique indexes on `advice_citations`, idempotency unique keys, and indexes on `products.pid` and normalized `products.product_url`.
  - Add `ModalVllmAdapter`, `config/llm_gateway_v3_modal.yaml`, and `build_v3_modal_gateway` targeting `Qwen/Qwen2.5-7B-Instruct` with strict `json_schema` mode, `/models` warm-up, and telemetry enabled.
- **Exit Criteria:**
  - Migration `003` applies cleanly on PostgreSQL on top of `001`/`002` and passes schema constraint tests.
  - `LLM Gateway` smoke check returns valid structured JSON from Modal `Qwen/Qwen2.5-7B-Instruct`.

### Phase 1 — 3-Category Catalog Profiling & Golden Product Subset (15–30 SP)
- **Goal:** Profile all 2,198 products in `Computers`, `Mobiles & Accessories`, and `Watches` to ground `sub_domain` rules, `spec_aliases`, and regex extractors in actual data, and curate the Golden Subset.
- **Deliverables:**
  - `scripts/v3_profile_catalog.py`: audits `product_specifications` keys/units and `products.description` patterns across the 2,198 in-scope products.
  - Golden Product Subset manifest (15–30 real products from `products.parquet`, 5–10 per category) covering sufficient-evidence, missing-evidence, and compatibility scenarios.
  - Markdown `manufacturer_doc` files under `data/knowledge_sources/<category>/` based on real manufacturer specs, plus **2–3 controlled conflict cases** (labeled for eval) where `manufacturer_doc` intentionally differs from `catalog_record`.
- **Exit Criteria:**
  - Profiling report covers 100% of the 2,198 products with top spec keys, unit variants, and `description` regex candidate coverage.
  - Golden Subset manifest and `manufacturer_doc` Markdown files are reviewed and committed.

### Phase 2 — Domain Knowledge Assets & Offline Ingestion Pipeline (Process `4.0`)
- **Goal:** Author and validate Tier 2 domain knowledge configs and run the idempotent offline ingestion pipeline into PostgreSQL.
- **Deliverables:**
  - `config/domain_knowledge/computers.yaml`, `mobiles_accessories.yaml`, and `watches.yaml` (validated by Pydantic) defining `sub_domain` keyword/spec-key rules (with `'general'` fallback), `spec_aliases`, unit normalization, `clarification_slots`, `interpretation_rules`, and `tradeoff_pairs`.
  - `data/knowledge_sources/<category>/*.md` buying guides (`domain_guide`).
  - `src/shopassist/advice/ingestion/` + `scripts/v3_ingest_knowledge.py`: populates `product_profiles`, `evidence_sources`, `product_facts` (normalized specs, materialized `discounted_price`/`retail_price`/`brand`/`rating`, regex-extracted `products.description` attributes, and Golden Subset `manufacturer_doc` facts), and `domain_rubrics` with `is_active` revision management.
- **Exit Criteria:**
  - Re-running `v3_ingest_knowledge.py` twice is 100% idempotent (zero duplicate facts/sources/rubrics).
  - Deactivating an old revision sets `is_active = FALSE` without breaking historical `advice_citations` references.
  - Unit tests verify `spec_aliases`, unit normalization, `sub_domain` fallback to `'general'`, and `products.description` regex precision.

### Phase 3 — Advisory API, Session Engine, Single-Product Advice & Telegram Bot
- **Goal:** Deliver end-to-end single-product advisory (including compatibility checks, 1-shot open+ask, clarification, verification, and deterministic fallback) via FastAPI and the V3 Telegram Bot.
- **Deliverables:**
  - `src/shopassist/advice/resolver.py`: URL normalization + `product_id`/`pid`/`product_url` matching, 1–5 item validation, 3-category allow-list enforcement, and active-session preservation on failed re-selection.
  - `src/shopassist/advice/session_store.py`: PostgreSQL persistence for `advice_sessions` (`shopper_ref = (chat_id, user_id)`, sliding TTL), `advice_session_products`, `advice_turns` (`turn_index`, `request_key` idempotency/conflict, `fallback_used`, `telemetry`), `advice_session_criteria`, and `advice_citations`.
  - `src/shopassist/advice/prechecks.py`, `llm_tasks.py`, `verifier.py`, `fallback.py`, `orchestrator.py`: Task 1 (`Turn Understanding` with 1 retry and state preservation), clarification loop cap (1–2 turns/slot → `insufficient_evidence`), deterministic pre-checks, qualitative rubric filtering, Task 2 (`Grounded Generation`), runtime citation/scope verification, and **Deterministic Fallback**.
  - V3 FastAPI endpoints and V3 Telegram Bot supporting both 2-step open-then-ask and 1-shot open+ask.
- **Exit Criteria:**
  - Integration tests (with stubbed LLM) pass all single-product, out-of-scope rejection, `request_key` idempotency, clarification cap, conflict reporting, and fallback scenarios.
  - Manual Telegram smoke test succeeds end-to-end using the Modal vLLM Gateway; verify both structured tasks and telemetry against the configured Modal endpoint.

### Phase 4 ? Multi-Product Comparison & Trade-Off Reasoning
- **Goal:** Enable fair, evidence-grounded multi-product comparisons (2?5 products in the same category) with trade-off analysis and cross-turn criteria updates.
- **Deliverables:**
  - Backward-compatible API contracts for one product (`product_ref`) and comparison selection (`product_refs`), resolving 2?5 unique products in one supported category. A rejected selection must not replace the active session.
  - Ordered multi-product session persistence and response projection, while preserving the legacy first-product `product` field.
  - Aligned comparison matrix limited to requested fact keys (plus price when budget is stated), with common-unit normalization, per-product missing/conflicting values, and product-by-product budget findings.
  - Category/sub-domain-scoped interpretation and trade-off rubrics, a dedicated structured comparison schema/profile, cross-product citation verification, and deterministic fallback when generation or verification fails.
  - Telegram `/compare` command and natural comparison intent for 2?5 products. Replies identify per-product facts, gaps, budget status, and source citations; cross-turn criteria updates continue to use the active comparison session.
- **Exit Criteria:**
  - Automated tests cover 2?5 products, backward compatibility, duplicate and cross-category rejection, same-category session scope, requested-key filtering, unit conversion/mismatch, missing facts, conflicts, per-product budgets, citation scope/coverage, outcome honesty, and deterministic fallback.
  - Telegram handler tests cover `/compare`, natural comparison syntax, session state, and citations.
  - Live Modal comparison smoke returns a structured response whose product-fact citations pass the runtime verifier; a PostgreSQL-backed Watches comparison checks real selected catalog facts without modifying the database.
  - Acceptance results are recorded in [Phase 4 acceptance report](phase4-acceptance-report.md).

### Phase 5 — Golden Eval Suite, Live Modal Acceptance & Sign-Off
- **Goal:** Quantitatively validate V3 against AI Engineering metrics using the Modal vLLM Gateway and complete Telegram acceptance testing.
- **Current status (2026-12-17):** Phase 5 complete. Automated verification passed (345 tests passed, 2 skipped); Golden Eval passed 21/21 cases and all hard gates; the user confirmed citation adjudication and reported all Telegram checklist cases passed. See [Phase 5 acceptance report](phase5-acceptance-report.md) and [Telegram checklist](phase5-telegram-checklist.md).
- **Deliverables:**
  - `scripts/v3_run_eval.py` + reviewable Golden Eval draft at `data/evaluation/v3/` covering all 3 categories (`Computers`, `Mobiles & Accessories`, `Watches`), out-of-scope rejection, missing/conflicting evidence, multi-turn clarification, comparison, idempotency, and 1-shot open+ask. `--validate-only` must work before approval; scoring is blocked until the user approves the labels.
  - `scripts/v3_prepare_eval_database.py` bootstraps a fresh loopback PostgreSQL 15+ database from the frozen catalog and approved Phase 2 ingestion assets. `scripts/v3_run_eval.py --preflight` verifies case PIDs, categories, facts, and conflict labels in a read-only transaction before any LLM call.
  - Golden Eval writes use only `SHOPASSIST_EVAL_DATABASE_URL` (isolated test/staging PostgreSQL), reject the configured application DB, use temporary sessions, and clean them up after a run. The dataset and unit tests must never write to the application database.
  - Evaluation report measuring:
    - **Citation Precision / Faithfulness** (target: **≥ 95%**)
    - **Abstention Accuracy / Honesty Rate** (target: **≥ 90%**)
    - **Idempotency** (target: **100%**)
    - Clarification Efficiency, Comparison Fairness, and System Reliability (latency/token telemetry), reported without hard-gate thresholds.
  - Citation review queue that requires claim-level support adjudication; citation-ID or product-scope validation alone does not count as semantic support.
  - [Phase 5 Telegram checklist](phase5-telegram-checklist.md) for operator-run acceptance in a dedicated test chat.
- **Exit Criteria:**
  - All automated unit, integration, and Golden Eval Suite targets pass using the Modal vLLM Gateway (and the isolated stubbed CI suite passes 100%).
  - Live Telegram acceptance checklist verified across all cases in [phase5-telegram-checklist.md](phase5-telegram-checklist.md).
  - User approves the Golden Eval labels before scoring, the test/staging DB is configured, citation review is adjudicated, and acceptance evidence is recorded. Until then, the phase is not signed off.

---

## 5. Key Implementation Risks & Mitigations

| Risk | Mitigation |
| --- | --- |
| **Modal availability, cold-start latency, or occasional JSON schema drift** | Warm the configured endpoint through `/models`; keep prompts compact by passing only filtered `product_facts`, `verified_findings`, and `sub_domain`-matched rubrics; allow 1 retry on Task 1 and fall back to Deterministic Fallback on Task 2. Do not route V3 requests to a local model. |
| **False positives in `products.description` regex extraction** | Anchor regex patterns with unit/context keywords, log extraction samples during `Phase 1` profiling, and tag `source_locator = 'products.description'` for easy audit and re-ingestion. |
| **URL normalization mismatches on Telegram links** | Strip tracking query parameters, normalize `http`/`https` and trailing slashes in Python, and query an indexed normalized URL column/expression in PostgreSQL. |
| **V1/V2 test removal breaking CI discovery** | Remove obsolete V1/V2 tests alongside V1/V2 routes in `Phase 0` and replace them immediately with `tests/v3/` schema and smoke tests so CI stays green at every phase. |
