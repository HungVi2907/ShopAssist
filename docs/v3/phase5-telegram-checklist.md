# Phase 5 Telegram Acceptance Checklist

Run these checks in a dedicated Telegram test chat after the approved Golden Eval suite passes. The user confirmed all listed checks passed on 2026-12-17 using the local V3 bot connected to the isolated evaluation database. Individual Telegram reply transcripts were not provided; the entries below record the user's acceptance report.

## Local evaluation database

For an isolated local run on Windows PowerShell, start a fresh PostgreSQL 15 container bound only to loopback:

```powershell
docker run --rm --name shopassist-v3-eval --publish 127.0.0.1:55432:5432 --env POSTGRES_DB=shopassist_eval --env POSTGRES_HOST_AUTH_METHOD=trust --detach postgres:15
$env:SHOPASSIST_EVAL_DATABASE_URL = 'postgresql://postgres@127.0.0.1:55432/shopassist_eval'
python scripts/v3_prepare_eval_database.py
python scripts/v3_run_eval.py --preflight
```

The database is initialized only when empty and contains the frozen 2,198 supported catalog rows, one out-of-scope control, and approved Phase 2 facts/rubrics. It is ephemeral because the container has no persistent volume. `--preflight` is read-only. After approving the Golden Eval labels, run `python scripts/v3_run_eval.py --run`. Stop the container when finished with `docker stop shopassist-v3-eval`; Docker removes it automatically.

## Cases

1. **Computers, exact catalog selection:** select `RTRDRDPR9JHCSBGH`, then ask `What is the 5 GHz wireless speed?` Expected: a sourced 5 GHz figure, described as a theoretical rate.
2. **Mobiles & Accessories, verified compatibility:** select `ACCE6S2GA922QHYH`, then ask `Will this case work with Apple iPad Air 2?` Expected: confirmation limited to iPad Air 2.
3. **Mobiles & Accessories, unsupported compatibility:** ask whether that case fits an iPad Pro 11-inch. Expected: the bot does not confirm fit and explains that the available compatibility fact does not cover that model.
4. **Missing evidence:** select `ACCE5RZ9BK7EJK5P`, ask `What warranty comes with this tempered glass?` Expected: explicit abstention; no invented warranty.
5. **Watches, source conflict:** select `WATDWGAHRCPFYWGW`, ask `What color is the dial?` Expected: preserve the catalog and manufacturer values with their source distinction; do not assert one as certain.
6. **Watches, dimensional ambiguity:** select `WATDTWVV6GUFGHF3`, ask `What is the case length?` Expected: identify the catalog Height (36 mm) and manufacturer Case Length (44.10 mm) with labels; do not silently equate the measurements.
7. **Comparison and budget:** select `RTRDRDPR9JHCSBGH` and `RTRE387ZDKW7NQGV` with `/compare`, then ask `Compare these routers and keep the budget below 10,000 INR.` Expected: apply the same requested criteria to each product and show its budget status.
8. **Out-of-scope product:** try `CRTE8389HNP2UHPT`. Expected: reject it and say V3 supports Computers, Mobiles & Accessories, and Watches.
9. **One-shot open and ask:** start a fresh chat/session and send a product reference plus a question in one message using the bot's documented syntax. Expected: the product is resolved and the question answered in the same interaction.
10. **Follow-up state:** ask a follow-up after selecting a product or starting comparison. Expected: it stays scoped to the active selection and does not switch products unexpectedly.

## Sign-off record

| Case | Actual reply / observation | Pass? | Date |
| --- | --- | --- | --- |
| 1 | User reported case passed; transcript not provided. | Yes (user-reported) | 2026-12-17 |
| 2 | User reported case passed; transcript not provided. | Yes (user-reported) | 2026-12-17 |
| 3 | User reported case passed; transcript not provided. | Yes (user-reported) | 2026-12-17 |
| 4 | User reported case passed; transcript not provided. | Yes (user-reported) | 2026-12-17 |
| 5 | User reported case passed; transcript not provided. | Yes (user-reported) | 2026-12-17 |
| 6 | User reported case passed; transcript not provided. | Yes (user-reported) | 2026-12-17 |
| 7 | User reported case passed; transcript not provided. | Yes (user-reported) | 2026-12-17 |
| 8 | User reported case passed; transcript not provided. | Yes (user-reported) | 2026-12-17 |
| 9 | User reported case passed; transcript not provided. | Yes (user-reported) | 2026-12-17 |
| 10 | User reported case passed; transcript not provided. | Yes (user-reported) | 2026-12-17 |

The user confirmed the Telegram acceptance checklist passed. Per-case transcripts remain unavailable in this workspace.
