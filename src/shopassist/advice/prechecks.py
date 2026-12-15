"""Deterministic compatibility, budget, conflict, and rubric filtering."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re


def _plain(value):
    if isinstance(value, str):
        return value.casefold().strip()
    if isinstance(value, list):
        return [str(x).casefold().strip() for x in value]
    return value


def _money(value):
    raw = str(value).strip().replace(",", "")
    match = re.fullmatch(r"(?i)(?:(?:under|below|at most|up to|less than|budget(?: of)?)\s+)?(?:inr|rs\.?|₹|\$)?\s*(\d+(?:\.\d+)?)\s*(?:inr|rs\.?|₹|usd|\$)?", raw)
    if not match:
        return None
    try:
        return Decimal(match.group(1))
    except InvalidOperation:
        return None


def run_prechecks(products: list[dict], facts: list[dict], rubrics: list[dict], criteria: dict):
    product_ids = {p["product_id"] for p in products}
    scoped = [f for f in facts if f["product_id"] in product_ids]
    grouped: dict[tuple, list[dict]] = {}
    for fact in scoped:
        grouped.setdefault((fact["product_id"], fact["fact_key"]), []).append(fact)
    conflicts = []
    for (product_id, key), values in grouped.items():
        unique = {str(_plain(v["value"])): v for v in values}
        if len(unique) > 1 and len({v["source_kind"] for v in values}) > 1:
            conflicts.append({"product_id": product_id, "fact_key": key,
                              "values": [{"value": v["value"], "source_kind": v["source_kind"], "source_ref": v["source_ref"], "fact_id": str(v["fact_id"])} for v in unique.values()]})
    findings = []
    requested_model = criteria.get("device_model") or criteria.get("laptop_model") or criteria.get("target_model")
    if requested_model:
        target = str(requested_model).casefold().strip()
        compatibility = [f for f in scoped if f["fact_key"] == "compatible_models"]
        matching = [f for f in compatibility if target in _plain(f["value"] if isinstance(f["value"], list) else [f["value"]])]
        findings.append({"check": "compatibility", "target_model": requested_model,
                         "status": "supported" if matching else "unverified",
                         "fact_ids": [str(f["fact_id"]) for f in matching]})
    budget = criteria.get("budget")
    if budget is not None:
        limit = _money(budget)
        if limit is not None:
            for product in products:
                prices = [f for f in scoped if f["product_id"] == product["product_id"] and f["fact_key"] == "discounted_price"]
                affordable = []
                for price in prices:
                    try:
                        if Decimal(str(price["value"])) <= limit:
                            affordable.append(price)
                    except InvalidOperation:
                        pass
                findings.append({"check": "budget", "product_id": product["product_id"],
                                 "budget": str(limit), "status": "within_budget" if affordable else "over_or_unknown",
                                 "fact_ids": [str(f["fact_id"]) for f in affordable]})
    available = {f["fact_key"] for f in scoped}
    relevant = [r for r in rubrics if r["rubric_kind"] == "clarification_slot" or
                not r["definition"].get("fact_keys") or available.intersection(r["definition"].get("fact_keys", []))]
    return {"findings": findings, "conflicts": conflicts, "rubrics": relevant,
            "missing_fact_keys": sorted({key for r in rubrics for key in r["definition"].get("fact_keys", []) if key not in available})}
