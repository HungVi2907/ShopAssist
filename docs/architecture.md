# ShopAssist architecture

The self-hosted recommendation flow serves both FastAPI clients and Telegram. Q1S extracts shopping intent and R3 selects catalog evidence for the response. Both use the same Ollama model through one LLM Gateway. [System overview](../README.md#architecture) · [Setup](../README.md#getting-started)

The validated configuration uses `LLM_GATEWAY_RUNTIME=ollama_experimental` with an eligible Ollama routing YAML. The native profile dispatches inference only to the configured Ollama endpoint. Cloud adapter code remains available for earlier configurations and experiments. [Development status](development_status.md)

## Boundaries and responsibilities

| Component | Responsibility | Source |
| --- | --- | --- |
| Telegram adapter | Receive private text updates, maintain chat/session IDs, call the backend, render cards | [Application](../src/shopassist/bot/application.py), [message handler](../src/shopassist/bot/handlers/messages.py), [HTTP client](../src/shopassist/bot/clients/recommendation.py) |
| FastAPI application | Allocate shared resources, validate HTTP payloads, trace requests, enforce pipeline deadlines | [Application lifecycle](../src/shopassist/api/main.py), [route](../src/shopassist/api/routes/recommendations.py), [schemas](../src/shopassist/api/schemas.py) |
| Recommendation orchestrator | Coordinate stages, stop on unsupported/failed inputs, enrich final catalog URLs/images, record session turns | [Orchestrator](../src/shopassist/api/services/orchestrator.py) |
| Query understanding | Extract shopping intent with Q1S and turn it into the v1 query contract | [Query engine](../src/shopassist/llm/query_understanding.py), [Intent transformation](../src/shopassist/llm/transformation.py) |
| LLM Gateway | Share one HTTPX client between Q1S and R3, verify the model tag and digest, and send native `/api/chat` requests with the caller's JSON Schema | [Native runtime](../src/shopassist/llm_gateway/native_runtime.py), [Ollama adapter](../src/shopassist/llm_gateway/adapters/ollama.py) |
| Price boundary adapter | Resolve supported strict/inclusive wording outside the v1 schema | [Adapter](../src/shopassist/api/price_adapter.py) |
| Preference representation | Normalize positive soft preferences and produce a BGE preference query/vector when applicable | [Service](../src/shopassist/preferences/service.py) |
| Hybrid retrieval | Apply constraints to dense and lexical candidates and combine ranks using RRF | [Hybrid service](../src/shopassist/retrieval/hybrid.py) |
| Reranking | Verify candidate contracts and apply the selected strategy; RRF pass-through is the API default | [Reranking service](../src/shopassist/reranking/core.py), [API configuration](../src/shopassist/api/config.py) |
| Grounded generation | Check candidate relevance, ask Ollama to select per-product facts, and assemble catalog-backed text and citations | [Recommendation service](../src/shopassist/recommendation/core.py), [Local generator](../src/shopassist/recommendation/local.py) |

The bot sends shopping text to FastAPI and renders the response. FastAPI owns all LLM and database calls.

## Telegram request sequence

```mermaid
sequenceDiagram
    autonumber
    actor User as Telegram user
    participant Bot as ShopAssist bot
    participant API as FastAPI
    participant Orch as Orchestrator
    participant GW as LLM Gateway
    participant Ollama as Self-hosted Ollama
    participant DB as PostgreSQL + pgvector

    User->>Bot: Shopping text via Telegram long polling
    Bot->>Bot: Validate private text, acquire chat lock, get session ID
    Note over User,Bot: Typing indicator while backend request runs
    Bot->>API: POST /api/v1/recommend
    API->>Orch: Validated request + request ID
    Orch->>Orch: Check unsupported exclusion wording
    alt Unsupported input detected by guard
        Orch-->>API: UNSUPPORTED_INTENT
    else Continue query parsing
        Orch->>GW: Q1S request with structured intent schema
        GW->>Ollama: POST /api/chat
        Ollama-->>GW: Structured intent or inference failure
        GW-->>Orch: Validated payload or failure
        Orch->>Orch: Transform to v1 result and check currency and price
        alt Invalid, unsupported, or clarification required
            Orch-->>API: Terminal status + explanation
        else Continue retrieval
            Orch->>Orch: Represent preferences and encode query
            Orch->>DB: Filtered dense search via hybrid service
            DB-->>Orch: Catalog candidates
            Orch->>Orch: TF-IDF search, metadata filters, RRF fusion, rerank
            alt No candidates or stage failure
                Orch-->>API: NO_RESULTS or stage failure status
            else Candidates available
                Orch->>Orch: Check relevance and build catalog evidence
                Orch->>GW: R3 request with per-product fact selection schema
                GW->>Ollama: POST /api/chat
                Ollama-->>GW: Fact selections or inference failure
                GW-->>Orch: Validated payload or failure
                alt Valid evidence selections
                    Orch->>Orch: Assemble response with catalog fields and quotations
                else Eligible generation failure
                    Orch->>Orch: Build deterministic catalog-based fallback
                end
                Orch->>DB: Batch lookup of final product URLs/images
                DB-->>Orch: Catalog presentation fields
                Orch->>Orch: Record session turn when session ID is provided
                Orch-->>API: Structured recommendation response
            end
        end
    end
    API-->>Bot: JSON response
    alt SUCCESS or DETERMINISTIC_FALLBACK with products
        Bot-->>User: Overview and HTML product cards via Telegram
        opt Product image available
            Bot-->>User: Attempt photo delivery
            Note over User,Bot: Use text cards if photo delivery fails
        end
    else Terminal business status
        Bot-->>User: Status explanation via Telegram
    end
```

The diagram groups backend stage services under the orchestrator and omits the Telegram cloud intermediary for readability. Any stage can stop the flow; for example, a preference encoding failure prevents database retrieval. HTTP schema errors (422), request deadlines (504), and transport failures are handled outside this business-status flow. The bot renders backend/connection errors through its error formatter.

## Retrieval and grounding contracts

1. **Constraint extraction and enforcement.** Q1S produces structured fields for intent, constraints, and preferences. The API checks currency and independently resolves price operators before retrieval. Exclusions can terminate the request under input and intent guards.
2. **Both retrieval paths enforce constraints.** Dense retrieval uses parameterized SQL predicates and pgvector cosine distance. TF-IDF cosine results are filtered against candidate metadata. RRF combines the two rank lists; their scores are not assumed to share a scale. The current implementation queries the database before lexical search.
3. **The query vector depends on preferences.** With positive soft preferences, retrieval uses the Phase 9 preference vector. With `NO_PREFERENCES`, the dense encoder embeds the base semantic query. Both use the 384-dimensional BGE embedding space.
4. **Reranking operates on retrieved candidates.** The default RRF mode preserves the fused ranking. Multi-signal, cross-encoder, and combined modes are alternatives; a cross-encoder is not a required step on every request.
5. **Generation selects evidence for ranked candidates.** R3 returns indices into the supplied catalog facts for each product. Python validates product ownership and assembles cited quotations with authoritative metadata. Each selection schema needs a matching fingerprint in the route evidence. [Native schema and evidence binding](phase18_5/architecture_and_integration.md#schema-and-evidence-binding)
6. **Presentation fields come from the catalog.** The backend looks up final product URLs/images and sanitizes URL schemes. The bot formats and escapes text and can use text cards when external images cannot be delivered.

See the [hybrid contract](phase10_hybrid_retrieval.md), [reranking contract](phase11_reranking_contract.md), and [recommendation contract](phase12_recommendation_contract.md) for stage-level detail.

## Resources, sessions, and deadlines

FastAPI lifespan setup allocates the database engine, TF-IDF index, dense query encoder, canonical product texts, stage services, session store, and shared Ollama Gateway. The Gateway verifies the pinned tag and digest via `GET /api/tags` at startup and closes its HTTP client at shutdown. A stale identity is checked again on demand before inference. The preference service shares the dense encoder.

The orchestrator offloads preference representation and reranking through `asyncio.to_thread`. Ollama and database calls use asynchronous interfaces. The hybrid service performs lexical scoring within its retrieval call, after the dense lookup.

The API pipeline deadline defaults to 90 seconds and the bot HTTP timeout to 95 seconds. The native profile allows one inference attempt per task. A successful recommendation uses one call for Q1S and one for R3. Requests that stop early can use fewer calls.

The backend [session store](../src/shopassist/api/session.py) holds bounded conversation history with TTL expiry in process memory. It does not feed history into query extraction. The [bot session manager](../src/shopassist/bot/session.py) maintains per-chat IDs and locks; `/reset` rotates the ID. Multiple workers would have separate state. Contextual follow-up reformulation and distributed sessions remain deferred.

## Failure and readiness boundaries

| Boundary | Current behavior |
| --- | --- |
| Unsupported/ambiguous input | Stop before unsupported constraints enter retrieval; return a business status or request clarification |
| Query understanding unavailable | Stop the pipeline; generation fallback cannot replace query extraction |
| Embedding/database/retrieval failure | Return the relevant failure status; do not generate recommendations from unavailable candidates |
| No matching candidates | Return `NO_RESULTS` |
| Ollama generation unavailable or invalid | Return catalog-based `DETERMINISTIC_FALLBACK` when the upstream and relevance checks pass and the request still has time |
| Grounding validation | Verify evidence ownership and assemble citations from catalog text |
| External image delivery failure | Fall back to text cards |
| Health probes | Liveness checks the process. Readiness reports database and asset status, cached Ollama identity, route eligibility, and transport health without running inference. |

Catalog-backed API and Telegram runs are documented in [Phase 18.6 API results](phase18_6/api_integration_report.md) and [Phase 18.7 Telegram results](phase18_7/telegram_integration_report.md). For model checks, route evidence, and startup commands, see the [operator runbook](phase18_7/operator_runbook.md).
