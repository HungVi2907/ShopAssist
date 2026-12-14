# Use Case Diagram

Customers send the IDs or links of products they are considering through Telegram. ShopAssist resolves each reference, checks that every item belongs to the 3 supported categories (`Computers`, `Mobiles & Accessories`, `Watches`), and rejects out-of-scope items before opening a session.

```mermaid
flowchart LR
    Shopper["«actor»<br/>Customer on Telegram"]
    Source["«actor»<br/>Store data & domain curator"]

    subgraph ShopAssist["ShopAssist V3"]
        direction TB
        Open(["Start a session with selected products"])
        Resolve(["Match IDs/links and check 3 supported categories"])
        Detail(["Ask about a product"])
        Compare(["Compare selected products"])
        Clarify(["Clarify customer criteria"])
        Interpret(["Apply domain rules and trade-offs"])
        Verify(["Verify facts, citations, and domain rules"])
        Publish(["Ingest product facts and domain rubrics"])
    end

    Shopper --- Open
    Shopper --- Detail
    Shopper --- Compare
    Shopper --- Clarify
    Source --- Publish
    Open -. "«include»" .-> Resolve
    Detail -. "«include»" .-> Verify
    Compare -. "«include»" .-> Verify
    Detail -. "«extend»" .-> Interpret
    Compare -. "«include»" .-> Interpret
    Clarify -. "«extend»" .-> Detail
    Clarify -. "«extend»" .-> Compare
```

`«include»` marks a required step in a use case. `«extend»` marks an action taken conditionally—such as asking a decisive `clarification_slot` question when customer context is missing, or applying `interpretation_rules` when explaining technical specs. Products outside `Computers`, `Mobiles & Accessories`, and `Watches` are rejected during `Match IDs/links and check 3 supported categories`. Comparisons always include `Apply domain rules and trade-offs` to evaluate `tradeoff_pairs` on shared criteria and normalized units. When product evidence is incomplete or conflicting, ShopAssist explains what remains uncertain and cites the available sources.
