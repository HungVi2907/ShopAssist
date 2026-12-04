# Data Flow Diagram — Level 1

Telegram carries customer messages, product IDs or links, and the sender's identity within the chat. The ShopAssist bot receives the messages, and the API stores the `product_id` values confirmed against the catalog. Each follow-up uses the `session_id`, `request_key`, and message text.

```mermaid
flowchart LR
    E1["E1 · Customer on Telegram"]
    E2["E2 · Store data source"]

    subgraph Boundary["ShopAssist V3"]
        P1(("1.0<br/>Receive messages<br/>and validate sessions"))
        P2(("2.0<br/>Identify questions<br/>and criteria"))
        P3(("3.0<br/>Check facts<br/>and write replies"))
        P4(("4.0<br/>Normalize<br/>product data"))

        D1[("D1 · Catalog<br/>public.products")]
        D2[("D2 · Facts and sources")]
        D3[("D3 · Sessions, turns,<br/>and citations")]
    end

    E1 -->|"Product IDs or links, messages"| P1
    P1 -->|"Product references to look up"| D1
    D1 -->|"Product records"| P1
    P1 -->|"New session and selected products"| D3
    D3 -->|"Session owner and expiration"| P1
    P1 -->|"Product confirmation or request for clearer references"| E1
    P1 -->|"Message and validated session"| P2
    D3 -->|"Products, criteria, and pending question"| P2
    P2 -->|"Clarification question"| E1
    P2 -->|"Clarification turn and customer criteria"| D3
    P2 -->|"Products and advice criteria"| P3
    P3 -->|"Product IDs and requested facts"| D2
    D2 -->|"Facts and source references"| P3
    P3 -->|"Reply and citations"| E1
    P3 -->|"Advice turn, criteria, and citations"| D3
    E2 -->|"Catalog records and approved documents"| P4
    P4 -->|"Normalized product records"| D1
    P4 -->|"Facts and versioned sources"| D2
```

D1 uses the [existing catalog](../../database/migrations/001_create_product_knowledge_base.sql). The [logical ERD](erd-logical.md) maps the proposed stores D2 and D3 to PostgreSQL tables.
