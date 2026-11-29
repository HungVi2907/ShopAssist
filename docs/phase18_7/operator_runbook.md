# Phase 18.7 operator runbook

Use Windows PowerShell in `D:\Project\ShopAssist`. The bot remains a presentation/API client. Ollama/FastAPI stay on loopback, one API worker, no public tunnel/webhook, no cloud fallback. Keep the existing local credentials private; never paste a token or DSN into reports.

## Verify and authorize the experimental runtime

```powershell
Set-Location D:\Project\ShopAssist
ollama list
Invoke-RestMethod http://127.0.0.1:11434/api/tags
.\.venv\Scripts\python.exe data/interim/phase18_7/run_offline_regression.py
```

Required tag: `qwen2.5:1.5b-instruct-local`; digest `d010eb818583111cfafeb3523cc17802f85dcb7f4fe5e8ecdd4927dca40e3174`. Do not pull/download a model. With unchanged native/backend/catalog assumptions and an authorized supervised session, create a new time-limited evidence directory:

```powershell
.\.venv\Scripts\python.exe scripts/prepare_ollama_catalog_validation.py `
  --out data/interim/phase18_7/route_validation/session_new `
  --retrieval-evidence data/interim/phase18_6/retrieval_results/live_hybrid_preflight_01.json `
  --offline-report data/interim/phase18_7/offline_regression_03.txt
```

Use a fresh passing report for changed source. If catalog/model/native schema assumptions change, collect/review new actual retrieval evidence with `preflight_phase18_6_retrieval.py` and the Phase 18.6 handover before granting test permission. Never edit expiry to bypass the loader or approve wildcard shapes. Ordinary requests do not approve or renew routes. Checked-in production/native templates remain disabled/pending.

## Start the backend

```powershell
$env:HF_HUB_OFFLINE='1'
$env:TRANSFORMERS_OFFLINE='1'
$env:PGCONNECT_TIMEOUT='5'
$env:PGOPTIONS='-c default_transaction_read_only=on'
$env:LLM_GATEWAY_ENABLED='true'
$env:LLM_GATEWAY_RUNTIME='ollama_experimental'
$env:LLM_GATEWAY_CONFIG_PATH='data/interim/phase18_7/route_validation/session_new/gateway.yaml'
$env:LLM_GATEWAY_AUTO_FAILOVER='false'
$env:LLM_GATEWAY_MAX_ATTEMPTS_PER_TASK='1'
$env:LLM_GATEWAY_ATTEMPT_TIMEOUT_SECONDS='30'
$env:LLM_GATEWAY_OLLAMA_IDENTITY_TTL_SECONDS='300'
$env:LLM_GATEWAY_OLLAMA_APPROVED_ENDPOINTS='[]'
$env:API_HOST='127.0.0.1'
$env:API_PORT='8000'
$env:API_REQUEST_TIMEOUT_SECONDS='90'
$env:API_DEFAULT_TOP_K='3'
$env:API_RETRIEVAL_TOP_N='20'
$env:API_RERANKING_METHOD='RRF'
.\.venv\Scripts\python.exe -m shopassist.api.main
```

For isolated stage/Gateway correlation observations, the existing `serve_phase18_6.py` harness invokes this same actual application entry point and original services:

```powershell
.\.venv\Scripts\python.exe scripts/serve_phase18_6.py `
  --config data/interim/phase18_7/route_validation/session_new/gateway.yaml `
  --out data/interim/phase18_7/integration_results/backend_new --identity-ttl 300
```

Run either command, not both. No mock retrieval is introduced. In another terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health/live
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
$body=@{query='running shoes under 2000 INR';top_k=3;language='en'} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/recommend `
  -ContentType 'application/json; charset=utf-8' -Body $body
```

Verify healthy readiness, `SUCCESS`, real products and exactly two Gateway attempts. Stop before live Telegram testing if the backend is not operational. Idle identity may become stale; inference requests safely reverify tag/digest on demand without renewing approval. A fresh authorized API smoke can verify readiness after an idle pause. Database/route expiry failures need their actual cause resolved.

## Bind only the operator chat and start polling

The operator approved a one-chat allowlist for this test session. Send the agreed nonce to [@ShopAssistProject_bot](https://t.me/ShopAssistProject_bot) through the actual Telegram app. The identification message receives no bot reply and makes no inference call. Do not send shopping cases until the launcher reports ready.

```powershell
$env:SHOPASSIST_API_URL='http://127.0.0.1:8000'
$env:BOT_REQUEST_TIMEOUT_SECONDS='95'
$env:BOT_DEFAULT_TOP_K='3'
$env:BOT_DEFAULT_LANGUAGE='auto'
.\.venv\Scripts\python.exe scripts/validate_phase18_7_telegram.py `
  --nonce '<agreed-one-time-identification-code>' `
  --out data/interim/phase18_7/integration_results/telegram_new --wait-seconds 600
```

This supervised launcher verifies backend readiness and no webhook, binds only the nonce's private chat in memory, then invokes the existing bot `main`/long-polling implementation with actual handlers. It ignores historical updates and all other chats, preserves queued updates rather than indiscriminately dropping them, and records no chat ID or token. Natural queries in the authorized chat are accepted even when they do not exactly match the checklist. It logs actual acknowledgements and API results; it never fabricates operator updates. Only one polling process may run for the token. An unsuccessful/conflicting binding probe stops instead of starting another poller.

For normal CLI operation, the entry point remains `.\.venv\Scripts\python.exe -m shopassist.bot.main`. Set an explicitly authorized `BOT_ALLOWED_CHAT_IDS` JSON array in that process first; `[]` denies all. Omitting the variable retains legacy private-chat mode and is not appropriate for this restricted session. The supervised nonce launcher is preferred because no raw chat ID needs to be copied into shell commands/artifacts.

## Actual Telegram checklist

Send each message separately in order, waiting for its response/cards before continuing:

| Test | Message |
|---|---|
| TG01 | `/start` |
| TG02 | `/help` |
| TG03 | `running shoes under 2000 INR` |
| TG04 | `AMCO running shoes under 2000 INR` |
| TG05 | `Headphones under 1000 INR` |
| TG06 | `Cheap headphones` |
| TG07 | `Shoes not exceeding 2000 rupees` |
| TG08 | `Laptop under 500 dollars` |
| TG09 | `Running shoes under 1 INR` |
| TG10 | `Shoes without leather` |
| TG11 | `Wireless charging pad` |
| TG12 | `Bluetooth speaker` |
| TG13 | `Honda City body cover` |
| TG14 | `Tôi cần giày chạy bộ dưới 2000 rupee` |
| TG15 | `/reset` |
| TG16 | `running shoes under 2000 INR` |

Check product names/order, exact INR prices, brands, ratings or “Not rated,” catalog link/image, quoted evidence/citations and caveats. If an image fails, the text card must remain usable. Report which TG cases were visibly delivered and any missing/wrong cards. Telegram API acknowledgement is not proof of device display or device-level latency.

TG04 safely stopped at validation in the completed run: the top-three set includes an AMCO walking shoe. Wireless pad/speaker currently produce false manufacturer clarifications, a known quality failure; body-cover and Vietnamese queries also have coverage limitations. Do not treat these as successful product recommendations or replace them with cables/headphones/steering covers. Frozen Q1S/R3 remain unchanged. No user-facing success is claimed solely from HTTP 200.

Commands use zero inference; terminal/no-results requests at most one; successful requests exactly two. A text/image resend must not call the backend again. Reset must rotate the opaque session and subsequent requests must not inherit prior brand/budget constraints. No conversational memory is added.

## Telemetry, expiry and shutdown

Use the selected backend telemetry directory's `gateway.jsonl` for attempt/task/fallback records and content-free provider/model/schema/usage attribution. The observation harness also links public request UUIDs to internal Gateway task IDs. Telegram `events.jsonl` contains planned test operation labels, API responses, formatting time and actual send acknowledgement/failure time. Identity GETs are separate from inference POSTs. Do not publish credentials, raw private IDs or unrelated chat messages.

For an expired approval, stop and create fresh authorized evidence in a new directory with the normal tool; identity refresh does not renew it. For database/Ollama failure, retain the safe stop and resolve the service problem. For polling conflict, stop this session and investigate the other instance; do not run duplicate polling. Controlled failure tests are offline and must not be described as live device tests.

At session end, Ctrl+C the agent-started bot/bootstrap first, then FastAPI; wait for resource-shutdown messages. Leave operator-managed Ollama unchanged. Preserve failed/pending evidence and classify user-facing acceptance as pending if the operator could not complete real app interaction. Overall Phase 18 production, independent semantic and historical backup/failover gates remain open; no commit/push is authorized.
