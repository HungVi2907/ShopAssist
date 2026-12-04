"""Verify contextual updates using confirmed shopper wording."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
import re
from unicodedata import normalize

from shopassist.api.price_adapter import PriceBoundaryAdapter
from shopassist.api.services.clarification import is_vague_reply
from shopassist.api.services.shopping_request import (
    FieldEvidence, PriceBound, ShoppingRequest, TurnEvidence, confirmed_request, merge_numeric_filters,
)
from shopassist.llm.constraints import CURRENCIES, parse_constraints, without_constraint_spans
from shopassist.llm.schemas import HardConstraints, QueryUnderstandingOutput
from shopassist.llm.shopping_turn import ShoppingFieldProposal, ShoppingTurnProposal
from shopassist.llm.transformation import grounded_phrase, mentioned, normalize_product_input, resolve_category


_VI_SPORTING_GOODS = re.compile(r"(?:tôi muốn )?(?:(?:tìm(?: mua)?|mua) )?đồ(?: dùng)? thể thao")
_EN_SPORTING_GOODS = re.compile(r"(?:(?:find|show me|i want) )?(?:sports gear|sporting goods)")
_VI_SHOES = re.compile(r"giày(?: thể thao)?(?: (?P<audience>nam|nữ))?")
_EN_SHOES = re.compile(r"(?:(?P<audience>men|women)['’]s )?(?:sports )?shoes?")
_DUMBBELL_NAMES = frozenset({"tạ tay", "dumbbell", "dumbbells"})
_EQUIPMENT_LABELS = frozenset({"dụng cụ", "dụng cụ tập", "dụng cụ thể thao", "equipment", "training equipment"})
_NEW_REQUEST = re.compile(r"^(?:(?:thôi|instead)\s*[,.;]?\s*)?(?:tìm|mua|tôi muốn|find|show me|i want)\b", re.I)
_BUDGET_CHANGE = re.compile(r"^(?:tăng lên|giảm xuống|đổi ngân sách thành|nâng ngân sách lên)\s+", re.I)
_INR_CURRENCY = r"(?:INR|Rs\.?|rupees?|₹)"
_BARE_BUDGET = re.compile(rf"(?:{_INR_CURRENCY}\s*\d[\d.,]*|\d[\d.,]*(?:\s*{_INR_CURRENCY})?)", re.I)
_PRICE_TOKEN = re.compile(r"\d+(?:[.,]\d+)*")
_PRODUCT_NON_ANSWERS = _EQUIPMENT_LABELS | {"đồ tập", "đồ để tập", "something for sports"}


def start_sporting_goods_request(source: FieldEvidence) -> ShoppingRequest | None:
    text = source.normalized_text
    parsed = parse_constraints(text)
    if parsed.issues or any(
        bound is not None and not isfinite(bound) for bound in (parsed.min_price, parsed.max_price)
    ):
        return None

    # Match the request after removing verified price and rating phrases and their currency marker.
    product = without_constraint_spans(text, parsed.spans)
    product = " ".join(normalize_product_input(CURRENCIES.sub(" ", product)).casefold().split()).strip(" .?!")
    vietnamese = _VI_SPORTING_GOODS.fullmatch(product) is not None
    if not vietnamese and not _EN_SPORTING_GOODS.fullmatch(product):
        return None

    resolution = PriceBoundaryAdapter.resolve(text, parsed.min_price, parsed.max_price)
    if not resolution.is_resolved:
        return None

    request = confirmed_request(
        QueryUnderstandingOutput(
            semantic_query=product,
            hard_constraints=HardConstraints(
                min_price=parsed.min_price, max_price=parsed.max_price,
                min_rating=parsed.min_rating, currency=parsed.currency,
            ),
        ),
        resolution.semantics,
        source,
        lifecycle="clarifying",
    )
    return ShoppingRequest(
        request_id=request.request_id,
        fields=request.fields.model_copy(update={"use_case": "sports"}),
        evidence={**request.evidence, "use_case": source},
        clarification_field="product_type",
    )


def unresolved_sporting_reply(
    request: ShoppingRequest | None, text: str, restatement: ShoppingRequest | None = None,
) -> bool:
    if request is None or request.fields.use_case != "sports" or request.unresolved_field != "product_type":
        return False
    if is_vague_reply(text) or " ".join(normalize_product_input(text).casefold().split()).strip(" .?!") in _PRODUCT_NON_ANSWERS:
        return True
    return restatement is not None and all(
        getattr(restatement.fields, field) in (None, getattr(request.fields, field))
        for field in ("min_price", "max_price", "min_rating")
    )


def merge_sporting_restatement(active: ShoppingRequest | None, draft: ShoppingRequest) -> ShoppingRequest | None:
    """Apply newly grounded filters without restarting the same unresolved request."""
    if active is None or active.fields.use_case != "sports" or active.unresolved_field != "product_type":
        return draft
    return merge_numeric_filters(active, draft)


def resolve_sporting_goods_reply(
    request: ShoppingRequest | None, source: FieldEvidence,
) -> tuple[ShoppingRequest, str] | None:
    if (
        request is None
        or request.fields.use_case != "sports"
        or request.unresolved_field != "product_type"
    ):
        return None

    text = " ".join(normalize_product_input(source.text).casefold().split()).strip(" .?!")
    match = _VI_SHOES.fullmatch(text) or _EN_SHOES.fullmatch(text)
    if match is None and text not in _DUMBBELL_NAMES:
        return None

    audience = match["audience"] if match else None
    audience = {"nam": "men", "nữ": "women"}.get(audience, audience)
    product_type = "shoes" if match else "dumbbell"
    evidence = {name: value for name, value in request.evidence.items() if name != "semantic_query"}
    evidence.update(product_type=source, category=source)
    if audience is not None:
        evidence["audience"] = source
    else:
        evidence.pop("audience", None)

    ready = ShoppingRequest(
        request_id=request.request_id,
        lifecycle="ready_to_search",
        fields=request.fields.model_copy(update={
            "semantic_query": None, "product_type": product_type,
            "category": resolve_category(product_type), "audience": audience,
        }),
        evidence=evidence,
        questions_asked=request.questions_asked,
    )
    return ready, _sports_shoe_query(audience) if match else product_type


def _sports_shoe_query(audience: str | None) -> str:
    return f"{audience}'s sports shoes" if audience else "sports shoes"


@dataclass(frozen=True)
class ShoppingTurnDecision:
    request: ShoppingRequest | None = None
    semantic_query: str | None = None
    new_product: str | None = None


def can_parse_independent_query(text: str) -> bool:
    """Check for a named catalog product in a turn that is not a budget revision."""
    return _BUDGET_CHANGE.match(text) is None and resolve_category(normalize_product_input(text)) is not None


def bare_budget_text(text: str) -> str | None:
    phrase = text.rstrip(" .?!")
    return phrase if _BARE_BUDGET.fullmatch(phrase) else None


def resolve_explicit_budget_update(active: ShoppingRequest, source: FieldEvidence) -> ShoppingTurnDecision | None:
    """Verify a complete price-only phrase without requiring a model proposal."""
    return _verify_budget_revision(active, source)


def validate_shopping_proposal(
    proposal: ShoppingTurnProposal,
    active: ShoppingRequest | None,
    source: FieldEvidence,
    sporting_goods: ShoppingRequest | None,
) -> ShoppingTurnDecision | None:
    updates = {}
    text = source.normalized_text
    for update in proposal.updates:
        if not update.evidence.strip() or normalize("NFC", update.evidence) not in text:
            continue
        if update.field in updates:
            return None
        updates[update.field] = update

    followup = resolve_sporting_goods_reply(active, source)
    if followup is not None:
        return _verify_supplement(proposal.action, updates, followup)
    if proposal.action == "revise" and active is not None and set(updates) == {"max_price"}:
        return _verify_budget_revision(active, source, updates["max_price"])
    if proposal.action != "new_request":
        return None

    if sporting_goods is not None:
        use_case = updates.pop("use_case", None) or updates.pop("product_type", None)
        if not use_case or use_case.value.casefold() not in {"sports", "sports gear", "sporting goods"} or not any(
            mentioned(word, use_case.evidence) for word in ("thể thao", "sports", "sporting goods")
        ):
            return None
        if updates:
            price = sporting_goods.fields.max_price
            if set(updates) != {"max_price"} or price is None or not _supports_price(updates["max_price"], price.amount):
                return None
        return ShoppingTurnDecision(request=sporting_goods)

    product = updates.get("product_type")
    if product is None or not grounded_phrase(product.value, product.evidence):
        return None
    category = resolve_category(product.value)
    if not category or resolve_category(source.text) != category:
        return None
    if active and active.unresolved_field and not _NEW_REQUEST.match(source.text):
        return None
    # The ordinary query-understanding stage verifies the new topic and its constraints.
    return ShoppingTurnDecision(new_product=product.value)


def _verify_supplement(
    action: str, updates: dict[str, ShoppingFieldProposal], followup: tuple[ShoppingRequest, str],
) -> ShoppingTurnDecision | None:
    request, semantic_query = followup
    product = updates.get("product_type")
    if action != "supplement" or product is None or product.value.casefold() != "shoes":
        return None
    if not any(mentioned(word, product.evidence) for word in ("giày", "shoes", "shoe")):
        return None
    audience = request.fields.audience
    if audience is None:
        return ShoppingTurnDecision(request, semantic_query) if set(updates) == {"product_type"} else None
    audience_update = updates.get("audience")
    words = ("nam", "men") if audience == "men" else ("nữ", "women")
    if (
        set(updates) == {"product_type", "audience"}
        and audience_update is not None
        and audience_update.value.casefold() == audience
        and any(mentioned(word, audience_update.evidence) for word in words)
    ):
        return ShoppingTurnDecision(request, semantic_query)
    return None


def _supports_price(update: ShoppingFieldProposal, amount: float) -> bool:
    if not re.fullmatch(r"\d+(?:\.\d+)?", update.value) or float(update.value) != amount:
        return False
    for token in _PRICE_TOKEN.findall(update.evidence):
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", token) and float(token.replace(".", "")) == amount:
            return True
        if re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", token) and float(token.replace(",", "")) == amount:
            return True
    return False


def _verify_budget_revision(
    active: ShoppingRequest, source: FieldEvidence, proposal: ShoppingFieldProposal | None = None,
) -> ShoppingTurnDecision | None:
    text = source.normalized_text
    explicit_change = _BUDGET_CHANGE.match(text) if proposal is not None else None
    phrase = text[explicit_change.end():] if explicit_change else text
    phrase = phrase.strip(" ?!")
    inherit_operator = explicit_change is not None and bare_budget_text(phrase) is not None
    price_text = f"dưới {phrase}" if inherit_operator else phrase
    parsed = parse_constraints(price_text)
    amount = parsed.max_price
    if parsed.issues or amount is None or len(parsed.spans) != 1 or parsed.min_rating is not None or parsed.min_price is not None:
        return None
    start, end = parsed.spans[0]
    if CURRENCIES.sub(" ", price_text[:start] + price_text[end:]).strip(" .?!"):
        return None
    if not isfinite(amount) or (proposal is not None and not _supports_price(proposal, amount)):
        return None
    if inherit_operator:
        ceiling = active.fields.max_price
        if ceiling is None:
            return None
        operator = ceiling.operator
        previous = active.evidence["max_price"]
        operator_source = previous.operator_source or TurnEvidence(turn_id=previous.turn_id, text=previous.text)
        evidence = FieldEvidence(turn_id=source.turn_id, text=source.text, operator_source=operator_source)
    else:
        resolution = PriceBoundaryAdapter.resolve(price_text, None, amount)
        if not resolution.is_resolved:
            return None
        operator = "<=" if resolution.semantics["max_inclusive"] else "<"
        evidence = source

    floor = active.fields.min_price
    if floor and (amount < floor.amount or (amount == floor.amount and (floor.operator == ">" or operator == "<"))):
        return None

    semantic = active.fields.semantic_query or active.fields.product_type
    if active.fields.use_case == "sports" and active.fields.product_type == "shoes":
        semantic = _sports_shoe_query(active.fields.audience)
    elif active.fields.use_case == "sports" and active.fields.product_type == "dumbbell":
        semantic = "dumbbell"
    if active.lifecycle == "ready_to_search" and not semantic:
        return None
    request = active.model_copy(update={
        "fields": active.fields.model_copy(update={"max_price": PriceBound(amount=amount, operator=operator)}),
        "evidence": {**active.evidence, "max_price": evidence},
    })
    return ShoppingTurnDecision(request, semantic if request.lifecycle == "ready_to_search" else None)
