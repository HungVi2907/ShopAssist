# ShopAssist V3 — Grounded Domain-Aware Product Advisory System

ShopAssist V3 is a **Grounded Domain-Aware Product Advisory System** using a **Telegram bot** for customer interactions and testing. Customers send the IDs or links of products they are considering. ShopAssist matches each reference to a `product_id` in the store's catalog and verifies that every selected product belongs to the **3 supported categories** before opening a session to answer technical questions, check compatibility, explain trade-offs, or compare models.

V3 follows a **General Engine, 3-Category Scoped Rollout** strategy: the core engine and schema are domain-agnostic, while V3 focuses on **3 spec-rich categories** from `public.products` (**`Computers`** with 573 products, **`Mobiles & Accessories`** with 1,097 products, and **`Watches`** with 528 products — **2,198 products total**). Products from the remaining 13 catalog categories are explicitly rejected at session creation. A future storefront integration can call the same API with known `product_id` values.

V3 code, schemas, diagrams, Telegram messages, and tests use English. The project rationale, scope, and rollout are documented in the [Vietnamese proposal](proposal.md).

## Core Architecture Pillars

- **General Engine, 3-Category Scoped Rollout (Replacing V1/V2):** One extensible advisory engine scoped to `Computers`, `Mobiles & Accessories`, and `Watches` (with a 15–30 product golden subset enriched with external technical docs), completely replacing the V1/V2 search API and Telegram bot while rejecting out-of-scope categories cleanly at session open.
- **Offline Knowledge Ingestion & Normalization Pipeline:** Standardizes inconsistent catalog keys (`spec_aliases`) and units, assigns `sub_domain` via rule-based classification from `product_name` + spec keys (`'general'` fallback in `PRODUCT_PROFILES`), extracts common attributes from `products.description` via rule/regex, and materializes core catalog fields (`discounted_price`, `retail_price`, `brand`, `rating`) into `PRODUCT_FACTS` alongside active (`is_active`) `EVIDENCE_SOURCES` and `DOMAIN_RUBRICS` using idempotent upsert keys.
- **Two-Tier Knowledge Architecture:** Separates **Tier 1 Instance Evidence** (`PRODUCT_PROFILES` + `PRODUCT_FACTS` scoped per `product_id`) from **Tier 2 Domain Knowledge** (`DOMAIN_RUBRICS`: `clarification_slots`, `interpretation_rules`, `tradeoff_pairs` authored offline and approved by humans).
- **LLM Layer via `LLM Gateway` (Modal vLLM Baseline), Pre-Checks & Runtime Verification:** Uses Modal-hosted vLLM (`Qwen/Qwen2.5-7B-Instruct`, configured via `config/llm_gateway_v3_modal.yaml` and `MODAL_VLLM_API_KEY`, 16,384 context window, with cold-start `/models` warm-up and CI stubs) for structured JSON-schema turn understanding (1 retry on error) and grounded advice generation, preceded by Python **deterministic pre-checks** (compatibility, budget/numeric, active-source conflicts) and **qualitative rubric filtering** (`sub_domain` + `fact_key`), and followed by citation verification with a **Deterministic Fallback** plus a Golden Eval Suite (**Citation Precision ≥ 95%**, **Abstention Accuracy ≥ 90%**, **Idempotency = 100%**).

## Diagrams

| Diagram | Coverage |
| --- | --- |
| [Use Case Diagram](use-case.md) | Product questions, comparisons, 3-category scope check, domain rules, clarification, and offline ingestion. |
| [Activity Diagram](activity.md) | From receiving selected products and validating scope to applying domain rubrics, verifying claims, and citing sources. |
| [Sequence Diagram](sequence.md) | Messages between the customer, Telegram bot, API, session store, and two-tier knowledge store. |
| [Data Flow Diagram](data-flow.md) | How product, domain rubric, LLM Gateway, and conversation data move through ShopAssist, including offline ingestion (`4.0`). |
| [Conceptual ERD](erd-conceptual.md) | Business entities across sessions, Tier 1 product facts, Tier 2 domain rubrics, and citations. |
| [Logical ERD](erd-logical.md) | Proposed PostgreSQL tables, columns, keys, and integrity constraints. |
| [Implementation Plan](implementation-plan.md) | 6-phase engineering roadmap (`Phase 0`–`Phase 5`), module map, dependencies, and exit criteria. |

## Advice Rules

- **Enforce session scope & 1-shot open+ask:** Only open sessions for 1–5 products that resolve to `Computers`, `Mobiles & Accessories`, or `Watches` (and share the same category for comparisons). Reject out-of-scope or invalid selections immediately while preserving any existing active session. If the opening message also contains a question, execute Turn 1 immediately in the same reply; otherwise confirm the selected products first.
- **Scope facts strictly to selected models:** Ground every product claim in `PRODUCT_FACTS` belonging to the session's confirmed `product_id` values. For comparisons, apply the same criteria and normalized units to every selected model.
- **Ground domain reasoning in approved rubrics:** Match each product's `sub_domain` (`PRODUCT_PROFILES`) and apply `clarification_slots`, `interpretation_rules`, and `tradeoff_pairs` only from approved, versioned `DOMAIN_RUBRICS` — never invent rules at runtime.
- **Ask one decisive question (with loop cap):** Ask one specific question when the customer's answer can change the conclusion and store `pending_field` for the next turn; cap at 1–2 asks per slot (or exit immediately if the customer cannot provide the detail) and return `insufficient_evidence`.
- **Run deterministic pre-checks, verify citations, and abstain honestly:** Compute exact compatibility matches, numeric/budget checks, and cross-source conflicts in Python before LLM Task 2, then validate every `LLM Gateway` claim against `fact_id` and `rubric_id` sources. When sources are incomplete or conflict, return `insufficient_evidence` (or explain the conflict with source revisions); if generation fails or violates schema/citations, fall back to a **Deterministic Fallback** built from verified `PRODUCT_FACTS`.

## Multi-Product Comparison

Use `/compare <ref1> <ref2> [ref3...] [-- question]` in Telegram or select multiple products through the API. Comparisons require 2?5 distinct products in the same category, apply the same requested criteria to each product, report per-product price limits and missing evidence, normalize compatible units, and cite all compared product facts. If the model abstains or fails verification, a deterministic comparison lists available facts and preserves uncertainty about unsupported use-case conclusions.

## Test Scenarios

| Telegram context | Customer message | Expected behavior |
| --- | --- | --- |
| No active session (`Computers`) | `I'd like advice about this product: <catalog product URL>.` | Match the URL to an exact catalog product in `Computers` and open a session. |
| No active session (out-of-scope category) | `I'd like advice about this product: <Footwear or Cameras & Accessories URL>.` | Reject session creation and inform the customer that V3 supports `Computers`, `Mobiles & Accessories`, and `Watches`. |
| `4D Lenovo IdeaPad L08O6D02 6 Cell Laptop Battery` is selected | `Will this battery work with my Lenovo laptop?` | Ask for the exact Lenovo laptop model (`clarification_slot`) and keep the selected battery for the next turn. |
| The bot has asked for the laptop model | `My laptop is Lenovo IdeaPad Y430a.` | Confirm compatibility from `Designed For` and cite the supporting `fact_id`. |
| The bot has asked for the laptop model | `My laptop is Lenovo ThinkPad X250.` | Return `insufficient_evidence` and state that compatibility is unverified for that model. |
| Two keyboards are selected (`Computers`) | `Which of these is better for a quiet office?` | Compare normalized noise-related facts for both models, apply approved interpretation/trade-off rules, and identify any missing evidence. |
| A product has conflicting catalog and datasheet values | `What is the battery capacity of <product ID>?` | Report both values with their `source_ref` and `revision` instead of guessing one value. |
| LLM generation failure or invalid citation | Any valid question inside an active session | Reject ungrounded claims and return a **Deterministic Fallback** assembled from verified `PRODUCT_FACTS` (or preserve prior state on timeout). |

The design reuses the [`public.products` catalog table](../../database/migrations/001_create_product_knowledge_base.sql) and extends the YAML-based domain config pattern introduced in [catalog_audience.yaml](../../config/catalog_audience.yaml) via `config/domain_knowledge/computers.yaml`, `config/domain_knowledge/mobiles_accessories.yaml`, `config/domain_knowledge/watches.yaml`, and `data/knowledge_sources/<category>/*.md`. The [logical ERD](erd-logical.md) defines the proposed tables for advice sessions, product facts, domain rubrics, and citations.
