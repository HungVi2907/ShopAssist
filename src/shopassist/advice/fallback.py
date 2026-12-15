"""Deterministic answer construction from selected product facts."""

from __future__ import annotations


def deterministic_fallback(product: dict, facts: list[dict], findings: list[dict], conflicts: list[dict]):
    selected = [f for f in facts if f["product_id"] == product["product_id"]]
    preferred = {"discounted_price","retail_price","brand","rating","compatible_models","water_resistance_depth",
                 "battery_capacity","warranty","dial_color","strap_material","wireless_speed"}
    selected.sort(key=lambda f: (f["fact_key"] not in preferred, f["fact_key"]))
    lines = [f"{product['product_name']} ({product['category']}) — verified catalog facts:"]
    citations = []
    seen = set()
    for fact in selected:
        key = fact["fact_key"]
        if key in seen:
            continue
        seen.add(key)
        value = fact["value"]
        lines.append(f"- {key}: {value}" + (f" {fact['unit']}" if fact.get("unit") else ""))
        citations.append({"claim":f"fact_{len(citations)+1}","fact":str(fact["fact_id"]),"rubric":None})
        if len(citations) >= 12:
            break
    for finding in findings:
        if finding["check"] == "compatibility" and finding["status"] == "unverified":
            lines.append(f"Compatibility with {finding['target_model']} is not verified by the available product facts.")
        elif finding["check"] == "budget" and finding["status"] == "over_or_unknown":
            lines.append("The product's price is over budget or could not be verified.")
    relevant_conflicts = [c for c in conflicts if c["product_id"] == product["product_id"]]
    if relevant_conflicts:
        lines.append("Conflicting source values are present; compare the source values above before deciding.")
        for conflict in relevant_conflicts:
            for value in conflict["values"]:
                lines.append(f"- Conflict {conflict['fact_key']}: {value['value']} ({value['source_kind']})")
                citations.append({"claim":f"conflict_{len(citations)+1}","fact":value["fact_id"],"rubric":None})
    return "\n".join(lines), citations
