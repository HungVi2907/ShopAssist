# Activity Diagram

The flow starts when the customer sends product IDs or links through Telegram. ShopAssist verifies that every item resolves to `public.products` and belongs to one of the 3 supported categories (`Computers`, `Mobiles & Accessories`, `Watches`) before opening a session. Each turn uses `LLM Gateway` for structured turn understanding and grounded generation, guarded by runtime verification and a deterministic fallback.

```mermaid
flowchart TB
    Start((Start)) --> Choose["Send product IDs or links in Telegram"]
    Choose --> Resolve["Match references, check 1–5 items, 3 categories, and same-category comparison"]
    Resolve --> Valid{"All products identified and in scope?"}
    Valid -->|No| Reselect["Explain unresolved/out-of-scope items (keep any active session) and ask again"]
    Reselect --> Choose
    Valid -->|Yes| Open["Open a session with the confirmed product IDs"]
    Open --> HasQuestion{"Initial message includes a question?"}
    HasQuestion -->|Yes| Context["Load session criteria and active domain rubrics"]
    HasQuestion -->|No| Confirm["Confirm selected products"]
    Confirm --> Message["Customer asks a question or provides details"]
    Message --> Context
    Context --> Understand["Call LLM Gateway for turn understanding (retry once on error) and verify criteria"]
    Understand --> Missing{"Need a detail and under slot ask limit?"}
    Missing -->|Yes| Ask["Save pending_field and ask one specific question"]
    Ask --> Message
    Missing -->|No| Count{"How many products?"}
    Count -->|One| Detail["Load normalized product facts and interpretation rules"]
    Count -->|Two or more| Compare["Compare normalized facts, units, and trade-off pairs"]
    Detail --> PreCheck["Run deterministic pre-checks (compatibility, numeric/budget, source conflicts)"]
    Compare --> PreCheck
    PreCheck --> Generate["Call LLM Gateway to narrate verified findings and draft citations"]
    Generate --> Verify{"Valid schema and verified citations?"}
    Verify -->|Invalid or LLM error| Fallback["Build deterministic fallback from verified facts"]
    Fallback --> Save["Save turn, updated criteria, and citations"]
    Verify -->|Valid| Supported{"Does the evidence support a conclusion?"}
    Supported -->|Yes| Answer["Write conclusion with fact and rubric citations (answered)"]
    Supported -->|Incomplete or conflicting| Partial["Share verified facts, explain gap or conflict (insufficient_evidence)"]
    Answer --> Save
    Partial --> Save
    Save --> Return["Send the reply through Telegram"]
    Return --> Continue{"Another question?"}
    Continue -->|Yes| Message
    Continue -->|No| Finish((End))
```

If any submitted item belongs to the 13 out-of-scope catalog categories, exceeds the 5-product session limit, or mixes categories in a comparison, ShopAssist rejects opening the new session (while preserving any existing active session) and lists the 3 supported categories (`Computers`, `Mobiles & Accessories`, `Watches`). When a valid opening message also includes a question (1-shot open+ask), ShopAssist opens the session and executes Turn 1 in the same reply; otherwise it confirms the selected products first. Inside an active session, runtime queries only active (`is_active = TRUE`) evidence sources and domain rubrics. If `LLM Gateway` fails Task 1 (`Understand`) after one retry, the backend preserves prior session state and returns a retryable error; if the customer cannot supply a requested clarification detail or hits the ask limit (1–2 turns), the flow exits the clarification loop into `insufficient_evidence`. Before Task 2 (`Generate`), Python runs deterministic pre-checks (exact compatibility matching, numeric/budget evaluation, and cross-source conflict detection) and filters qualitative rubrics by `sub_domain` and available `fact_key`; if Task 2 fails or produces invalid citations, the backend builds a deterministic fallback directly from `PRODUCT_FACTS`.
