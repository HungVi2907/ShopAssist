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


_UNIT_MAP = {
    "mm": ("mm", Decimal("1")), "millimeter": ("mm", Decimal("1")), "millimeters": ("mm", Decimal("1")),
    "cm": ("mm", Decimal("10")), "m": ("mm", Decimal("1000")),
    "g": ("g", Decimal("1")), "gram": ("g", Decimal("1")), "grams": ("g", Decimal("1")),
    "kg": ("g", Decimal("1000")), "mg": ("g", Decimal("0.001")),
    "mbps": ("Mbps", Decimal("1")), "gbps": ("Mbps", Decimal("1000")),
    "mah": ("mAh", Decimal("1")), "ah": ("mAh", Decimal("1000")),
    "month": ("month", Decimal("1")), "months": ("month", Decimal("1")),
    "year": ("month", Decimal("12")), "years": ("month", Decimal("12")),
    "inr": ("INR", Decimal("1")), "rs": ("INR", Decimal("1")), "₹": ("INR", Decimal("1")),
}

_COMPARISON_FACT_ALIASES = {"wireless_speed_2_4ghz": {"wireless_speed_2_4ghz_turboqam"}}


def _normalized_unit_value(value, unit):
    if unit is None or not str(unit).strip():
        return value, None, True
    raw_unit = str(unit).strip()
    unit_info = _UNIT_MAP.get(raw_unit.casefold())
    if unit_info is None:
        return value, raw_unit.casefold(), True
    canonical, factor = unit_info
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        return value, canonical, factor == 1
    normalized = number * factor
    value_text = format(normalized.normalize(), "f")
    return value_text, canonical, True


def build_comparison_matrix(products: list[dict], facts: list[dict], rubrics: list[dict], requested_keys=()):
    product_ids = [product["product_id"] for product in products]
    facts_by_key: dict[str, list[dict]] = {}
    for fact in facts:
        if fact["product_id"] in product_ids:
            facts_by_key.setdefault(fact["fact_key"], []).append(fact)
    requested = set(requested_keys or [])
    expected_keys = {
        key for rubric in rubrics for key in rubric.get("definition", {}).get("fact_keys", [])
        if not requested or key in requested
    }
    keys = sorted((set(facts_by_key) if not requested else set()) | expected_keys | requested)
    matrix = []
    for key in keys:
        cells = []
        unit_signatures = set()
        unit_comparable = True
        for product in products:
            accepted_keys = {key} | _COMPARISON_FACT_ALIASES.get(key, set())
            product_facts = [fact for fact_key in accepted_keys for fact in facts_by_key.get(fact_key, [])
                             if fact["product_id"] == product["product_id"]]
            distinct = {}
            normalized_values = []
            for fact in product_facts:
                normalized_value, normalized_unit, can_compare = _normalized_unit_value(fact["value"], fact.get("unit"))
                unit_comparable = unit_comparable and can_compare
                unit_signatures.add(normalized_unit.casefold() if normalized_unit is not None else "__unitless__")
                identity = (str(normalized_value), str(normalized_unit or ""))
                distinct[identity] = fact
                normalized_values.append({
                    "value": fact["value"], "normalized_value": normalized_value, "unit": fact.get("unit"),
                    "normalized_unit": normalized_unit, "fact_id": str(fact["fact_id"]),
                    "source_kind": fact.get("source_kind"), "source_ref": fact.get("source_ref"),
                    "fact_key": fact["fact_key"],
                })
            if not product_facts:
                cells.append({"product_id": product["product_id"], "product_name": product.get("product_name", product["product_id"]),
                              "status": "missing", "value": None, "unit": None, "values": [], "fact_ids": []})
            else:
                status = "conflict" if len(distinct) > 1 else "available"
                first = normalized_values[0]
                cells.append({"product_id": product["product_id"], "product_name": product.get("product_name", product["product_id"]),
                              "status": status, "value": first["value"],
                              "normalized_value": first["normalized_value"],
                              "unit": first["unit"], "normalized_unit": first["normalized_unit"],
                              "values": normalized_values,
                              "fact_ids": [item["fact_id"] for item in normalized_values]})
        comparable = unit_comparable and len(unit_signatures) <= 1
        row_status = (
            "unit_mismatch" if not comparable else
            "conflicting" if any(cell["status"] == "conflict" for cell in cells) else
            "incomplete" if any(cell["status"] == "missing" for cell in cells) else
            "comparable"
        )
        unit = next((cell.get("normalized_unit") for cell in cells if cell.get("normalized_unit")), None)
        matrix.append({"fact_key": key, "unit": unit, "comparable": comparable,
                       "status": row_status, "products": cells})
    return matrix


def run_prechecks(products: list[dict], facts: list[dict], rubrics: list[dict], criteria: dict,
                  requested_keys: list[str] | None = None):
    product_ids = {p["product_id"] for p in products}
    requested = set(requested_keys) if requested_keys is not None else None
    scoped = [f for f in facts if f["product_id"] in product_ids]
    grouped: dict[tuple, list[dict]] = {}
    for fact in scoped:
        grouped.setdefault((fact["product_id"], fact["fact_key"]), []).append(fact)
    conflicts = []
    for (product_id, key), values in grouped.items():
        unique = {}
        for value in values:
            normalized_value, normalized_unit, _ = _normalized_unit_value(value["value"], value.get("unit"))
            unique[(str(_plain(normalized_value)), str(normalized_unit or ""))] = value
        if len(unique) > 1 and len({v["source_kind"] for v in values}) > 1:
            conflicts.append({"product_id": product_id, "fact_key": key,
                              "values": [{"value": v["value"], "unit": v.get("unit"), "source_kind": v["source_kind"],
                                          "source_ref": v["source_ref"], "fact_id": str(v["fact_id"])} for v in unique.values()]})
    if requested is not None:
        conflicts = [conflict for conflict in conflicts if conflict["fact_key"] in requested]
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
                observed = []
                for price in prices:
                    try:
                        if Decimal(str(price["value"])) <= limit:
                            observed.append((price, True))
                        else:
                            observed.append((price, False))
                    except InvalidOperation:
                        observed.append((price, None))
                states = {state for _, state in observed}
                if not states or states == {None}:
                    status = "unknown_price"
                elif True in states and False in states:
                    status = "conflicting_price"
                elif None in states:
                    status = "unverified_price"
                elif True in states:
                    status = "within_budget"
                else:
                    status = "over_budget"
                findings.append({"check": "budget", "product_id": product["product_id"],
                                 "budget": str(limit), "status": status,
                                 "fact_ids": [str(f["fact_id"]) for f in prices]})
    available_by_product = {
        product["product_id"]: {fact["fact_key"] for fact in scoped if fact["product_id"] == product["product_id"]}
        for product in products
    }
    relevant = []
    for rubric in rubrics:
        applies_to = [product["product_id"] for product in products if
                      product["category"] == rubric["category"] and
                      rubric["sub_domain"] in {product.get("sub_domain") or "general", "general"}]
        fact_keys = rubric["definition"].get("fact_keys", [])
        has_evidence = any(set(fact_keys) & available_by_product.get(product_id, set()) for product_id in applies_to)
        if applies_to and (rubric["rubric_kind"] == "clarification_slot" or not fact_keys or has_evidence):
            relevant.append({**rubric, "applies_to_product_ids": applies_to})
    requested = requested or set()
    if requested:
        relevant = [rubric for rubric in relevant
                    if rubric["rubric_kind"] == "clarification_slot"
                    or not rubric["definition"].get("fact_keys")
                    or requested.intersection(rubric["definition"].get("fact_keys", []))]
    matrix_keys = set(requested)
    if requested and budget is not None and _money(budget) is not None:
        matrix_keys.add("discounted_price")
    return {"findings": findings, "conflicts": conflicts, "rubrics": relevant,
            "missing_fact_keys": sorted({key for r in relevant for key in r["definition"].get("fact_keys", [])
                                          if not any(key in available_by_product.get(product_id, set())
                                                     for product_id in r["applies_to_product_ids"])}),
            "missing_fact_keys_by_product": {
                product_id: sorted({key for rubric in relevant if product_id in rubric["applies_to_product_ids"]
                                    for key in rubric["definition"].get("fact_keys", [])
                                    if key not in available_by_product.get(product_id, set())})
                for product_id in product_ids
            },
            "comparison_matrix": build_comparison_matrix(products, scoped, relevant, matrix_keys)}
