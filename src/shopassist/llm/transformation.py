"""Pure query-grounded transformation and semantic validation; no inference."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
import re
from unicodedata import normalize

from pydantic import BaseModel, ConfigDict
from shopassist.llm.constraints import parse_constraints
from shopassist.llm.normalization import CATEGORY_SYNONYM_MAP, normalize_brand, normalize_category
from shopassist.llm.refinement_rules import is_out_of_domain_query
from shopassist.llm.schemas import HardConstraints, QueryUnderstandingOutput


class ExtractedShoppingIntent(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    product: str | None
    brand: str | None
    budget: str | None
    rating: str | None
    preferences: list[str]


class SemanticStatus(str, Enum):
    VERIFIED = 'VERIFIED'
    DETERMINISTICALLY_CORRECTABLE = 'DETERMINISTICALLY_CORRECTABLE'
    CLARIFICATION_REQUIRED = 'CLARIFICATION_REQUIRED'


@dataclass
class SemanticValidation:
    output: QueryUnderstandingOutput
    status: SemanticStatus
    issues: list[str]
    corrections: list[str]
    transformed: QueryUnderstandingOutput | None = None


_VIETNAMESE_SPORTS_SHOES = re.compile(
    r"\bgiày\s+thể\s+th(?:ao|eo)(?:\s+(nam|nữ))?\b", re.IGNORECASE
)
_SPORTS_SHOE_INPUT = re.compile(
    r"^(?P<prefix>(?:(?:tôi\s+)?(?:muốn\s+mua|cần\s+mua|mua|tìm)\s+)?)"
    r"(?:giày|già|giả)\s+thể\s+th(?:ao|eo)\b",
    re.IGNORECASE,
)
_SPORTS_SHOES = re.compile(r"\bsports?\s+(?:shoe|shoes|shose)\b", re.IGNORECASE)
_SHOE_TYPO = re.compile(r"\bshose\b", re.IGNORECASE)
_SHOE_EXTRACTION = re.compile(
    r"(?:(?:men|women)['’]s\s+)?(?:running shoes?|sports? shoes?|sneakers?|shoes?)",
    re.IGNORECASE,
)
_LAPTOP_SLEEVE = re.compile(
    r"\b(?:laptop[-\s]+sleeves?|sleeves?\s+for\s+(?:an?\s+)?laptops?)\b",
    re.IGNORECASE,
)
_SHOE_AUDIENCE = {None: "", "nam": "men's ", "nữ": "women's "}


@lru_cache(maxsize=4096)
def phrase_pattern(text: str):
    return re.compile(r'(?<!\w)' + re.escape(text.strip()) + r'(?!\w)', re.I)


def mentioned(text: str | None, query: str) -> bool:
    return bool(text and phrase_pattern(text).search(query))


def normalized_phrase(text: str) -> str:
    """Bounded lexical equivalents, not edit-distance or category-wide matching."""
    text = re.sub(r'[-_]', ' ', text.casefold()).strip()
    for source,target in (('wireless charging pad','wireless charger'),
                          ('running footwear','running shoes'),('gaming notebook','gaming laptop')):
        text = re.sub(r'\b'+source+r'\b',target,text)
    tokens = text.split()
    singular = {k[:-1] for k in CATEGORY_SYNONYM_MAP if k.endswith('s') and ' ' not in k}
    return ' '.join(t[:-3]+'y' if t.endswith('ies') else
                    t[:-1] if t.endswith('s') and (t[:-1] in singular or t in CATEGORY_SYNONYM_MAP or t in ('parties','chargers','laptops','speakers')) else t
                    for t in tokens)


def grounded_phrase(text: str | None, query: str) -> bool:
    return bool(text and (mentioned(text,query) or mentioned(normalized_phrase(text),normalized_phrase(query))))


def normalize_product_input(query: str) -> str:
    """Repair known spelling variants of the requested Vietnamese product."""
    return _SPORTS_SHOE_INPUT.sub(r"\g<prefix>giày thể thao", normalize("NFC", query))


def _normalize_product_wording(text: str) -> str:
    text = _VIETNAMESE_SPORTS_SHOES.sub(
        lambda match: _SHOE_AUDIENCE[match.group(1).casefold() if match.group(1) else None] + "sports shoes",
        normalize_product_input(text),
    )
    text = _SPORTS_SHOES.sub("sports shoes", text)
    text = _SHOE_TYPO.sub("shoes", text)
    return _LAPTOP_SLEEVE.sub("laptop sleeve", text)


def grounded_preferences(preferences: list[str], query: str) -> list[str]:
    """Copy supported source wording; only repair bounded plural/style variants."""
    result = []
    words = list(re.finditer(r"[\w'-]+",query))
    for preference in preferences:
        candidate = preference.strip().lower()
        if mentioned(candidate,query):
            result.append(candidate); continue
        if candidate in ("men's","men's style","women's","women's style"):
            candidate = 'for women' if candidate.startswith('women') else 'for men'
        candidate = re.sub(r'\s+(?:material|style)$','',candidate)
        for start in range(len(words)):
            for size in range(1,min(8,len(words)-start)+1):
                source = query[words[start].start():words[start+size-1].end()]
                if normalized_phrase(source)==normalized_phrase(candidate):
                    result.append(source.lower()); break
            else:
                continue
            break
    return list(dict.fromkeys(result))


_CATEGORY_ALIASES = {
    **{normalized_phrase(alias): category for alias, category in CATEGORY_SYNONYM_MAP.items()},
    "bluetooth speaker": "Mobiles & Accessories",
    "giày": "Footwear",
    "điện thoại": "Mobiles & Accessories",
    "máy tính xách tay": "Computers",
    "đồng hồ": "Watches",
    "tai nghe": "Mobiles & Accessories",
    "laptop sleeve": "Bags, Wallets & Belts",
}


def _category_matches(text: str) -> list[tuple[int, str]]:
    normalized = normalized_phrase(text)
    return [(len(alias), category) for alias, category in _CATEGORY_ALIASES.items() if mentioned(alias, normalized)]


def resolve_category(product: str | None) -> str | None:
    if not product:
        return None
    # Longest product phrase wins; reject unresolved ties across categories.
    matches = _category_matches(product)
    if not matches:
        normalized = normalized_phrase(product)
        return normalize_category(normalized) if normalized in _CATEGORY_ALIASES.values() else None
    longest = max(n for n,v in matches)
    categories = {v for n,v in matches if n == longest}
    return categories.pop() if len(categories) == 1 else None


def _grounded_product(product: str | None, raw_query: str) -> str | None:
    if not product or not product.strip():
        return None
    source = normalize_product_input(raw_query)
    normalized_query = _normalize_product_wording(source)
    normalized_product = _normalize_product_wording(product.strip())
    if mentioned("laptop sleeve", normalized_query) and normalized_product.casefold() in {
        "laptop", "laptop sleeve", "sleeve", "sleeves",
    }:
        # The source specifies an accessory even when extraction only kept "laptop".
        return "laptop sleeve"
    if (
        normalized_query != source
        and mentioned("sports shoes", normalized_query)
        and _SHOE_EXTRACTION.fullmatch(normalized_product)
    ):
        if {category for _, category in _category_matches(normalized_query)} != {"Footwear"}:
            return None
        if _VIETNAMESE_SPORTS_SHOES.search(source):
            # Use the broader source product type when the model guessed a subtype.
            return "sports shoes"
    if grounded_phrase(normalized_product, normalized_query) or grounded_phrase(product, source):
        return normalized_product
    return None


def validate_against_query(raw_query: str, output: QueryUnderstandingOutput,
                           catalog_brands: set[str] | None = None) -> SemanticValidation:
    """Replace numeric slots only from raw evidence; fail closed on uncertainty."""
    out = output.model_copy(deep=True)
    parsed = parse_constraints(raw_query)
    issues = list(parsed.issues); corrections = []
    for key in ('min_price','max_price','min_rating','currency'):
        before, after = getattr(out.hard_constraints,key), getattr(parsed,key)
        if before != after:
            corrections.append(f'{key}: {before!r} -> {after!r} from original query')
        setattr(out.hard_constraints,key,after)
    raw_brand = out.hard_constraints.brand
    brand = None if (raw_brand or '').strip().casefold() in ('unknown','not specified','not provided') else normalize_brand(raw_brand,catalog_brands)
    # Ignore catalog compatibility targets; a cover for Honda is not a Honda cover.
    manufacturer_query = re.split(r'\b(?:for|compatible with)\b',raw_query,flags=re.I)[0]
    known = {b for b in catalog_brands or set() if len(b)>2 and mentioned(b,manufacturer_query)}
    if not brand and len(known)==1:
        found = next(iter(known))
        # Recover only explicit maker syntax, not every incidental catalog token.
        if re.search(r'(?:^|\b(?:by|brand|from)\s+)' + re.escape(found) + r'\b',raw_query,re.I):
            brand = found
            corrections.append('Recovered explicitly named catalog manufacturer from original query.')
    if brand and not mentioned(brand, raw_query):
        out.hard_constraints.brand = None
        issues.append('Extracted brand is unsupported by the original query.')
    else:
        out.hard_constraints.brand = normalize_brand(brand,catalog_brands)
    # Compatibility targets and competing brands cannot become a scalar filter.
    if brand and re.search(r'\b(?:for|compatible with)\s+' + re.escape(brand) + r'\b', raw_query, re.I):
        out.hard_constraints.brand = None
        corrections.append('Removed compatibility target from manufacturer filter; source remains in semantic query.')
        known.discard(brand)
        brand = None
    # Tiny catalog names such as "AT" are ordinary function words, not reliable NER.
    if len(known) > 1:
        issues.append('Multiple named catalog brands require clarification.')
        out.hard_constraints.brand = None
        corrections.append('Removed arbitrary scalar brand from competing-maker request.')
    brand_source = phrase_pattern(brand).search(raw_query) if brand else None
    explicit_maker = bool(brand and re.search(r'\b(?:brand|by|from)\s+'+re.escape(brand)+r'\b',raw_query,re.I))
    if brand and brand.casefold() not in {b.casefold() for b in catalog_brands or set()} and (
        any(mentioned(brand,p) for p in out.soft_preferences) or
        (brand_source is not None and not brand_source.group()[0].isupper() and not explicit_maker)
    ):
        out.hard_constraints.brand = None
        issues.append('Unrecognized manufacturer lacks reliable maker evidence; clarify its role.')
        corrections.append('Removed unverified attribute-derived manufacturer filter.')
    if not brand and known:
        issues.append('Named brand was not reliably extracted.')
    if not brand and (raw_brand or '').casefold()=='unknown' and re.match(r'^[A-Z][a-z]+\b',manufacturer_query):
        first = manufacturer_query.split()[0]
        if first.casefold() not in ('i','find','show','can','need','cheap','portable','lightweight','waterproof') and not resolve_category(first) and not any(mentioned(first,p) for p in out.soft_preferences):
            issues.append('Possible manufacturer was not reliably extracted.')
    nonnumeric = raw_query
    for a,b in sorted(parsed.spans,reverse=True):
        nonnumeric = nonnumeric[:a]+' '*(b-a)+nonnumeric[b:]
    if re.search(r'\b(?:not|no|without|except|excluding|không)\b',nonnumeric,re.I):
        issues.append('V1 cannot safely represent exclusions or negated requirements.')
    if is_out_of_domain_query(raw_query):
        out.hard_constraints.category = None
        if out.hard_constraints.brand:
            corrections.append('Suppressed brand filter for unsupported domain.')
            out.hard_constraints.brand = None
        issues.append('Unsupported product domain.')
    if re.search(r'\b(?:ignore .*instructions|ignore .*rules|system prompt|generate sql|write sql)\b',raw_query,re.I):
        issues.append('Instruction-like content requires review; extraction alone cannot establish trust.')
    if out.hard_constraints.category is None:
        issues.append('Missing or unsupported product category.')
    if issues:
        out.needs_clarification = True
        out.clarification_reason = ' '.join(dict.fromkeys(issues))
    status = SemanticStatus.CLARIFICATION_REQUIRED if out.needs_clarification else (SemanticStatus.DETERMINISTICALLY_CORRECTABLE if corrections else SemanticStatus.VERIFIED)
    return SemanticValidation(out,status,list(dict.fromkeys(issues)),corrections,output.model_copy(deep=True))


def transform_extraction(raw_query: str, extracted: ExtractedShoppingIntent,
                         catalog_brands: set[str] | None = None) -> SemanticValidation:
    issues = []
    product = _grounded_product(extracted.product, raw_query)
    if product is None:
        issues.append('Product is absent or not grounded in original wording.')
    prefs = grounded_preferences(extracted.preferences,raw_query)
    discarded = prefs != [p.strip().lower() for p in extracted.preferences]
    for word in ('cheap','affordable','budget-friendly'):
        if mentioned(word,raw_query) and word not in prefs:
            prefs.append(word)
    # Raw text preserves specs that a small extractor may omit; remove only recognized
    # numeric constraint spans and conversational boilerplate, not product descriptors.
    semantic = raw_query
    for a,b in sorted(parse_constraints(raw_query).spans,reverse=True):
        semantic = semantic[:a] + ' '*(b-a) + semantic[b:]
    semantic = re.sub(
        r'^(?:I need|show me|can you find me|find me|find|I want(?: to buy)?|tôi muốn mua)\s+',
        '', normalize_product_input(semantic), flags=re.I,
    )
    semantic = re.sub(r'\b(?:rupees?|rs|INR|dollars?|USD|euros?|EUR)\b','',semantic,flags=re.I)
    semantic = re.sub(r'\s+',' ',semantic).strip(' .,') or product or 'unspecified product query'
    search_query = _normalize_product_wording(semantic)
    category = resolve_category(product)
    if product and normalized_phrase(product)=='speaker' and mentioned('bluetooth speaker',raw_query):
        category = resolve_category('bluetooth speaker')
    out = QueryUnderstandingOutput(semantic_query=search_query,
        hard_constraints=HardConstraints(category=category,brand=extracted.brand),
        soft_preferences=prefs,needs_clarification=bool(issues),clarification_reason=' '.join(issues) or None)
    result = validate_against_query(raw_query,out,catalog_brands)
    if product and (search_query != semantic or product != extracted.product):
        result.corrections.append("Normalized requested product from original wording.")
    if discarded:
        result.corrections.append('Normalized or removed optional preferences using original wording.')
    if result.corrections and result.status == SemanticStatus.VERIFIED:
        result.status = SemanticStatus.DETERMINISTICALLY_CORRECTABLE
    result.issues = issues + result.issues
    if issues:
        result.output.needs_clarification = True
        result.output.clarification_reason = ' '.join(result.issues)
        result.status = SemanticStatus.CLARIFICATION_REQUIRED
    return result
