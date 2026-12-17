"""Deterministic answer construction from selected product facts."""

from __future__ import annotations

import re
import unicodedata


def _normalize_question(message: str) -> str:
    folded = message.casefold().replace("đ", "d")
    decomposed = unicodedata.normalize("NFKD", folded)
    return " ".join("".join(ch for ch in decomposed if not unicodedata.combining(ch)).split())


def _requested_fact_keys(message: str) -> set[str]:
    text = re.sub(r"[^a-z0-9]+", " ", _normalize_question(message)).strip()
    requested: set[str] = set()
    if "dedicated graphics memory" in text or "graphics memory" in text or "vram" in text:
        requested.update({"dedicated_graphics_memory_capacity", "dedicated_graphics_memory_type"})
    elif any(term in text for term in ("system memory", "ram", "memory")):
        requested.update({"system_memory", "ram", "ram_capacity", "memory"})

    if any(term in text for term in ("hard drive", "hard disk", "hdd", "storage", "ssd")):
        requested.update({"hdd_capacity", "ssd_capacity", "storage_capacity", "internal_storage"})
    if "bluetooth" in text:
        requested.update({"bluetooth", "bluetooth_version"})
    if any(term in text for term in ("wifi", "wi fi", "wireless speed", "wireless standard", "ghz speed")):
        if "5 ghz" in text or "5ghz" in text:
            requested.add("wireless_speed_5ghz")
        elif "2 4 ghz" in text or "2.4 ghz" in text or "2 4ghz" in text:
            requested.add("wireless_speed_2_4ghz")
        elif "both bands" in text or "both band" in text:
            requested.update({"wireless_speed_2_4ghz", "wireless_speed_5ghz"})
        else:
            requested.add("wireless_speed")
        if not ({"wireless_speed_2_4ghz", "wireless_speed_5ghz"} & requested):
            requested.update({"wifi", "wifi_standard", "wireless_standard"})
    if any(term in text for term in ("gigabit lan port", "lan port", "ethernet port")):
        requested.add("lan_ports")
    if any(term in text for term in ("vdsl", "adsl", "dsl mode", "dsl modes")):
        requested.add("dsl_modes")
    if "case length" in text:
        requested.add("case_length")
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
    if any(term in text for term in ("kind of product", "type of product", "product type", "what type", "what kind", "loai san pham", "loai gi")):
        requested.add("type")
    if any(term in text for term in (
        "which phone", "what phone", "which device", "what device", "designed for",
        "compatible with", "compatibility", "phone is this product for", "dung cho dien thoai nao",
        "tuong thich voi dien thoai nao", "danh cho dien thoai nao", "san pham nay dung cho",
    )):
        requested.update({"compatible_models", "compatible_device_types", "suitable_for"})
    if any(term in text for term in ("feature", "features", "tinh nang", "dac diem")):
        requested.add("features")
    if any(term in text for term in ("sales package", "package contents", "in the box", "how many pieces", "bao nhieu mieng", "trong hop co")):
        requested.update({"number_of_contents_in_sales_package", "sales_package"})
    if "sapphire crystal" in text or "crystal glass" in text:
        requested.add("crystal_material")
    if "safe for swimming" in text or "swim with" in text or "swimming" in text:
        requested.update({"swimming_suitability", "water_resistance_depth"})
    if any(term in text for term in ("protection", "protective", "protects", "protect")):
        requested.update({"case_or_cover", "additional_features", "features", "material"})
    if any(term in text for term in ("commute", "commuting", "daily travel")):
        requested.add("ideal_for")
    if any(term in text for term in ("what should i know", "overview", "summarize", "summary", "before buying")):
        requested.update({"type", "case_or_cover", "additional_features", "features", "ideal_for", "material", "compatible_models"})
    if any(term in text for term in ("main advantage", "advantages", "benefit")):
        requested.update({"case_or_cover", "additional_features", "features"})
    if any(term in text for term in ("color", "colour")):
        requested.update({"color", "dial_color"})
    if any(term in text for term in ("price", "cost", "how much")):
        requested.update({"discounted_price", "retail_price"})
    return requested


def requested_comparison_fact_keys(message: str, requested_keys=()) -> set[str]:
    """Combine model-extracted fields with deterministic fields implied by comparison use cases."""
    normalized = _normalize_question(message)
    requested = set(requested_keys or []) | _requested_fact_keys(message)
    if any(term in normalized for term in ("quiet", "quietly", "noise", "silent", "office")):
        requested.add("noise_level")
    if any(term in normalized for term in ("rain", "rainy", "water", "commute", "commuting")):
        requested.update({"water_resistance_depth", "water_resistant", "strap_material", "ideal_for"})
    if any(term in normalized for term in ("cheaper", "cheapest", "within budget", "under budget", "budget")):
        requested.add("discounted_price")
    return requested


def _is_specific_question(message: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", " ", _normalize_question(message)).strip()
    return "?" in message or bool(re.match(
        r"^(can|could|does|do|did|is|are|was|were|will|would|should|what|which|who|where|when|why|how)\b",
        normalized,
    )) or bool(re.search(r"\b(?:gi|nao|khong|bao nhieu)$", normalized)) or normalized.startswith((
        "day la ", "san pham co ", "san pham nay co ", "may co ", "cho hoi ", "tell me ", "show me ", "list ",
    ))


def explicit_compatibility_answer(product: dict, facts: list[dict], message: str):
    """Answer an explicit device compatibility question from exact catalog fit facts."""
    normalized = re.sub(r"[^a-z0-9]+", " ", _normalize_question(message)).strip()
    patterns = (
        r"\bcompatible with\s+(.+)$", r"\bused with\s+(.+)$", r"\bwork with\s+(.+)$",
        r"\buse\s+(?:this\s+(?:case|product|cover)|it|the product)\s+with\s+(.+)$",
        r"\bfit(?:s)?\s+(.+)$", r"\bdung duoc voi\s+(.+)$", r"\btuong thich voi\s+(.+)$",
        r"\bdung voi\s+(.+)$",
    )
    target = None
    for pattern in patterns:
        match = re.search(pattern, normalized)
        if match:
            target = match.group(1).strip()
            break
    if not target:
        return None
    target = re.sub(r"^(?:the|a|an)\s+", "", target)
    target_display = " ".join(word.capitalize() for word in target.split())
    product_facts = [f for f in facts if f["product_id"] == product["product_id"]]
    compatible = [f for f in product_facts if f["fact_key"] == "compatible_models"]
    if not compatible:
        return None
    listed = []
    for fact in compatible:
        value = fact["value"]
        listed.extend(value if isinstance(value, list) else [value])
    listed = [str(value).strip() for value in listed if str(value).strip()]
    citations = [{"claim": f"fact_{index + 1}", "fact": str(fact["fact_id"]), "rubric": None}
                 for index, fact in enumerate(compatible)]
    matching = [value for value in listed if _normalize_question(value) == target]
    if matching:
        return f"The verified product facts list this product as designed for {matching[0]}.", "answered", citations
    if listed:
        models = ", ".join(listed)
        return (f"The verified product facts list this product as designed for {models}, but do not verify compatibility "
                f"with {target_display}. I cannot confirm that it will fit."), "insufficient_evidence", citations
    return None


def direct_fact_answer(product: dict, facts: list[dict], message: str):
    """Answer a recognized catalog-attribute question without model interpretation."""
    requested = _requested_fact_keys(message)
    if not requested or not _is_specific_question(message):
        return None
    grouped = {}
    for fact in facts:
        if fact["product_id"] == product["product_id"] and fact["fact_key"] in requested:
            grouped.setdefault(fact["fact_key"], []).append(fact)
    conflicts = []
    for key, values in grouped.items():
        identities = {(repr(fact["value"]), str(fact.get("unit") or "")) for fact in values}
        source_kinds = {fact.get("source_kind") for fact in values}
        if len(identities) > 1 and len(source_kinds) > 1:
            unique_values = {}
            for fact in values:
                identity = (repr(fact["value"]), str(fact.get("unit") or ""))
                unique_values[identity] = fact
            conflicts.append({
                "product_id": product["product_id"], "fact_key": key,
                "values": [{
                    "value": fact["value"], "unit": fact.get("unit"),
                    "source_kind": fact.get("source_kind"), "source_ref": fact.get("source_ref"),
                    "fact_id": str(fact["fact_id"]),
                } for fact in unique_values.values()],
            })
    if conflicts:
        reply, citations = deterministic_fallback(product, facts, [], conflicts, message)
        return reply, "insufficient_evidence", citations
    reply, citations = deterministic_fallback(product, facts, [], [], message)
    outcome = "answered" if citations else "insufficient_evidence"
    if "swimming_suitability" in requested:
        outcome = "insufficient_evidence"
    return reply, outcome, citations


def deterministic_fallback(
    product: dict,
    facts: list[dict],
    findings: list[dict],
    conflicts: list[dict],
    message: str = "",
):
    selected = [f for f in facts if f["product_id"] == product["product_id"]]
    requested = _requested_fact_keys(message)
    text = re.sub(r"[^a-z0-9]+", " ", _normalize_question(message)).strip()
    relevant_conflicts = [c for c in conflicts if c["product_id"] == product["product_id"]
                          and (not requested or c["fact_key"] in requested)]
    conflict_keys = {conflict["fact_key"] for conflict in relevant_conflicts}
    if not requested and _is_specific_question(message):
        return (
            f"{product['product_name']} ({product['category']}): the verified catalog does not include the detail you asked about, so I will not guess.",
            [],
        )
    if requested:
        selected = [f for f in selected if f["fact_key"] in requested and f["fact_key"] not in conflict_keys]
    elif conflict_keys:
        selected = [f for f in selected if f["fact_key"] not in conflict_keys]
    water_facts = [fact for fact in selected if fact["fact_key"] == "water_resistance_depth"] if "swimming_suitability" in requested else []
    if "swimming_suitability" in requested:
        selected = [fact for fact in selected if fact["fact_key"] != "water_resistance_depth"]
    if not selected and not relevant_conflicts and not water_facts:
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
    for fact in water_facts:
        value = f"{fact['value']} {fact.get('unit') or ''}".strip()
        lines.append(f"- water_resistance_depth: {value} ({fact.get('source_kind') or 'source'})")
        citations.append({"claim":f"water_depth_{len(citations)+1}","fact":str(fact["fact_id"]),"rubric":None})
    if water_facts:
        lines.append("A listed water-resistance rating alone does not establish suitability for swimming.")
    if any(term in text for term in ("commute", "commuting", "daily travel")) and not any(
        fact["fact_key"] == "ideal_for" for fact in selected
    ):
        lines.append("The verified catalog does not state whether this product is suitable for daily commuting.")
    if any(term in text for term in ("limitation", "limitations", "missing information")):
        lines.append("The catalog may not contain every detail needed to assess this product.")
    for finding in findings:
        if finding["check"] == "compatibility" and finding["status"] == "unverified":
            lines.append(f"Compatibility with {finding['target_model']} is not verified by the available product facts.")
        elif finding["check"] == "budget" and finding["status"] == "over_or_unknown":
            lines.append("The product's price is over budget or could not be verified.")
    if relevant_conflicts:
        lines.append("The sources disagree about the requested detail, so I cannot verify one value.")
        lines.append("Conflicting source values are present; compare the source values above before deciding.")
        for conflict in relevant_conflicts:
            for value in conflict["values"]:
                value_text = f"{value['value']} {value.get('unit') or ''}".strip()
                lines.append(f"- Conflict {conflict['fact_key']}: {value_text} ({value['source_kind']})")
                citations.append({"claim":f"conflict_{len(citations)+1}","fact":value["fact_id"],"rubric":None})
        if "swimming_suitability" in requested:
            lines.append("These source ratings do not establish suitability for swimming.")
    return "\n".join(lines), citations


def deterministic_comparison_fallback(products, comparison_matrix, findings, conflicts, message):
    """Render a product-aligned evidence table without making unsupported recommendations."""
    normalized = _normalize_question(message)
    requested = requested_comparison_fact_keys(message)

    rows = [row for row in comparison_matrix if row["fact_key"] in requested]
    if not requested:
        # A generic comparison can safely surface only dimensions with evidence for every item.
        rows = [row for row in comparison_matrix if all(cell["status"] != "missing" for cell in row["products"])]
        rows = rows[:4]
    lines = ["Comparison based on verified catalog facts:"]
    citations = []
    complete = bool(rows)
    citation_index = 0
    for row in rows:
        lines.append(f"- {row['fact_key']}:")
        if row["status"] == "unit_mismatch":
            complete = False
            lines.append("  Values use incompatible or unrecognized units and cannot be fairly compared.")
        for cell in row["products"]:
            if cell["status"] == "missing":
                complete = False
                lines.append(f"  - {cell['product_name']}: not listed in the verified catalog.")
                continue
            if cell["status"] == "conflict":
                complete = False
                lines.append(f"  - {cell['product_name']}: conflicting source values are recorded.")
            if cell["status"] == "unit_mismatch":
                value_text = ", ".join(f"{item['value']} {item.get('unit') or ''}".strip() for item in cell["values"])
            else:
                value_text = f"{cell['value']} {cell.get('unit') or ''}".strip()
            if any(item.get("fact_key") == "wireless_speed_2_4ghz_turboqam" for item in cell["values"]):
                value_text += " (TurboQAM)"
            lines.append(f"  - {cell['product_name']}: {value_text}.")
            for fact_id in cell["fact_ids"]:
                citation_index += 1
                citations.append({"claim": f"comparison_fact_{citation_index}", "fact": fact_id, "rubric": None})
    for finding in findings:
        if finding["check"] == "budget":
            lines.append(f"- {next((product['product_name'] for product in products if product['product_id'] == finding['product_id']), finding['product_id'])}: "
                         f"{finding['status'].replace('_', ' ')} for budget {finding['budget']} INR.")
    for conflict in conflicts:
        if conflict["product_id"] not in {product["product_id"] for product in products}:
            continue
        lines.append(f"- {conflict['fact_key']} has conflicting active source values for "
                     f"{next((product['product_name'] for product in products if product['product_id'] == conflict['product_id']), conflict['product_id'])}.")
        for value in conflict["values"]:
            citation_index += 1
            citations.append({"claim": f"comparison_conflict_{citation_index}", "fact": value["fact_id"], "rubric": None})

    if not rows:
        complete = False
        lines.append("No verified catalog facts map to the requested comparison criterion.")
    use_case_unverified = False
    if any(term in normalized for term in ("rain", "rainy", "commute", "commuting")):
        use_case_row = next((row for row in rows if row["fact_key"] == "ideal_for"), None)
        use_case_terms = [term for term in ("rain", "water", "commut") if term in normalized]
        stated_for_each = bool(use_case_row) and all(
            cell["status"] != "missing"
            and any(term in str(item["value"]).casefold() for item in cell["values"] for term in use_case_terms)
            for cell in use_case_row["products"]
        )
        if not stated_for_each:
            complete = False
            use_case_unverified = True
            lines.append("The verified facts do not establish suitability for the stated rainy commute use case.")
    criterion = "quietness" if "quiet" in normalized or "noise" in normalized else (
        "suitability for the stated use" if any(term in normalized for term in ("rain", "commute", "water")) else "a preferred option"
    )
    if not complete and not use_case_unverified:
        lines.append(f"I cannot determine {criterion} fairly from the available evidence; missing or incompatible values are shown above.")
    elif rows:
        lines.append("These facts show the available differences; they do not establish an overall winner beyond your stated criteria.")
    return "\n".join(lines), "answered" if complete and citations else "insufficient_evidence", citations
