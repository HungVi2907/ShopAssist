"""Audit saved Phase 18.7 Telegram recommendations against the authoritative catalog."""

import argparse
import asyncio
import json
from pathlib import Path

from shopassist.evaluation.artifacts import read_jsonl
from shopassist.evaluation.catalog_audit import check_catalog_products, read_audit_catalog


async def main(args):
    root = Path("data/interim/phase18_7")
    report = json.loads(Path(args.review).read_text(encoding="utf-8"))
    observations = read_jsonl(root / "integration_results/backend_01/observations.jsonl")
    successful = [row for row in report["results"] if row.get("status") == "SUCCESS"]
    catalog = await read_audit_catalog(
        product["product_id"] for row in successful for product in row["products"]
    )
    sources = {}
    for observation in observations:
        if observation["stage"] in {"query_understanding", "reranking"}:
            key = (observation.get("request_id"), observation["stage"])
            sources.setdefault(key, observation["result"])

    results = []
    product_count = claim_count = 0
    for result in successful:
        request_id = result["request_id"]
        products = result["products"]
        query = sources[request_id, "query_understanding"]
        ranked = sources[request_id, "reranking"]["products"]
        checks = {
            **check_catalog_products(products, catalog, query),
            "order": [product["product_id"] for product in products] == [product["product_id"] for product in ranked],
            "formatter_fidelity": result.get("cards_preserve_formatter_output", False),
            "citations": result.get("citation_quotes_valid", False),
            "two_inference_calls": result["inference_calls"] == 2,
        }
        results.append({"case": result["case"], "request_id": request_id, "checks": checks})
        product_count += len(products)
        claim_count += sum(len(product["strengths"]) for product in products)

    output = {
        "scope": "Actual Telegram-backed API results checked against current authoritative database; no write operations.",
        "accepted_product_occurrences": product_count,
        "selected_claims": claim_count,
        "results": results,
        "all_checks_pass": bool(results) and all(all(row["checks"].values()) for row in results),
        "semantic_usefulness": "provisional, not independently reviewed",
    }
    with Path(args.out).open("x", encoding="utf-8") as stream:
        json.dump(output, stream, indent=2)
    print(json.dumps(output))
    if not output["all_checks_pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--review", required=True)
    parser.add_argument("--out", required=True)
    asyncio.run(main(parser.parse_args()))
