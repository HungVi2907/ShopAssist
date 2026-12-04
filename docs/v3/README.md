# ShopAssist V3 — Advice on Selected Products

ShopAssist V3 uses a **Telegram bot** for customer interactions and testing. Customers send the IDs or links of products they are considering. ShopAssist matches each reference to a `product_id` in the store's catalog before answering questions or comparing products.

The design uses a single store catalog. Each session keeps the confirmed products, any pending question, and the customer's criteria. The bot opens a new session when the customer submits a different selection. A future storefront integration can call the same API with known `product_id` values.

V3 code, diagrams, Telegram messages, and tests use English. The project rationale and rollout are documented in the [Vietnamese proposal](proposal.md).

## Diagrams

| Diagram | Coverage |
| --- | --- |
| [Use Case Diagram](use-case.md) | Product questions, comparisons, and clarification through Telegram. |
| [Activity Diagram](activity.md) | From receiving selected products to answering with available evidence. |
| [Sequence Diagram](sequence.md) | Messages between the customer, Telegram bot, API, session store, and catalog. |
| [Data Flow Diagram](data-flow.md) | How product and conversation data move through ShopAssist. |
| [Conceptual ERD](erd-conceptual.md) | The main business entities and their relationships. |
| [Logical ERD](erd-logical.md) | The proposed PostgreSQL tables, keys, and relationships. |

## Advice Rules

- Use the exact model the customer selected. For comparisons, apply the same criteria to every selected model.
- Ask one specific question when the customer's answer can change the conclusion. For example, ask for the battery model when a customer asks whether a charger will work with it.
- Cite sources for important specifications and conclusions. When sources are incomplete or conflict, explain the uncertainty and share the facts that can be verified.

## Test Scenarios

| Telegram context | Customer message | Expected behavior |
| --- | --- | --- |
| No active session | `I'd like advice about this product: <catalog product URL>.` | Match the URL to an exact catalog product and open a session. |
| The Camelion BC-1012 charger is selected | `Will this charger work with my camera battery?` | Ask for the battery model and keep the selected charger for the next turn. |
| The bot has asked for the battery model | `The battery model is NP-FW50.` | Give a compatibility conclusion only when a source supports it for both exact models. |
| Two keyboards are selected | `Which of these is better for a quiet office?` | Compare noise-related facts for both models and identify any missing evidence. |

The design reuses the [`public.products` catalog table](../../database/migrations/001_create_product_knowledge_base.sql). The logical ERD identifies the proposed tables for advice sessions, product facts, and citations.
