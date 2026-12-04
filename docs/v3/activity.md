# Activity Diagram

The flow starts when the customer sends product IDs or links through Telegram. Replies to clarification questions stay in the same session and keep the selected products.

```mermaid
flowchart TB
    Start((Start)) --> Choose["Send product IDs or links in Telegram"]
    Choose --> Resolve["Match each reference to a catalog product"]
    Resolve --> Valid{"All products identified?"}
    Valid -->|No| Reselect["Ask for a clearer ID or link"]
    Reselect --> Choose
    Valid -->|Yes| Open["Open a session with the confirmed product IDs"]
    Open --> Message["Customer asks a question or provides details"]
    Message --> Context["Load the session and check the criteria"]
    Context --> Missing{"Need a detail from the customer?"}
    Missing -->|Yes| Ask["Save and ask one specific question"]
    Ask --> Message
    Missing -->|No| Count{"How many products?"}
    Count -->|One| Detail["Check the product facts"]
    Count -->|Two or more| Compare["Compare using the same criteria"]
    Detail --> Supported{"Does the evidence support a conclusion?"}
    Compare --> Supported
    Supported -->|Yes| Answer["Write a conclusion and cite sources"]
    Supported -->|Incomplete or conflicting| Partial["Share verified facts and explain uncertainty"]
    Answer --> Save["Save the turn and citations"]
    Partial --> Save
    Save --> Return["Send the reply through Telegram"]
    Return --> Continue{"Another question?"}
    Continue -->|Yes| Message
    Continue -->|No| Finish((End))
```

A clarification might ask for a device model or a purchase priority. When a source omits a specification, the reply identifies the detail that still needs verification.
