"""Deterministic answer construction from selected product facts."""

from __future__ import annotations

import re


def _requested_fact_keys(message: str) -> set[str]:
    text = re.sub(r"[^a-z0-9]+", " ", message.casefold()).strip()
    requested: set[str] = set()
    if "dedicated graphics memory" in text or "graphics memory" in text or "vram" in text:
        requested.update({"dedicated_graphics_memory_capacity", "dedicated_graphics_memory_type"})
    elif any(term in text for term in ("system memory", "ram", "memory")):
        requested.update({"system_memory", "ram", "ram_capacity", "memory"})

    if any(term in text for term in ("hard drive", "hard disk", "hdd", "storage", "ssd")):
        requested.update({"hdd_capacity", "ssd_capacity", "storage_capacity", "internal_storage"})
    if "bluetooth" in text:
        requested.update({"bluetooth", "bluetooth_version"})
    if any(term in text for term in ("wifi", "wi fi", "wireless speed", "wireless standard")):
        requested.update({"wifi", "wifi_standard", "wireless_speed", "wireless_standard"})
    if any(term in text for term in ("battery", "battery life")):
        requested.update({"battery_capacity", "battery_cell", "battery_life", "battery_type"})
    if any(term in text for term in ("processor", "cpu")):
        requested.update({"processor", "processor_name", "processor_brand", "clock_speed"})
    if any(term in text for term in ("screen", "display")):
        requested.update({"display_size", "screen_size", "display_type", "resolution"})
    if "camera" in text:
        requested.update({"primary_camera", "secondary_camera", "camera"})
    if "warranty" in text:
        requested.add("warranty")
    if any(term in text for term in ("price", "cost", "how much")):
        requested.update({"discounted_price", "retail_price"})
    return requested


def deterministic_fallback(
    product: dict,
    facts: list[dict],
    findings: list[dict],
    conflicts: list[dict],
    message: str = "",
):
    selected = [f for f in facts if f["product_id"] == product["product_id"]]
    requested = _requested_fact_keys(message)
    if requested:
        selected = [f for f in selected if f["fact_key"] in requested]
        if not selected:
            return (
                f"{product['product_name']} ({product['category']}): the verified catalog does not include the detail you asked about, so I will not guess.",
                [],
            )
    preferred = {"discounted_price","retail_price","brand","rating","compatible_models","water_resistance_depth",
                 "battery_capacity","warranty","dial_color","strap_material","wireless_speed"}
    selected.sort(key=lambda f: (f["fact_key"] not in preferred, f["fact_key"]))
    heading = "Verified catalog facts relevant to your question:" if requested else "Verified catalog facts:"
    lines = [f"{product['product_name']} ({product['category']}) - {heading}"]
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
        limit = 8 if requested else 4
        if len(citations) >= limit:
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
