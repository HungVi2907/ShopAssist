"""Conservative normalization and description extraction for catalog facts."""

from __future__ import annotations

from decimal import Decimal
import html
import re
from typing import Any

from .config import DomainConfig


NUMERIC_UNIT = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(mAh|Ah|Wh|GHz|MHz|Gbps|Mbps|GB|TB|MB|mm|cm|kg|g|m|ATM|bar|years?|months?)\s*$", re.I)
SIMPLE_WARRANTY = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*(years?|months?)"
    r"(?:\s+(?:manufacturer|manufacture|manufacturing|seller|india|domestic|carry|in|limited|replacement|warranty|defects|of|on|product))*\s*$",
    re.I,
)
DESCRIPTION_PATTERNS = {
    "warranty": re.compile(r"\b(?:warranty\s*:?\s*(\d+(?:\.\d+)?)\s*(months?|years?)|(\d+(?:\.\d+)?)\s*(months?|years?)\s+warranty)\b", re.I),
    "water_resistance_depth": re.compile(r"\bwater[ -]resistan\w*\s*(?:depth\s*)?(?::|of|to|up\s+to|for\s+up\s+to)?\s*(\d+(?:\.\d+)?)\s*(m|metres?|meters?|ATM|bar)\b", re.I),
    "battery_capacity": re.compile(r"\b(?:battery\s+capacity|capacity)\s*:\s*(\d+(?:\.\d+)?)\s*(mAh|Wh)\b", re.I),
    "compatible_models": re.compile(r"\b(?:designed\s+for|compatible\s+with)\s*:\s*([A-Za-z][A-Za-z0-9 /().+\-]{2,70})(?=\s*[,;.]|\s+(?:Closure|Color|Material|Features|Warranty|Specifications)\b|$)", re.I),
}


def canonical_key(raw_key: str, config: DomainConfig) -> str:
    needle = raw_key.casefold().strip()
    for key, aliases in config.spec_aliases.items():
        if needle in {alias.casefold().strip() for alias in aliases}:
            return key
    return re.sub(r"[^a-z0-9]+", "_", needle).strip("_") or "unknown_spec"


def classify_product(name: str, specs: list[dict[str, Any]], config: DomainConfig) -> str:
    lowered = name.casefold()
    raw_keys = {str(item.get("key", "")).casefold() for item in specs}
    for domain in config.sub_domains:
        if any(keyword.casefold() in lowered for keyword in domain.name_keywords):
            return domain.key
        if any(key.casefold() in raw_keys for key in domain.spec_keys):
            return domain.key
    return "general"


def _number(value: str) -> int | float:
    number = Decimal(value)
    return int(number) if number == number.to_integral_value() else float(number)


def normalize_value(raw_value: Any, target_unit: str | None) -> tuple[Any, str | None]:
    """Convert only exact, unambiguous unit strings; retain other values verbatim."""
    if raw_value is None:
        return None, None
    if not isinstance(raw_value, str) or not target_unit:
        return raw_value, None
    if target_unit == "month":
        warranty = SIMPLE_WARRANTY.fullmatch(raw_value)
        if warranty:
            number, unit = warranty.groups()
            factor = Decimal(12) if unit.casefold().startswith("year") else Decimal(1)
            return _number(str(Decimal(number) * factor)), "month"
    match = NUMERIC_UNIT.fullmatch(raw_value)
    if not match:
        return raw_value.strip(), None
    number, unit = match.groups()
    lower = unit.lower()
    target = target_unit.lower()
    conversion = {
        ("cm", "mm"): Decimal(10),
        ("kg", "g"): Decimal(1000),
        ("gbps", "mbps"): Decimal(1000),
        ("ah", "mah"): Decimal(1000),
        ("year", "month"): Decimal(12),
        ("years", "month"): Decimal(12),
        ("months", "month"): Decimal(1),
        ("metre", "m"): Decimal(1),
        ("meter", "m"): Decimal(1),
    }
    factor = Decimal(1) if lower == target else conversion.get((lower, target))
    if factor is None:
        return raw_value.strip(), None
    normalized = Decimal(number) * factor
    return _number(str(normalized)), target_unit


def clean_description(value: str | None) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", value or ""))
    return re.sub(r"\s+", " ", text).strip()


def extract_description_facts(description: str | None) -> list[tuple[str, Any, str | None]]:
    text = clean_description(description)
    facts: list[tuple[str, Any, str | None]] = []
    if not text:
        return facts
    warranty = DESCRIPTION_PATTERNS["warranty"].search(text)
    if warranty:
        number = warranty.group(1) or warranty.group(3)
        unit = warranty.group(2) or warranty.group(4)
        value, canonical_unit = normalize_value(f"{number} {unit}", "month")
        if canonical_unit:
            facts.append(("warranty", value, canonical_unit))
    resistance = DESCRIPTION_PATTERNS["water_resistance_depth"].search(text)
    if resistance:
        number, unit = resistance.groups()
        unit = "m" if unit.casefold() in {"metre", "metres", "meter", "meters"} else unit.upper() if unit.casefold() in {"atm", "bar"} else "m"
        facts.append(("water_resistance_depth", _number(number), unit))
    capacity = DESCRIPTION_PATTERNS["battery_capacity"].search(text)
    if capacity:
        number, unit = capacity.groups()
        facts.append(("battery_capacity", _number(number), "mAh" if unit.lower() == "mah" else "Wh"))
    compatibility = DESCRIPTION_PATTERNS["compatible_models"].search(text)
    if compatibility:
        model = compatibility.group(1).strip(" .,:;-")
        if model and not model.casefold().startswith("for ") and "above mentioned" not in model.casefold():
            facts.append(("compatible_models", [model], None))
    return facts
