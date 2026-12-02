"""Catalog evidence checks for specific product phrases emitted by query understanding."""

from collections.abc import Callable
import re

from shopassist.llm.normalization import CATEGORY_SYNONYM_MAP
from shopassist.llm.transformation import grounded_phrase, mentioned


_LAPTOP_SLEEVE = re.compile(
    r"\b(?:laptop[-\s]+sleeves?|sleeves?\s+for\s+(?:an?\s+)?laptops?)\b",
    re.IGNORECASE,
)
_DUMBBELL = re.compile(r"\bdumbbells?\b", re.IGNORECASE)
_VI_HEADPHONES = re.compile(r"\btai\s+nghe\b", re.IGNORECASE)
_HEADPHONES = r"(?:headphones?|earphones?|earbuds?|headsets?|tai\s+nghe)"
_HEADPHONE_TITLE = re.compile(rf"\b{_HEADPHONES}\b", re.IGNORECASE)
_HEADPHONE_PART = r"(?:cases?|covers?|cables?|adapters?|cushions?|earpads?|eartips?)"
_HEADPHONE_ACCESSORY = re.compile(
    rf"\b(?:{_HEADPHONE_PART}\s+(?:for|compatible\s+with)\b|"
    rf"{_HEADPHONES}\s+(?:(?:charging|carrying|protective|replacement)\s+)?{_HEADPHONE_PART}\b)",
    re.IGNORECASE,
)
_VI_HEADPHONES = re.compile(r"\btai\s+nghe\b", re.IGNORECASE)
_HEADPHONES = r"(?:headphones?|earphones?|earbuds?|headsets?|tai\s+nghe)"
_HEADPHONE_TITLE = re.compile(rf"\b{_HEADPHONES}\b", re.IGNORECASE)
_HEADPHONE_PART = r"(?:cases?|covers?|cables?|adapters?|cushions?|earpads?|eartips?)"
_HEADPHONE_ACCESSORY = re.compile(
    rf"\b(?:{_HEADPHONE_PART}\s+(?:for|compatible\s+with)\b|"
    rf"{_HEADPHONES}\s+(?:(?:charging|carrying|protective|replacement)\s+)?{_HEADPHONE_PART}\b)",
    re.IGNORECASE,
)
_SPORTS_SHOES = re.compile(
    r"\b(?:sports?|running|training|tennis|badminton|football|cricket|basketball|gym)\s+shoes?\b",
    re.IGNORECASE,
)
_SPORTS_REQUEST = re.compile(
    r"\b(?:(men|women)['’]s\s+)?sports?\s+shoes?\b", re.IGNORECASE
)
_IDEAL_FOR = re.compile(r"(?:^|;)\s*Ideal For:\s*([^;]+)", re.IGNORECASE)


def requested_product_matcher(
    semantic_query: str, category: str | None
) -> Callable[[str, str], bool] | None:
    """Return a catalog matcher when the query requests a supported specific type."""
    if category == "Bags, Wallets & Belts" and _LAPTOP_SLEEVE.search(semantic_query):
        return lambda name, _: bool(_LAPTOP_SLEEVE.search(name))
    if category == "Sports & Fitness" and _DUMBBELL.fullmatch(semantic_query.strip()):
        return lambda name, _: bool(_DUMBBELL.search(name))
    if category == "Mobiles & Accessories" and _VI_HEADPHONES.search(semantic_query):
        return lambda name, _: bool(_HEADPHONE_TITLE.search(name)) and not _HEADPHONE_ACCESSORY.search(name)
    if category == "Mobiles & Accessories" and _VI_HEADPHONES.search(semantic_query):
        return lambda name, _: bool(_HEADPHONE_TITLE.search(name)) and not _HEADPHONE_ACCESSORY.search(name)
    if category != "Footwear" or not (request := _SPORTS_REQUEST.search(semantic_query)):
        return None

    audience = request.group(1)
    audience_pattern = re.compile(rf"\b(?:{audience}|unisex)\b", re.IGNORECASE) if audience else None

    def matches_sports_shoes(name: str, retrieval_text: str) -> bool:
        if not _SPORTS_SHOES.search(name):
            return False
        if audience_pattern is None:
            return True
        for part in retrieval_text.split("|"):
            section = part.strip()
            if section.startswith("Specifications:"):
                ideal_for = _IDEAL_FOR.search(section.removeprefix("Specifications:"))
                if ideal_for:
                    return bool(audience_pattern.search(ideal_for.group(1)))
        return bool(audience_pattern.search(name))

    return matches_sports_shoes


def catalog_product_matcher(semantic_query: str, category: str | None) -> Callable[[str, str], bool] | None:
    """Share the native recommendation product check with candidate selection."""
    text = semantic_query.casefold()
    matcher = requested_product_matcher(text, category)
    if matcher is not None:
        return matcher

    # Keep the existing aliases for specific requests whose catalog grouping is broad.
    special = next((term for term in ("wireless charging pad", "bluetooth speaker", "body cover") if term in text), None)
    translations = {"giày chạy bộ": "running shoes", "giày bệt": "flats"}
    translated = next((english for vietnamese, english in translations.items() if vietnamese in text), None)
    aliases = (term for term in CATEGORY_SYNONYM_MAP if mentioned(term, text))
    product_type = special or translated or max(aliases, key=len, default=None)
    if product_type is None:
        return None
    return lambda name, _: grounded_phrase(product_type, name)
