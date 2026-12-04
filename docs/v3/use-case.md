# Use Case Diagram

Customers send the IDs or links of products they are considering through Telegram. The store provides catalog data and approved reference documents.

```mermaid
flowchart LR
    Shopper["«actor»<br/>Customer on Telegram"]
    Source["«actor»<br/>Store data source"]

    subgraph ShopAssist["ShopAssist V3"]
        direction TB
        Open(["Start a session with selected products"])
        Resolve(["Match IDs or links to catalog products"])
        Detail(["Ask about a product"])
        Compare(["Compare selected products"])
        Clarify(["Clarify customer criteria"])
        Verify(["Check facts against sources"])
        Publish(["Update product facts"])
    end

    Shopper --- Open
    Shopper --- Detail
    Shopper --- Compare
    Shopper --- Clarify
    Source --- Publish
    Open -. "«include»" .-> Resolve
    Detail -. "«include»" .-> Verify
    Compare -. "«include»" .-> Verify
    Clarify -. "«extend»" .-> Detail
    Clarify -. "«extend»" .-> Compare
```

`«include»` marks a required step in a use case. `«extend»` marks an action taken when the customer needs to provide more information. When product evidence is incomplete, ShopAssist explains what remains uncertain and cites the available sources.
