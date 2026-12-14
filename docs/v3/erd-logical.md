# Logical ERD — PostgreSQL

`PRODUCTS` represents the [existing `public.products` table](../../database/migrations/001_create_product_knowledge_base.sql#L14) and shows the fields relevant to product advice. The other nine tables are proposed for V3.

```mermaid
erDiagram
    direction LR

    PRODUCTS {
        varchar product_id PK
        varchar pid
        text product_name
        varchar category
        varchar brand
        numeric retail_price
        numeric discounted_price
        text product_url
        jsonb product_specifications
    }
    PRODUCT_PROFILES {
        varchar product_id PK, FK
        varchar category
        text sub_domain
        text profile_revision
        timestamptz updated_at
    }
    ADVICE_SESSIONS {
        uuid session_id PK
        text shopper_ref
        timestamptz created_at
        timestamptz expires_at
    }
    ADVICE_SESSION_PRODUCTS {
        uuid session_id PK, FK
        varchar product_id PK, FK
        smallint position
    }
    ADVICE_TURNS {
        uuid turn_id PK
        uuid session_id FK
        int turn_index
        text request_key
        text input_text
        text reply_text
        text outcome
        text pending_field
        boolean fallback_used
        jsonb telemetry
        timestamptz created_at
    }
    ADVICE_SESSION_CRITERIA {
        uuid criterion_id PK
        uuid session_id FK
        uuid updated_in_turn_id FK
        text criterion_key
        jsonb value
    }
    EVIDENCE_SOURCES {
        uuid source_id PK
        text source_kind
        text source_ref
        text revision
        boolean is_active
        timestamptz observed_at
    }
    PRODUCT_FACTS {
        uuid fact_id PK
        varchar product_id FK
        uuid source_id FK
        text fact_key
        jsonb value
        text unit
        text source_locator
    }
    DOMAIN_RUBRICS {
        uuid rubric_id PK
        uuid source_id FK
        varchar category
        text sub_domain
        text rubric_kind
        text rubric_key
        jsonb definition
        text revision
        boolean is_active
    }
    ADVICE_CITATIONS {
        uuid citation_id PK
        uuid turn_id FK
        text claim_ref
        uuid fact_id FK
        uuid rubric_id FK
    }

    PRODUCTS ||--o| PRODUCT_PROFILES : profiled_as
    ADVICE_SESSIONS ||--|{ ADVICE_SESSION_PRODUCTS : selects
    PRODUCTS ||--o{ ADVICE_SESSION_PRODUCTS : selected_in
    ADVICE_SESSIONS ||--o{ ADVICE_TURNS : records
    ADVICE_SESSIONS ||--o{ ADVICE_SESSION_CRITERIA : tracks
    ADVICE_TURNS ||--o{ ADVICE_SESSION_CRITERIA : updates
    PRODUCTS ||--o{ PRODUCT_FACTS : has
    EVIDENCE_SOURCES ||--o{ PRODUCT_FACTS : supports
    EVIDENCE_SOURCES ||--o{ DOMAIN_RUBRICS : backs
    ADVICE_TURNS ||--o{ ADVICE_CITATIONS : contains
    PRODUCT_FACTS ||--o{ ADVICE_CITATIONS : cited_by
    DOMAIN_RUBRICS ||--o{ ADVICE_CITATIONS : guides
```

## Proposed Constraints

| Constraint | Enforcement & Purpose |
| --- | --- |
| Indexes on `PRODUCTS.pid` and normalized `PRODUCTS.product_url` | **DB-enforced (V3 migration).** Speeds up exact product matching from Telegram links and catalog IDs after URL normalization (stripping tracking params, scheme differences, and trailing slashes). |
| `ADVICE_SESSIONS.shopper_ref` and `expires_at` | **DB-enforced / Service-enforced.** Associates the session with `(chat_id, user_id)` in Telegram and enforces a sliding session TTL (e.g., 24h) before requiring a new session. |
| `PRODUCT_PROFILES.category` in `('Computers', 'Mobiles & Accessories', 'Watches')` and `sub_domain` | **DB-enforced (`CHECK`) + Offline pipeline.** Maps each in-scope `product_id` to its `sub_domain` (e.g., `laptop_battery`, `keyboard`, `router`, `watch`) via rule-based classification from `product_name` + spec keys (YAML dictionary), falling back to `sub_domain = 'general'` for unmatched items in each category. |
| Session scope: 1–5 products, all in the 3 supported categories, same-category for comparisons | **Service-enforced.** Rejects out-of-scope items (the other 13 categories), >5 products, or cross-category comparisons before creating a session; preserves any active session if a new selection fails. |
| `UNIQUE(session_id, position)` (`position` 1..5) on `ADVICE_SESSION_PRODUCTS` | **DB-enforced.** Preserves the order of submitted products. The API creates the session and saves at least one confirmed selection in the same transaction. |
| `UNIQUE(session_id, request_key)`, `UNIQUE(session_id, turn_index)`, and `UNIQUE(session_id, turn_id)` on `ADVICE_TURNS` | **DB-enforced.** Prevents duplicate turn writes on Telegram retries (`request_key` conflict if message content differs), guarantees deterministic turn ordering (`turn_index`), and records `fallback_used` and `telemetry` (latency, tokens, model) for evaluation. |
| `UNIQUE(session_id, criterion_key)` and composite FK `(session_id, updated_in_turn_id)` on `ADVICE_SESSION_CRITERIA` | **DB-enforced.** Keeps one current value per criterion and guarantees `updated_in_turn_id` references a turn in the same session. |
| `outcome` in `('answered', 'needs_clarification', 'insufficient_evidence')` | **DB-enforced (`CHECK`).** Clarification turns store `pending_field`. Deterministic fallback replies (on LLM failure or invalid citation) still record a valid outcome and valid `ADVICE_CITATIONS` referencing `PRODUCT_FACTS`. |
| `UNIQUE(source_kind, source_ref, revision)`, `is_active`, and `source_kind` in `('catalog_record', 'manufacturer_doc', 'domain_guide')` on `EVIDENCE_SOURCES` | **DB-enforced.** Makes offline ingestion idempotent across reruns and distinguishes catalog-derived facts, approved technical docs, and curated domain guides. `is_active BOOLEAN NOT NULL DEFAULT TRUE` keeps old revisions for historical `ADVICE_CITATIONS` audit while runtime queries only `is_active = TRUE` (conflicts are detected only across distinct active sources). |
| `UNIQUE(product_id, source_id, fact_key, source_locator)` and canonical `fact_key` / `unit` on `PRODUCT_FACTS` | **DB-enforced.** Makes fact ingestion idempotent, maps inconsistent catalog keys via `spec_aliases`, standardizes units, materializes core catalog columns (`discounted_price`, `retail_price`, `brand`, `rating`) as citable `catalog_record` facts, and extracts common attributes (warranty, water resistance, battery capacity, compatibility) via rule/regex from `products.description` (`source_locator = 'products.description'`) for all 2,198 products. |
| `DOMAIN_RUBRICS.category` in `('Computers', 'Mobiles & Accessories', 'Watches')`, `rubric_kind` in `('clarification_slot', 'interpretation_rule', 'tradeoff_pair')`, `is_active`, and `UNIQUE(category, sub_domain, rubric_kind, rubric_key, revision)` | **DB-enforced.** Stores versioned, human-approved Tier 2 domain knowledge ingested from `config/domain_knowledge/<category>.yaml` and `data/knowledge_sources/<category>/*.md`. `is_active BOOLEAN NOT NULL DEFAULT TRUE` ensures runtime loads only active revisions while retaining prior revisions for historical citations. |
| Exclusive-arc `CHECK ((fact_id IS NOT NULL) <> (rubric_id IS NOT NULL))` and two partial unique indexes on `ADVICE_CITATIONS` | **DB-enforced.** Uses `UNIQUE (turn_id, claim_ref, fact_id) WHERE fact_id IS NOT NULL` and `UNIQUE (turn_id, claim_ref, rubric_id) WHERE rubric_id IS NOT NULL` (because standard PostgreSQL `UNIQUE` treats `NULL` as distinct and would allow duplicate citations). |
| Cited `fact_id` must belong to a `product_id` in `ADVICE_SESSION_PRODUCTS` | **Service-enforced (Runtime Verification).** Enforces strict product scoping so answers never cite facts from unselected products. |
