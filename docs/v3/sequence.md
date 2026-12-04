# Sequence Diagram

The Telegram bot forwards product IDs or links and identifies the sender within the chat. The API opens a session after resolving each `product_id`. The bot uses that `session_id` for follow-up messages.

```mermaid
sequenceDiagram
    actor Shopper as Customer
    participant Bot as Telegram Bot
    participant API as ShopAssist API
    participant Session as Advice session store
    participant Catalog as Catalog and product facts

    Shopper->>Bot: Send product IDs or links
    Bot->>API: Request a session with product references and sender identity
    API->>Catalog: Look up the referenced products
    Catalog-->>API: Return matching records
    alt One or more products are unresolved
        API-->>Bot: Request a clearer ID or link
        Bot-->>Shopper: Identify the unclear item and ask for the list again
    else All products are identified
        API->>Session: Save the session and product IDs
        Session-->>API: session_id
        API-->>Bot: session_id and confirmed products
        Bot-->>Shopper: Confirm the selected products
        loop Each turn in the session
            Shopper->>Bot: Ask a question or reply to a clarification
            Bot->>API: session_id, request_key, and message
            API->>Session: Check access and load context
            Session-->>API: Session context
            break Session expired or inaccessible
                API-->>Bot: Request a new session
                Bot-->>Shopper: Ask the customer to open a new session
            end
            API->>API: Check criteria against the customer's message
            alt A customer detail is needed
                API->>Session: Save the turn and pending field
                API-->>Bot: Clarification question
            else The product evidence can be checked
                API->>Catalog: Load relevant facts for the product IDs
                Catalog-->>API: Facts, sources, and source versions
                API->>API: Check the facts and draft a reply
                API->>Session: Save the turn, updated criteria, and citations
                API-->>Bot: Answer with sources or explain the evidence gap
            end
            Bot-->>Shopper: Send the reply through Telegram
        end
    end
```

The bot derives `request_key` from the Telegram message ID. The API returns the stored reply when it receives the same request again in the session.
