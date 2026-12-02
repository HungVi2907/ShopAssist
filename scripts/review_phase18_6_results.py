"""Audit saved Phase 18.6 API results against the catalog and Gateway trace."""

import asyncio
from collections import defaultdict
import json
from pathlib import Path

from shopassist.evaluation.artifacts import latency_summary, read_jsonl
from shopassist.evaluation.catalog_audit import check_catalog_products, read_audit_catalog

OUT = Path("data/interim/phase18_6")


def _exact_citations(product):
    facts = {fact["evidence_id"]: fact["text"] for fact in product["available_evidence"]}
    prefix = product["product_id"] + "-E"
    for claim in product["strengths"]:
        ids = claim["evidence_ids"]
        if len(ids) != 1 or ids[0] not in facts or not ids[0].startswith(prefix):
            return False
        if claim["claim"] != "Catalog lists: " + facts[ids[0]]:
            return False
    return True


async def main():
    api = [row for row in read_jsonl(OUT / "api_test_results/live_api_02.jsonl") if "case" in row]
    server = OUT / "api_test_results/server_02"
    observations = read_jsonl(server / "observations.jsonl")
    attempts = [row for row in read_jsonl(server / "telemetry/gateway.jsonl") if row["event"] == "attempt"]
    posts = [row for row in observations if row["stage"] == "native_http" and row["method"] == "POST"]
    if len(posts) != len(attempts):
        raise ValueError("Native HTTP posts and Gateway attempts do not match")

    correlated = defaultdict(list)
    # One worker dispatches once per task, so both streams have the same order.
    for post, attempt in zip(posts, attempts):
        correlated[post["request_id"]].append(attempt)

    catalog = await read_audit_catalog(
        product["product_id"] for row in api for product in row["body"].get("products", [])
    )
    source_by_request = defaultdict(dict)
    timings = defaultdict(list)
    for observation in observations:
        if request_id := observation.get("request_id"):
            source_by_request[request_id][observation["stage"]] = observation
        if "elapsed_ms" in observation:
            timings[observation["stage"]].append(observation["elapsed_ms"])

    checks = []
    product_count = claim_count = 0
    for row in api:
        body = row["body"]
        request_id = body["request_id"]
        events = correlated[request_id]
        result = {
            "case": row["case"]["id"],
            "status": body["status"],
            "inference_calls": len(events),
            "at_most_two_calls": len(events) <= 2,
            "public_usage_matches_reported_counts": (
                body["usage"]["total_tokens"] == sum(event["usage"]["total_tokens"] for event in events)
            ),
        }
        if not (result["at_most_two_calls"] and result["public_usage_matches_reported_counts"]):
            raise ValueError(f"Case {result['case']} failed the Gateway call or token count check")
        if body["status"] == "SUCCESS":
            source = source_by_request[request_id]
            ranked = source["reranking"]["result"]["products"]
            products = body["products"]
            catalog_checks = check_catalog_products(products, catalog, source["query_understanding"]["result"])
            success_checks = {
                "two_calls": len(events) == 2,
                "order": [product["product_id"] for product in products] == [product["product_id"] for product in ranked],
                "metadata": catalog_checks["metadata"],
                "owned_exact_quotes": all(_exact_citations(product) for product in products),
                "mandatory_filters": catalog_checks["constraints"],
                "presentation_urls": catalog_checks["presentation_urls"],
            }
            if not all(success_checks.values()):
                failures = ", ".join(name for name, passed in success_checks.items() if not passed)
                raise ValueError(f"Case {result['case']} failed checks: {failures}")
            result.update(success_checks)
            product_count += len(products)
            claim_count += sum(len(product["strengths"]) for product in products)
        checks.append(result)

    success = [row for row in api if row["body"]["status"] == "SUCCESS"]
    counters = {
        "inference_posts": len(posts),
        "identity_gets": sum(row["stage"] == "native_http" and row["method"] == "GET" for row in observations),
        "successful_requests": len(success),
        "accepted_product_occurrences": product_count,
        "selected_claims": claim_count,
        "input_tokens": sum(attempt["usage"]["input_tokens"] for attempt in attempts),
        "output_tokens": sum(attempt["usage"]["output_tokens"] for attempt in attempts),
    }
    first_start = next(row["monotonic"] for row in observations if row["stage"] == "startup")
    refresh_times = [
        row["monotonic"] - first_start for row in observations
        if row["stage"] == "native_http" and row["method"] == "GET" and row.get("request_id")
    ]
    output = {
        "checks": checks,
        "counts": counters,
        "executed_stage_metrics": {stage: latency_summary(values) for stage, values in timings.items()},
        "successful_http_wall": latency_summary([row["wall_ms"] for row in success]),
        "warm_successful_http_wall": latency_summary([row["wall_ms"] for row in success if row["case"]["id"] != "E01"]),
        "identity_stress_ttl_seconds": 2,
        "refresh_offsets_since_start_seconds": refresh_times,
        "correlation_method": (
            "Sequential one-worker native HTTP observations paired with ordered Gateway attempts; "
            "public request IDs remain unmodified and internal IDs server-generated."
        ),
        "not_separately_measured": [
            "pure input validation", "evidence preparation", "recommendation assembly",
            "pure HTTP serialization; client/server residual contains middleware and network",
        ],
        "assessment_scope": "Deterministic source/constraint fidelity; relevance/usefulness review remains provisional.",
    }
    with (OUT / "performance_results/review_02.json").open("x", encoding="utf-8") as stream:
        json.dump(output, stream, indent=2)
    print(json.dumps(counters))
    print(json.dumps(output["warm_successful_http_wall"]))


if __name__ == "__main__":
    asyncio.run(main())
