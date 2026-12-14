# Conceptual ERD

Each advice session holds one or more products from the **3 supported categories** (`Computers`, `Mobiles & Accessories`, `Watches`), identified from IDs or links sent through Telegram. Grounded answers link claims to **Tier 1 product facts** (scoped to selected products) and **Tier 2 domain rubrics** (curated, versioned buying guidance).

```mermaid
erDiagram
    direction LR

    ADVICE_SESSION["Advice session"]
    SELECTED_PRODUCT["Selected product"]
    PRODUCT["Product"]
    PRODUCT_PROFILE["Product profile"]
    ADVICE_TURN["Advice turn"]
    SHOPPER_CRITERION["Customer criterion"]
    PRODUCT_FACT["Product fact"]
    EVIDENCE_SOURCE["Evidence source"]
    DOMAIN_RUBRIC["Domain rubric"]
    CITATION["Citation"]

    ADVICE_SESSION ||--|{ SELECTED_PRODUCT : contains
    PRODUCT ||--o{ SELECTED_PRODUCT : selected_in
    ADVICE_SESSION ||--o{ ADVICE_TURN : records
    ADVICE_SESSION ||--o{ SHOPPER_CRITERION : tracks
    ADVICE_TURN ||--o{ SHOPPER_CRITERION : updates
    PRODUCT ||--o| PRODUCT_PROFILE : classified_as
    PRODUCT ||--o{ PRODUCT_FACT : has
    EVIDENCE_SOURCE ||--o{ PRODUCT_FACT : supports
    EVIDENCE_SOURCE ||--o{ DOMAIN_RUBRIC : backs
    ADVICE_TURN ||--o{ CITATION : contains
    PRODUCT_FACT ||--o{ CITATION : cited_by
    DOMAIN_RUBRIC ||--o{ CITATION : guides
```

- **Product profile:** Links an in-scope `Product` to its `sub_domain` (e.g., `laptop_battery`, `keyboard`, `watch`) so the engine loads only applicable Tier 2 `Domain rubric` rows.
- **Tier 1 — Product fact:** Belongs to a specific `Product` (within `Computers`, `Mobiles & Accessories`, or `Watches`) and an `Evidence source` (e.g., `catalog_record` or `manufacturer_doc`). Includes both normalized specifications and materialized core catalog fields (`discounted_price`, `retail_price`, `brand`, `rating`). For example, the `4D Lenovo IdeaPad L08O6D02 6 Cell Laptop Battery` catalog record supplies `Number Of Cells = 6` and `Designed For = ...`, while `ACM TEM1161` supplies `Type = Tempered Glass`.
- **Tier 2 — Domain rubric:** Belongs to one of the 3 supported categories (or sub-domains) and an approved `Evidence source` (`domain_guide`). It defines `clarification_slot`, `interpretation_rule`, and `tradeoff_pair` guidance authored offline.
- **Customer criterion:** Represents a user constraint or context such as a laptop model, intended use, or budget. A turn records a pending question when a `clarification_slot` requires customer input.
- **Citation:** Links a claim in an answer either to a `Product fact` (for product-specific specifications) or to a `Domain rubric` (for domain interpretation or trade-off guidance). Clarification turns and turns with insufficient evidence may have zero citations.
