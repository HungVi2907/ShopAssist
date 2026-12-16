# Data Flow Diagram — Level 1

Telegram carries customer messages, product IDs or links, and the sender's identity within the chat. Process `1.0` validates product references against `public.products` and enforces the 3 supported categories (`Computers`, `Mobiles & Accessories`, `Watches`) before opening a session. Processes `2.0` and `3.0` invoke `LLM Gateway` (`E3`) with constrained JSON schemas, while `3.0` verifies citations and applies deterministic fallback when needed. Process `4.0` represents the offline knowledge ingestion and normalization pipeline for the 3 supported categories.

```mermaid
flowchart LR
    E1["E1 · Customer on Telegram"]
    E2["E2 · Store data & domain curator"]
    E3["E3 · LLM Gateway → Modal vLLM (Qwen2.5-7B-Instruct)"]

    subgraph Boundary["ShopAssist V3"]
        P1(("1.0<br/>Receive messages,<br/>check 3-category scope,<br/>validate sessions"))
        P2(("2.0<br/>Identify questions,<br/>criteria, and slots"))
        P3(("3.0<br/>Generate, verify,<br/>and fallback replies"))
        P4(("4.0<br/>Normalize facts and<br/>curate domain knowledge"))

        D1[("D1 · Catalog<br/>public.products")]
        D2[("D2 · Product profiles,<br/>facts, and sources")]
        D3[("D3 · Sessions, turns,<br/>and citations")]
        D4[("D4 · Domain rubrics<br/>and guides")]
    end

    E1 -->|"Product IDs or links, messages"| P1
    P1 -->|"Product references to look up"| D1
    D1 -->|"Product records and categories"| P1
    P1 -->|"New session and selected products"| D3
    D3 -->|"Session owner, expiration, and stored turns"| P1
    P1 -->|"Confirmation, unclear reference, or out-of-scope notice"| E1
    P1 -->|"Message and validated session"| P2
    D3 -->|"Products, criteria, and pending_field"| P2
    D4 -->|"Clarification slots"| P2
    P2 -->|"Message, context, and clarification slots"| E3
    E3 -->|"Structured intent and extracted criteria"| P2
    P2 -->|"Clarification question"| E1
    P2 -->|"Clarification turn and customer criteria"| D3
    P2 -->|"Products and advice criteria"| P3
    D4 -->|"Interpretation rules and trade-offs"| P3
    P3 -->|"Product IDs and requested facts"| D2
    D2 -->|"Normalized facts, units, and source revisions"| P3
    P3 -->|"Scoped facts, rubrics, and criteria"| E3
    E3 -->|"Structured claims, citations, and draft reply"| P3
    P3 -->|"Verified reply or deterministic fallback"| E1
    P3 -->|"Advice turn, criteria, and citations"| D3
    E2 -->|"3-category catalog records, approved docs, domain guides"| P4
    D1 -->|"3-category catalog records (price, brand, specs)"| P4
    P4 -->|"Product profiles, normalized facts, and versioned sources"| D2
    P4 -->|"Versioned rubrics and spec aliases"| D4
```

D1 reuses the [existing catalog](../../database/migrations/001_create_product_knowledge_base.sql). The [logical ERD](erd-logical.md) maps D2, D3, and D4 to the proposed PostgreSQL tables (`PRODUCT_PROFILES`, `EVIDENCE_SOURCES`, `PRODUCT_FACTS`, `DOMAIN_RUBRICS`, `ADVICE_SESSIONS`, `ADVICE_SESSION_PRODUCTS`, `ADVICE_TURNS`, `ADVICE_SESSION_CRITERIA`, and `ADVICE_CITATIONS`).
