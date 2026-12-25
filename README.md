# ShopAssist

ShopAssist is a product advisory service with a FastAPI backend and a Telegram bot. A shopper selects a catalog product by ID or URL, asks a question, and receives an answer grounded in recorded product facts. The service can check compatibility, clarify missing details, and compare two to five products from the same category.

The current rollout supports **Computers**, **Mobiles & Accessories**, and **Watches**: 2,198 products in the prepared catalog. Other categories are rejected when a session is opened. Catalog prices are in INR.

## How it works

```mermaid
flowchart LR
    Shopper[Telegram shopper] --> Bot[Telegram bot]
    Bot --> API[FastAPI advisory API]
    Client[Other API client] --> API
    API --> DB[(PostgreSQL catalog, facts, rubrics, sessions)]
    API --> Checks[Deterministic checks and citation verification]
    Checks --> Gateway[LLM Gateway]
    Gateway --> Modal[Modal vLLM / Qwen2.5 7B Instruct]
    Checks --> API
```

- The API resolves product IDs and URLs, checks category and comparison scope, and stores sessions and turns in PostgreSQL. A repeated `request_key` returns the same turn; using it with different content is rejected.
- Approved catalog facts, manufacturer facts, and category buying guides supply evidence. The model handles structured turn understanding and grounded advice. The backend verifies cited facts and uses a deterministic fallback or an explicit insufficient evidence answer when needed.
- The Telegram bot supports `/start`, `/new`, `/select <product ID or URL>`, and `/compare <ref1> <ref2> [ref3...] [-- question]`. A product reference and question can also be sent together in one message. Responses include product image cards (with fallback to HTML text cards), structured HTML formatting, collapsible source citations, and inline action buttons.

Technical details are in [architecture and scope](docs/README.md), [database design](docs/erd-logical.md), and the [implementation plan](docs/implementation-plan.md).

## Requirements

- Python 3.10 or newer
- PostgreSQL 15 or newer with the prepared `products` catalog and [advisory schema migration](database/migrations/003_create_v3_advisory_schema.sql)
- A Modal vLLM endpoint configured by [the gateway routing file](config/llm_gateway_modal.yaml) and `MODAL_VLLM_API_KEY`
- A Telegram bot token if using the chat interface

The source dataset is a static Flipkart snapshot. The prepared catalog covers 8,405 products across 16 categories; the advisory rollout uses the 2,198 products in the three supported categories.

## Run locally

From the repository root, install the package and local server tools:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
python -m pip install uvicorn
```

Copy [.env.example](.env.example) to `.env` and set `SUPABASE_DB_URL`, `MODAL_VLLM_API_KEY`, and `TELEGRAM_BOT_TOKEN`. Set `LLM_GATEWAY_ENABLED=true`, `LLM_GATEWAY_RUNTIME=standard`, and `LLM_GATEWAY_CONFIG_PATH=config/llm_gateway_modal.yaml`. For Modal cold starts, set `LLM_GATEWAY_ATTEMPT_TIMEOUT_SECONDS`, `LLM_GATEWAY_QUERY_DEADLINE_SECONDS`, `LLM_GATEWAY_RECOMMENDATION_DEADLINE_SECONDS`, `API_REQUEST_TIMEOUT_SECONDS`, and `BOT_REQUEST_TIMEOUT_SECONDS` to `180` or higher. Keep `.env` out of Git.

The database must already contain the catalog `products` table. Apply migration `003` after the base catalog migrations, then ingest the approved product knowledge. Export the same database URL in your shell for `psql`, since PowerShell does not load `.env` automatically:

```powershell
$env:SUPABASE_DB_URL = 'postgresql://USER:PASSWORD@HOST:PORT/DB'
psql $env:SUPABASE_DB_URL -f database/migrations/003_create_v3_advisory_schema.sql
python scripts/ingest_knowledge.py --dry-run
python scripts/ingest_knowledge.py
```

In separate terminals, start the backend and Telegram bot:

```powershell
python scripts/run_api.py
```

```powershell
python scripts/run_bot.py
```

Check readiness at `http://127.0.0.1:8000/health` and explore the API at `http://127.0.0.1:8000/docs`. The bot uses long polling, so run one polling process per token.

### Try it

In Telegram, send `/select RTRDRDPR9JHCSBGH`, then ask `What is the 5 GHz wireless speed?`. For comparison, select two products with `/compare RTRDRDPR9JHCSBGH RTRE387ZDKW7NQGV`, then ask `Compare these routers and keep the budget below 10,000 INR.`

API clients can open a session and ask in one request:

```powershell
$body = @{
    shopper = @{ chat_id = 1; user_id = 1 }
    product_ref = 'RTRDRDPR9JHCSBGH'
    message = 'What is the 5 GHz wireless speed?'
    request_key = 'example-1'
} | ConvertTo-Json -Depth 3

Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/advice/open-and-ask -ContentType 'application/json' -Body $body
```

The API also exposes `POST /advice/sessions`, `GET /advice/sessions/current`, and `POST /advice/sessions/{session_id}/turns`.

## Validation

Run the local regression suite with `python -m pytest -q`. The accepted run recorded **345 passed, 2 skipped**. The approved Golden Eval covered 21 cases and passed all three gates: **30/30 supported citations**, **100% abstention accuracy**, and **100% idempotency**. Telegram acceptance was confirmed by the project owner; individual chat transcripts were not saved in this repository.

Golden Eval uses an isolated PostgreSQL database and Modal. See the [acceptance report](docs/phase5-acceptance-report.md), [Telegram checklist](docs/phase5-telegram-checklist.md), and [evaluation manifest](data/evaluation/v3/manifest.json). The evaluation script supports `--validate-only`, `--preflight`, and `--run`.

## Limits and earlier work

Answers are limited to the supported catalog and approved evidence. A missing fact or source conflict may produce an insufficient evidence response. Product prices, links, and availability can change after the catalog snapshot. The local setup has no public deployment instructions.

Research notes and learning guides remain documented under [concepts](docs/concepts/) and [learning guides](docs/learning/README.md).
