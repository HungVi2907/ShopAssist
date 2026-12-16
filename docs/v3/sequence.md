# Sequence Diagram

The Telegram bot forwards product IDs or links and identifies the sender within the chat. The API verifies each `product_id` and checks that it belongs to the 3 supported categories (`Computers`, `Mobiles & Accessories`, `Watches`) before opening a session. For each turn, the API uses `LLM Gateway` for structured turn understanding and grounded advice generation, followed by backend citation verification and deterministic fallback if needed.

```mermaid
sequenceDiagram
    actor Shopper as Customer
    participant Bot as Telegram Bot
    participant API as ShopAssist API
    participant Session as Advice session store
    participant Knowledge as Catalog, facts & domain rubrics
    participant GW as LLM Gateway → Modal vLLM (Qwen2.5-7B-Instruct)

    Shopper->>Bot: Send product IDs or links
    Bot->>API: Request a session with product references and sender identity
    API->>Knowledge: Look up referenced products, check 1–5 items, 3 categories, and same-category comparison
    Knowledge-->>API: Return matching records, categories, and sub_domains
    alt One or more products are unresolved, >5 items, mixed-category, or outside 3 categories
        API-->>Bot: Report invalid or out-of-scope items (keep any existing active session)
        Bot-->>Shopper: Identify unclear/unsupported items and list the 3 supported categories
    else All products are identified and in scope
        API->>Session: Save the session and product IDs
        Session-->>API: session_id
        alt Message has product IDs/links only
            API-->>Bot: session_id and confirmed products
            Bot-->>Shopper: Confirm the selected products
        else Message includes both product IDs/links and a question (1-shot)
            Note over API,GW: Execute Turn 1 immediately in the same request and return session confirmation + reply
        end
        loop Each turn in the session (or Turn 1 in 1-shot)
            opt Follow-up turn
                Shopper->>Bot: Ask a question or reply to a clarification
                Bot->>API: session_id, request_key, and message
            end
            API->>Session: Check access, idempotency, and load context
            Session-->>API: Session context (or stored turn on retry)
            break Session expired or inaccessible
                API-->>Bot: Request a new session
                Bot-->>Shopper: Ask the customer to open a new session
            end
            API->>Knowledge: Load sub_domain and active clarification_slots (is_active = TRUE)
            Knowledge-->>API: Applicable clarification_slots
            API->>GW: Turn understanding (message, context, clarification_slots)
            GW-->>API: Structured intent & extracted criteria JSON (retry once on schema/timeout error)
            opt Turn understanding fails after retry
                API-->>Bot: Retryable error (prior session state preserved)
                Bot-->>Shopper: Ask the customer to resend the message
            end
            API->>API: Verify extracted criteria against customer message
            alt A customer detail is needed and under slot ask limit (1–2 turns)
                API->>Session: Save turn (needs_clarification) and pending_field
                API-->>Bot: Clarification question
            else Product evidence can be checked (or user cannot supply detail)
                API->>Knowledge: Load active normalized product_facts and approved domain_rubrics (is_active = TRUE)
                Knowledge-->>API: Facts, units, rubrics, sources, and revisions
                API->>API: Run deterministic pre-checks (compatibility, budget/numeric, source conflicts) and filter qualitative rubrics by sub_domain & fact_key
                API->>GW: Grounded generation (facts, verified_findings, conflicts, rubrics, criteria)
                GW-->>API: Structured claims, citations & draft reply (or error)
                API->>API: Validate schema, product scope, and citations
                opt Generation error or invalid citation
                    API->>API: Build deterministic fallback from verified product_facts
                end
                API->>Session: Save turn (answered or insufficient_evidence), criteria, and citations
                API-->>Bot: Verified reply (or deterministic fallback) with citations
            end
            Bot-->>Shopper: Send the reply through Telegram
        end
    end
```

The bot derives `request_key` from the Telegram message ID. The API returns the stored turn when it receives the same `request_key` again in the session, or returns a conflict if the same key is reused with different message content.
