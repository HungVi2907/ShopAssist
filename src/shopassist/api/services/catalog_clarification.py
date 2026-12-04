"""Recognize verifiable catalog ambiguity and resolve short, grounded answers."""

from __future__ import annotations

from math import isfinite
import re

from shopassist.api.price_adapter import PriceBoundaryAdapter
from shopassist.api.services.shopping_request import (
    FieldEvidence, PriceBound, ShoppingFields, ShoppingRequest, confirmed_request, merge_numeric_filters,
)
from shopassist.llm.constraints import CURRENCIES, ParsedConstraints, parse_constraints, without_constraint_spans
from shopassist.llm.normalization import CANONICAL_CATEGORIES_LOWER, CATEGORY_SYNONYM_MAP
from shopassist.llm.schemas import HardConstraints, QueryUnderstandingOutput
from shopassist.llm.transformation import normalize_product_input, normalized_phrase, resolve_category

_GROUP_ALIASES = {
    "electronics": "Electronics", "đồ điện tử": "Electronics", "thiết bị điện tử": "Electronics",
    "điện tử": "Electronics",
    "accessories": "Accessories", "phụ kiện": "Accessories", "phụ kiện laptop": "Accessories",
    "home goods": "Home goods", "đồ gia dụng": "Home goods", "đồ dùng gia đình": "Home goods",
}
_GROUP_CATEGORIES = {
    "Electronics": {"Computers", "Mobiles & Accessories", "Cameras & Accessories"},
    "Accessories": {"Computers", "Mobiles & Accessories", "Cameras & Accessories", "Bags, Wallets & Belts", "Watches"},
    "Home goods": {"Furniture", "Home Furnishing", "Home Decor & Festive Needs", "Home Improvement", "Kitchen & Dining"},
}
_PRODUCT_ALIASES = {
    "tai nghe": "headphones", "điện thoại": "phone", "bàn phím": "keyboard", "chuột máy tính": "mouse",
    "máy tính xách tay": "laptop", "túi chống sốc laptop": "laptop sleeve", "laptop sleeve": "laptop sleeve",
    "sạc dự phòng": "power bank", "ghế": "chair", "gối": "pillow", "nồi áp suất": "pressure cooker",
}
_EXACT_CATALOG_PRODUCTS = {normalized_phrase(alias): alias for alias in CATEGORY_SYNONYM_MAP}
_SHOPPING_PREFIX = re.compile(
    r"^(?:(?:tôi muốn )?(?:tìm(?: mua)?|mua)|find|show me|i want(?: to buy)?)\s+", re.I,
)
_VI_CATALOG_INQUIRY = re.compile(r"(?:(?:shop|cửa hàng)(?: (?:mình|bạn))? )?(?:có(?: bán)?|bán) (?P<group>.+) (?:không|ko|chứ)")
_APPROXIMATE_PRICE = re.compile(
    r"(?P<product>.+?)\s+(?P<operator>around|about|approximately|khoảng|tầm)\s+"
    r"(?P<amount>\d+(?:[.,]\d+)*)(?:\s*INR)?[.?!]?", re.I,
)
_CEILING_OPERATORS = {
    "<": "<", "dưới": "<", "under": "<", "below": "<",
    "<=": "<=", "≤": "<=", "tối đa": "<=", "up to": "<=", "at most": "<=",
}


def _name(text: str) -> str:
    return " ".join(normalize_product_input(text).casefold().split()).strip(" .?!")


def is_unsupported_clothing_inquiry(text: str) -> bool:
    inquiry = _VI_CATALOG_INQUIRY.fullmatch(_name(text))
    return (
        inquiry is not None
        and inquiry["group"] in {"quần áo", "trang phục"}
        and "clothing" not in CANONICAL_CATEGORIES_LOWER
    )


def _catalog_product(text: str) -> tuple[str, str] | None:
    name = _name(text)
    product = _PRODUCT_ALIASES.get(name) or _EXACT_CATALOG_PRODUCTS.get(normalized_phrase(name))
    category = resolve_category(product) if product else None
    return (product, category) if product and category else None


def _without_numbers(text: str, parsed: ParsedConstraints) -> str:
    return CURRENCIES.sub(" ", without_constraint_spans(text, parsed.spans))


def catalog_query_label(text: str, parsed: ParsedConstraints) -> str:
    return _SHOPPING_PREFIX.sub("", _name(_without_numbers(text, parsed)))


def _approximate_amount(match: re.Match[str]) -> float | None:
    prefix = "dưới" if match["operator"].casefold() in {"khoảng", "tầm"} else "under"
    parsed = parse_constraints(f"{prefix} {match['amount']} INR")
    return parsed.max_price if not parsed.issues and parsed.max_price is not None and isfinite(parsed.max_price) else None


def _approximate_price(text: str) -> re.Match[str] | None:
    return _APPROXIMATE_PRICE.fullmatch(_SHOPPING_PREFIX.sub("", text))


def start_catalog_clarification(source: FieldEvidence) -> ShoppingRequest | None:
    text = source.normalized_text
    approximate = _approximate_price(text)
    if approximate:
        product = _catalog_product(approximate["product"])
        if product is not None and _approximate_amount(approximate) is not None:
            semantic, category = product
            return ShoppingRequest(
                fields=ShoppingFields(semantic_query=semantic, product_type=semantic, category=category),
                evidence={field: source for field in ("semantic_query", "product_type", "category")},
                clarification_field="max_price", clarification_source=source,
            )

    parsed = parse_constraints(text)
    if parsed.issues or any(bound is not None and not isfinite(bound) for bound in (parsed.min_price, parsed.max_price)):
        return None
    label = catalog_query_label(text, parsed)
    if inquiry := _VI_CATALOG_INQUIRY.fullmatch(label):
        label = inquiry["group"]
    group = _GROUP_ALIASES.get(label) or CANONICAL_CATEGORIES_LOWER.get(label)
    if group is None:
        return None
    resolution = PriceBoundaryAdapter.resolve(text, parsed.min_price, parsed.max_price)
    if not resolution.is_resolved:
        return None
    request = confirmed_request(QueryUnderstandingOutput(
        semantic_query=label, hard_constraints=HardConstraints(
            min_price=parsed.min_price, max_price=parsed.max_price, min_rating=parsed.min_rating,
        ),
    ), resolution.semantics, source, lifecycle="clarifying")
    # A catalog group is too broad to serve as the product search query.
    return request.model_copy(update={
        "fields": request.fields.model_copy(update={"semantic_query": None, "category": None}),
        "evidence": {field: evidence for field, evidence in request.evidence.items()
                     if field not in {"semantic_query", "category"}},
        "clarification_group": group, "clarification_field": "product_type", "clarification_source": source,
    })


def resolve_catalog_clarification(
    request: ShoppingRequest | None, source: FieldEvidence,
) -> tuple[ShoppingRequest, str] | None:
    if request is None or request.clarification_source is None:
        return None
    if request.unresolved_field == "max_price":
        return _resolve_ceiling(request, source)
    group = request.clarification_group
    if group is None or request.unresolved_field != "product_type":
        return None
    product = _catalog_product(source.text)
    if product is None:
        return None
    semantic, category = product
    if category not in _GROUP_CATEGORIES.get(group, {group}):
        return None
    fields = {"semantic_query": semantic, "product_type": semantic, "category": category}
    ready = _ready_request(request, fields, {field: source for field in fields})
    return ready, semantic


def merge_catalog_draft(active: ShoppingRequest | None, draft: ShoppingRequest) -> ShoppingRequest | None:
    """Keep the question count when the same blocker is repeated or restated."""
    if active is not None and active.unresolved_field == "product_type" and draft.unresolved_field == "max_price":
        group = active.clarification_group
        if group and draft.fields.category in _GROUP_CATEGORIES.get(group, {group}):
            return active.model_copy(update={
                "fields": active.fields.model_copy(update=draft.fields.model_dump(exclude_defaults=True)),
                "evidence": {**active.evidence, **draft.evidence},
                "clarification_field": "max_price", "clarification_group": None,
                "clarification_source": draft.clarification_source, "pending_question": None,
            })
    if (
        active is None or active.clarification_source is None
        or active.unresolved_field != draft.unresolved_field
        or active.clarification_group != draft.clarification_group
        or active.fields.product_type != draft.fields.product_type
    ):
        return draft
    if draft.unresolved_field != "max_price" or draft.clarification_source is None:
        return merge_numeric_filters(active, draft)
    old_amount = _approximate_price(active.clarification_source.normalized_text)
    new_amount = _approximate_price(draft.clarification_source.normalized_text)
    if old_amount and new_amount and _approximate_amount(old_amount) != _approximate_amount(new_amount):
        return active.model_copy(update={"clarification_source": draft.clarification_source})
    return active


def _resolve_ceiling(request: ShoppingRequest, source: FieldEvidence) -> tuple[ShoppingRequest, str] | None:
    original = request.clarification_source
    semantic = request.fields.semantic_query
    if original is None or semantic is None:
        return None
    operator = _CEILING_OPERATORS.get(_name(source.text))
    if operator:
        approximate = _approximate_price(original.normalized_text)
        amount = _approximate_amount(approximate) if approximate else None
        evidence = FieldEvidence(turn_id=source.turn_id, text=source.text, amount_source=original)
    else:
        text = source.normalized_text
        parsed = parse_constraints(text)
        amount = parsed.max_price
        if parsed.issues or parsed.min_price is not None or len(parsed.spans) != 1 or _name(_without_numbers(text, parsed)):
            return None
        resolution = PriceBoundaryAdapter.resolve(text, None, amount)
        if not resolution.is_resolved:
            return None
        operator = "<=" if resolution.semantics.get("max_inclusive") else "<"
        evidence = source
    if amount is None or not isfinite(amount) or (request.fields.min_price and amount < request.fields.min_price.amount):
        return None
    return _ready_request(request, {"max_price": PriceBound(amount=amount, operator=operator)}, {"max_price": evidence}), semantic


def _ready_request(request: ShoppingRequest, fields: dict, evidence: dict) -> ShoppingRequest:
    return ShoppingRequest(
        request_id=request.request_id, lifecycle="ready_to_search",
        fields=request.fields.model_copy(update=fields), evidence={**request.evidence, **evidence},
        questions_asked=request.questions_asked,
    )
