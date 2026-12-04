# Conceptual ERD

Each advice session has one or more products identified from IDs or links sent through Telegram. A product claim can cite one or more facts from store sources.

```mermaid
erDiagram
    direction LR

    ADVICE_SESSION["Advice session"]
    SELECTED_PRODUCT["Selected product"]
    PRODUCT["Product"]
    ADVICE_TURN["Advice turn"]
    SHOPPER_CRITERION["Customer criterion"]
    PRODUCT_FACT["Product fact"]
    EVIDENCE_SOURCE["Evidence source"]
    CITATION["Citation"]

    ADVICE_SESSION ||--|{ SELECTED_PRODUCT : contains
    PRODUCT ||--o{ SELECTED_PRODUCT : selected_in
    ADVICE_SESSION ||--o{ ADVICE_TURN : records
    ADVICE_SESSION ||--o{ SHOPPER_CRITERION : tracks
    ADVICE_TURN ||--o{ SHOPPER_CRITERION : updates
    PRODUCT ||--o{ PRODUCT_FACT : has
    EVIDENCE_SOURCE ||--o{ PRODUCT_FACT : supports
    ADVICE_TURN ||--o{ CITATION : contains
    PRODUCT_FACT ||--o{ CITATION : cited_by
```

- A **customer criterion** can be a battery model, an intended use, or a requirement such as low noise. The turn records a pending question when the bot needs to clarify a criterion.
- A **product fact** belongs to a specific product and source. The Camelion BC-1012 catalog record supplies the fact `Type = Battery Charger`.
- A **citation** links a claim in an answer to a product fact. Clarification turns and turns with insufficient evidence may have zero citations.
