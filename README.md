# ShopAssist

![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![Pydantic v2](https://img.shields.io/badge/Pydantic-v2-E92063?style=flat-square&logo=pydantic&logoColor=white)
![Telegram](https://img.shields.io/badge/Telegram-26A5E4?style=flat-square&logo=telegram&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![pgvector](https://img.shields.io/badge/pgvector-Vector_Search-4169E1?style=flat-square)

![Ollama](https://img.shields.io/badge/Ollama-Self--hosted_LLM-1C1C1C?style=flat-square&logo=ollama&logoColor=white)
![PyTorch](https://img.shields.io/badge/PyTorch-EE4C2C?style=flat-square&logo=pytorch&logoColor=white)
![Sentence Transformers](https://img.shields.io/badge/Sentence_Transformers-FFD21E?style=flat-square&logo=huggingface&logoColor=black)
![scikit-learn](https://img.shields.io/badge/scikit--learn-F7931E?style=flat-square&logo=scikitlearn&logoColor=white)

Conversational product recommendations with structured query understanding, hybrid retrieval, and evidence-grounded explanations.

[Architecture](#architecture) · [Tech stack](#tech-stack) · [Getting started](#getting-started) · [API usage](#rest-api) · [Learning guides](docs/learning/README.md)

ShopAssist is an educational AI engineering prototype. It turns shopping requests such as **“running shoes under 2000 INR”** into catalog recommendations by combining structured query extraction, explicit constraint filtering, lexical and vector search, and response validation. FastAPI serves direct API clients and a Telegram bot. Both query understanding and recommendation generation run on a self-hosted Ollama model, with no cloud LLM credentials or fallback in this configuration.

The source dataset contains approximately 20,000 Flipkart products; the prepared catalog contains **8,405 products across 16 categories**, with prices in **Indian rupees (INR)**.

> **Validation on 2026-11-27.** The supervised self-hosted prototype ran all 16 planned Telegram cases. Six requests, including a repeat, returned recommendations with two Ollama inference calls each. Production readiness is pending. [Telegram results](docs/phase18_7/telegram_integration_report.md) · [Experimental acceptance](docs/phase18_7/experimental_acceptance_report.md) · [Development status](docs/development_status.md)

## Contents

- [Features and current status](#features-and-current-status)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Getting started](#getting-started)
- [Usage](#usage)
- [Testing](#testing)
- [Evaluation and limitations](#evaluation-and-limitations)
- [Project structure](#project-structure)
- [Documentation and roadmap](#documentation-and-roadmap)

## Features and current status

| Capability | Current behavior |
| --- | --- |
| Query understanding | Q1S extracts shopping intent, hard constraints, and soft preferences through Ollama. FastAPI validates the result before retrieval. |
| Constraint handling | Category, brand, price, and rating filters; a separate adapter resolves supported strict/inclusive price wording. Ambiguous price boundaries require clarification. |
| Hybrid retrieval | TF-IDF cosine search and BGE dense retrieval through PostgreSQL/pgvector, combined with Reciprocal Rank Fusion (RRF). |
| Reranking | RRF pass-through by default; multi-signal, cross-encoder, and combined modes are configurable. |
| Grounded recommendations | R3 uses Ollama to select evidence for ranked products. The backend validates those selections and assembles responses with catalog values and citations. Eligible generation failures can return a deterministic catalog-based fallback. |
| REST API | Validated requests, health probes, request tracing, stage latency metadata, and bounded in-memory session history. |
| Telegram interface | Private text chats, HTML product cards, catalog links/images, typing indicators, and `/start`, `/help`, `/reset` commands. |
| Evaluation | Versioned AI-Silver benchmark, retrieval/reranking metrics, and LLM-as-a-Judge tooling. Silver judgments are AI-generated, not human gold labels. |

## Architecture

### System overview

```mermaid
graph LR
    User["Telegram user"]
    Cloud["Telegram Bot API"]
    Bot["Telegram bot - long polling / HTTPX"]
    Client["API client / Swagger UI"]
    subgraph Backend["Backend services"]
        API["FastAPI backend"]
        Pipeline["Recommendation orchestrator"]
        Gateway["Shared LLM Gateway"]
        Session["In-memory session history"]
        Assets["TF-IDF index, product texts, BGE model"]
    end
    DB[("PostgreSQL + pgvector")]
    Ollama["Self-hosted Ollama<br/>Qwen2.5 1.5B Instruct"]
    User <--> Cloud
    Cloud <--> Bot
    Bot -->|HTTP / JSON| API
    API --> Bot
    Client -->|HTTP / JSON| API
    API --> Client
    API <--> Pipeline
    Pipeline <--> Session
    Assets --> Pipeline
    Pipeline -->|Catalog reads / vector search| DB
    DB --> Pipeline
    Pipeline <-->|Query extraction and evidence selection| Gateway
    Gateway <-->|Native POST /api/chat| Ollama
```

The bot handles presentation and calls the API; database access and AI orchestration belong to the backend. Session history is stored for tracking, but is not currently used to reformulate follow-up questions.

### Recommendation pipeline

```mermaid
flowchart TD
    Input["Shopping request"] --> Parse["Input guards + Ollama query understanding (Q1S)"]
    Parse --> Price["Currency check + price boundary adapter"]
    Price --> Pref["Preference representation<br/>BGE query encoding"]
    Pref --> Dense["Dense search<br/>SQL constraint filters + pgvector"]
    Pref --> Lexical["TF-IDF search<br/>Metadata constraint filters"]
    Dense --> Fusion["RRF candidate fusion"]
    Lexical --> Fusion
    Fusion --> Rank["Candidate verification + reranking<br/>Default: RRF pass-through"]
    Rank --> Evidence["Top-K catalog evidence"]
    Evidence --> Generate["Ollama evidence selection (R3)"]
    Generate --> Validate["Validate selections + assemble catalog-backed response"]
    Generate -->|"Eligible generation failure"| Fallback["Deterministic catalog-based fallback"]
    Validate --> Response["Enrich catalog URLs/images + return JSON"]
    Fallback --> Response
    Parse -->|"Invalid / clarification / unsupported"| Stop["Return terminal status"]
    Price -->|"Unsupported currency / ambiguous bounds"| Stop
    Fusion -->|"No candidates"| Stop
```

The branches describe retrieval inputs; the implementation currently executes the dense database lookup before lexical search. Other stage failures also return terminal statuses. With no soft preferences, retrieval encodes the base semantic query. See [architecture details and the Telegram sequence diagram](docs/architecture.md) for contracts, failure paths, and source links.

## Tech stack

| Layer | Technology |
| --- | --- |
| Language and API | Python 3.10+, FastAPI, Pydantic v2, Uvicorn |
| Telegram and HTTP | `python-telegram-bot`, HTTPX |
| Query understanding and recommendation generation | Ollama Native API via one shared LLM Gateway, using `qwen2.5:1.5b-instruct-local` |
| Embeddings | `BAAI/bge-small-en-v1.5`, 384 dimensions, Sentence Transformers / PyTorch |
| Search and storage | scikit-learn TF-IDF, PostgreSQL + pgvector, SQLAlchemy / psycopg |
| Optional neural reranking | `cross-encoder/ms-marco-MiniLM-L2-v2` |
| Data and tests | pandas, PyArrow/Parquet, pytest |

Python dependencies are declared in [pyproject.toml](pyproject.toml).

## Getting started

### 1. Install the local environment

Run commands from the repository root. Use Python 3.10 or newer, Ollama with the project's pinned Qwen model, and PostgreSQL with pgvector (the project uses Supabase). Loopback Ollama inference can run offline once the model is provisioned. Initial downloads and access to Telegram or hosted PostgreSQL require network connectivity.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e .
python -m pip install uvicorn pytest pytest-asyncio jsonschema
```

On Linux/macOS, replace the activation command with `source .venv/bin/activate`. If PowerShell blocks activation, use `.\.venv\Scripts\python.exe` in place of `python` for subsequent commands.

Install Uvicorn to serve the API and pytest, pytest-asyncio, and jsonschema for the guarded tests. Saved TF-IDF artifacts may require the scikit-learn version used to build them. Rebuild the index when changing versions. [Phase 13 Windows dependency notes](docs/phase13_runtime.md)

### 2. Configure the environment

Copy [.env.example](.env.example) to `.env` if you do not already have a local configuration, then replace its placeholders. Keep credentials out of version control.

| Variable | Purpose / repository default |
| --- | --- |
| `SUPABASE_DB_URL` | PostgreSQL connection URL for the catalog and pgvector search |
| `LLM_GATEWAY_ENABLED` | Set to `true` |
| `LLM_GATEWAY_RUNTIME` | Set to `ollama_experimental`, the name of the self-hosted profile in the code |
| `LLM_GATEWAY_CONFIG_PATH` | Path to the Ollama routing YAML. Use a YAML with current experimental route evidence to run recommendations. |
| `LLM_GATEWAY_AUTO_FAILOVER` | Set to `false` |
| `LLM_GATEWAY_MAX_ATTEMPTS_PER_TASK` | Set to `1` |
| `API_HOST` / `API_PORT` | `127.0.0.1` / `8000` |
| `API_RERANKING_METHOD` | `RRF`; alternatives: `MULTI_SIGNAL`, `CROSS_ENCODER`, `COMBINED` |
| `TELEGRAM_BOT_TOKEN` | Needed only when running the bot |
| `SHOPASSIST_API_URL` | Bot backend URL; default `http://127.0.0.1:8000` |

The selected YAML defines the Ollama endpoint, model tag, digest, and inference options for both stages. Loopback Ollama requires no LLM API key. The checked-in YAML is a disabled template. See [Start Ollama, the backend, and the bot](#4-start-ollama-the-backend-and-the-bot) to select a runnable configuration.

### 3. Prepare the catalog and search assets

If you already have the prepared catalog, populated database, and matching TF-IDF index, continue to startup. Otherwise, these commands reproduce the data pipeline from the source CSV:

```powershell
python scripts/download_dataset.py
python scripts/select_categories.py
python scripts/clean_dataset.py
python scripts/generate_product_embeddings.py
python scripts/build_tfidf_baseline.py
```

Embedding generation constructs canonical `retrieval_text` when absent and writes `data/processed/products.parquet`. It may download the BGE model on first use. The TF-IDF builder writes `data/processed/tfidf/`.

Provision and load your configured project database, then create the search indexes. These commands create schema/index objects and write catalog rows:

```powershell
python scripts/provision_supabase.py
python scripts/ingest_products.py
python scripts/create_product_indexes.py
python scripts/validate_product_knowledge_base.py
```

The backend expects the Parquet catalog, fitted TF-IDF artifacts, BGE model access/cache, and populated `public.products` table to describe the same catalog. See [embedding generation](docs/phase5_5_batch_embedding_generation.md), [database provisioning](docs/phase5_4_supabase_provisioning.md), and [ingestion](docs/phase5_6_database_ingestion.md) for validation and recovery details.

### 4. Start Ollama, the backend, and the bot

Start the Ollama service if needed (`ollama serve`) and verify that the project's custom model is present:

```powershell
ollama list
Invoke-RestMethod http://127.0.0.1:11434/api/tags
```

The pre-provisioned tag `qwen2.5:1.5b-instruct-local` must match the digest in the routing YAML. [Ollama YAML](config/llm_gateway_ollama_experimental.yaml) · [Model identity and settings](docs/phase18_1/audit_and_evaluation.md#ollama-and-hardware)

With the catalog assets ready, point `LLM_GATEWAY_CONFIG_PATH` at your approved local YAML. For a fresh experimental configuration, use the runbook to generate route evidence tied to the model and catalog schemas. The evidence expires after 24 hours. Keep the YAML and its companion files together. [Operator runbook](docs/phase18_7/operator_runbook.md#verify-and-authorize-the-experimental-runtime)

With the Python environment active, start one FastAPI process:

```powershell
python -m shopassist.api.main
```

Open [Swagger UI](http://127.0.0.1:8000/docs). Probe readiness with:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
```

For the self-hosted profile, readiness reports database and local asset status plus `ollama_identity`, `ollama_routes`, and `ollama_transport`. Use the recommendation request below to exercise inference. `/api/v1/health/live` checks the API process.

For Telegram, configure `TELEGRAM_BOT_TOKEN`, activate the same Python environment in a separate terminal, and run:

```powershell
python -m shopassist.bot.main
```

The bot uses long polling and does not need a public webhook URL. Run one polling process per bot token.

## Usage

### REST API

```powershell
$payload = @{
    query = "running shoes under 2000 INR"
    top_k = 3
    language = "en"
    session_id = "demo-session"
} | ConvertTo-Json

Invoke-RestMethod -Method Post `
    -Uri http://127.0.0.1:8000/api/v1/recommend `
    -ContentType "application/json" -Body $payload
```

Requests accept `query` (1–500 characters), `top_k` (1–20), `language` (`auto`, `en`, `vi`), and an optional `session_id`. The Ollama generation route handles one to five candidates and requires evidence for the exact selection schema. The example uses the Phase 18.7 smoke test with `top_k = 3`. Responses contain `request_id`, `status`, `overview`, `products`, `metadata`, and `usage`. Product entries can include catalog URLs, images, and cited evidence.

| Endpoint | Purpose |
| --- | --- |
| `POST /api/v1/recommend` | Recommendations; `/recommend` is a compatibility alias |
| `GET /api/v1/health` | Component readiness and configuration indicators |
| `GET /api/v1/health/live` | Process liveness |
| `GET /docs` | Interactive API documentation |

Inspect the business `status` even after HTTP 200: it can indicate `SUCCESS`, `DETERMINISTIC_FALLBACK`, `CLARIFICATION_REQUIRED`, `NO_RESULTS`, or an unsupported/failed request. Request schema errors return HTTP 422; pipeline deadlines can return HTTP 504. See the [API contract](docs/phase15_api_contract.md) and [current response schemas](src/shopassist/api/schemas.py).

### Telegram and CLI

In a private chat with your configured bot, use `/start`, `/help`, or `/reset`, then send a self-contained shopping request such as `running shoes under 2000 INR`. `/reset` rotates the session ID; previous backend history expires under the configured session TTL.

For individual components:

```powershell
python scripts/search_tfidf.py --query "wireless bluetooth keyboard" --top-k 5
python scripts/search_semantic.py --query "running shoes" --top-k 5
```

TF-IDF search uses local artifacts. Semantic search also needs the database and BGE model. Use the REST API example to exercise self-hosted query understanding and generation together.

## Testing

Run the guarded regression suite for the backend, bot, and Ollama integration:

```powershell
python data/interim/phase18_7/run_offline_regression.py
```

The Phase 18.7 run recorded **791 passes** and one existing mock warning. Actual Telegram requests exercised both Ollama stages and real catalog retrieval. Deterministic source checks passed for 18 product occurrences and 48 claims across six successful requests. Phase 18.6 recorded seven successful catalog-backed requests in its 22-case FastAPI run. [Telegram results](docs/phase18_7/telegram_integration_report.md) · [FastAPI results](docs/phase18_6/api_integration_report.md)

Use the guarded command above for offline testing. Live provider, dedicated PostgreSQL, and local model tests have their own requirements. Supabase catalog checks skip by default. To run them against a configured catalog:

```powershell
$env:SHOPASSIST_LIVE_SUPABASE = "1"
python -m pytest -m live_supabase
Remove-Item Env:SHOPASSIST_LIVE_SUPABASE
```

## Evaluation and limitations

The [Phase 14 evaluation report](docs/phase14_evaluation_report.md) records **Hybrid RRF mean nDCG@5 = 0.9067 across 174 retrieval pools** from the frozen AI-Silver v4 benchmark. This is a retrieval result against AI-generated relevance judgments; it is not human-verified end-to-end recommendation accuracy or a general quality guarantee.

- **Query understanding:** Q1S converts its structured extraction to the existing v1 result contract. The Telegram trial recorded incorrect clarification requests for wireless charging pads and Bluetooth speakers, plus coverage gaps for car body covers and Vietnamese queries. [Phase 18.7 acceptance report](docs/phase18_7/experimental_acceptance_report.md)
- **Catalog scope:** prices are INR. The dataset is a static snapshot; product links, images, prices, and availability may differ from current storefronts. Currency conversion is not implemented.
- **Conversation and language:** session history is ephemeral and is not used for contextual follow-up reformulation. The API accepts English/Vietnamese queries and language preferences, but the catalog and BGE model are English-oriented; broad Vietnamese retrieval quality is not established.
- **Unsupported semantics:** exclusion requests and unresolved price boundaries can stop the pipeline. Grounding checks reduce specific errors; they do not prove that every explanation is semantically correct.
- **Inference availability:** Ollama query failures stop the pipeline. After retrieval and candidate validation, eligible generation failures can return a catalog-only fallback.
- **Deployment:** authentication, client rate limiting, distributed sessions, webhook transport, and container deployment remain future work. The current setup targets trusted local prototyping.

## Project structure

The ShopAssist glossary defines shopping turns, active requests, and the catalog terms shared by the API and Telegram. [Glossary](GLOSSARY.md)

```text
ShopAssist/
|-- src/shopassist/
|   |-- api/              # REST contracts, lifecycle, sessions, orchestration
|   |-- bot/              # Telegram client, commands, product cards
|   |-- llm/              # Query understanding and extraction experiments
|   |-- llm_gateway/      # Ollama transport, route validation, and telemetry
|   |-- preferences/      # Soft preference normalization and encoding
|   |-- retrieval/        # TF-IDF, dense search, hybrid RRF
|   |-- reranking/        # Candidate verification and reranking
|   |-- recommendation/   # Catalog evidence, local generation, grounding validation
|   |-- evaluation/       # Silver workflows, ranking metrics, LLM judge
|   |-- embeddings/       # BGE inference and batch product encoding
|   |-- data/             # Loading, cleaning, category/text construction
|   |-- db/               # Connections, ingestion, indexes, validation
|   `-- core/             # Shared configuration and paths
|-- config/               # Gateway routing templates
|-- scripts/              # Dataset, indexing, CLI and evaluation entry points
|-- tests/                # Unit, mocked, model and live integration tests
|-- database/migrations/  # PostgreSQL schema and migrations
|-- data/                 # Raw, interim, processed and evaluation artifacts
`-- docs/                 # Architecture, contracts, evidence and learning guides
```

## Documentation and roadmap

| Start here | Reference |
| --- | --- |
| Architecture and request sequence | [Architecture](docs/architecture.md) |
| Self-hosted setup and route evidence | [Ollama setup](#getting-started), [Phase 18.7 operator runbook](docs/phase18_7/operator_runbook.md) |
| Current status and remaining gates | [Development status](docs/development_status.md) |
| Original project proposal | [Proposal](docs/proposal.md) |
| API contract and backend design | [API contract](docs/phase15_api_contract.md), [Phase 15 backend design](docs/phase15_fastapi_backend.md) |
| Telegram setup and validation evidence | [Bot guide](docs/phase16_telegram_bot.md), [Phase 18.7 results](docs/phase18_7/telegram_integration_report.md) |
| Retrieval and reranking | [Hybrid retrieval](docs/phase10_hybrid_retrieval.md), [reranking](docs/phase11_reranking.md) |
| Grounded generation | [Ollama R3 integration](docs/phase18_5/architecture_and_integration.md), [Phase 12 design](docs/phase12_recommendation.md) |
| Benchmark and evaluation | [Silver benchmark](docs/phase13_silver_benchmark_report.md), [evaluation report](docs/phase14_evaluation_report.md) |
| Query understanding | [Ollama Q1S implementation](docs/phase18_2/implementation_report.md), [Phase 8.2 audit](docs/phase8_2/final_engineering_report.md) |
| Vietnamese AI engineering curriculum | [Learning index](docs/learning/README.md) |

Open work includes broader query and catalog coverage, independent semantic review, and Phase 17 containerization and deployment. Follow-up reformulation, webhook transport, and distributed state are tracked in the [API deferred issues](docs/phase15_deferred_issues.md) and [bot deferred issues](docs/phase16_deferred_issues.md).
