# Logical ERD — PostgreSQL

`PRODUCTS` represents the [existing `public.products` table](../../database/migrations/001_create_product_knowledge_base.sql#L14) and shows the fields relevant to product advice. The other tables are proposed for V3.

```mermaid
erDiagram
    direction LR

    PRODUCTS {
        varchar product_id PK
        text product_name
        varchar category
        varchar brand
        numeric discounted_price
        jsonb product_specifications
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
        text request_key
        text input_text
        text reply_text
        text outcome
        text pending_field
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
        timestamptz observed_at
    }
    PRODUCT_FACTS {
        uuid fact_id PK
        varchar product_id FK
        uuid source_id FK
        text fact_key
        jsonb value
        text source_locator
    }
    ADVICE_CITATIONS {
        uuid turn_id PK, FK
        text claim_ref PK
        uuid fact_id PK, FK
    }

    ADVICE_SESSIONS ||--|{ ADVICE_SESSION_PRODUCTS : selects
    PRODUCTS ||--o{ ADVICE_SESSION_PRODUCTS : selected_in
    ADVICE_SESSIONS ||--o{ ADVICE_TURNS : records
    ADVICE_SESSIONS ||--o{ ADVICE_SESSION_CRITERIA : tracks
    ADVICE_TURNS ||--o{ ADVICE_SESSION_CRITERIA : updates
    PRODUCTS ||--o{ PRODUCT_FACTS : has
    EVIDENCE_SOURCES ||--o{ PRODUCT_FACTS : supports
    ADVICE_TURNS ||--o{ ADVICE_CITATIONS : contains
    PRODUCT_FACTS ||--o{ ADVICE_CITATIONS : cited_by
```

## Proposed Constraints

| Constraint | Purpose |
| --- | --- |
| `ADVICE_SESSIONS.shopper_ref` | Associates the session with the sender's identity within the Telegram chat. |
| `UNIQUE(session_id, position)` on `ADVICE_SESSION_PRODUCTS` | Preserves the order of submitted products. The API creates the session and saves at least one confirmed selection in the same transaction. |
| `UNIQUE(session_id, request_key)` on `ADVICE_TURNS` | Identifies a turn using the Telegram message ID. A retry of the same request reuses the stored turn. |
| `UNIQUE(session_id, criterion_key)` on `ADVICE_SESSION_CRITERIA` | Keeps one current value per criterion. `updated_in_turn_id` must reference a turn in the same session. |
| `outcome` is `answered`, `needs_clarification`, or `insufficient_evidence` | Clarification turns store `pending_field`. The next turn loads the pending question and confirmed criteria. |
| Each source version has its own ID | Facts and citations retain the exact source version used. `source_locator` identifies the location in a document or catalog field. |
| Cited facts must belong to products selected in the session | Keeps answers within the scope of the customer's selection. |
