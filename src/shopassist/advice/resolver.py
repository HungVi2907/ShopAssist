"""Resolve exact catalog product references and enforce the supported category scope."""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from shopassist.core.urls import primary_image_url


SUPPORTED_CATEGORIES = ("Computers", "Mobiles & Accessories", "Watches")
TRACKING_PREFIXES = ("utm_", "fbclid", "gclid", "mc_")
PRODUCT_SELECT_COLUMNS = (
    "product_id, pid, product_name, category, brand, "
    "retail_price, discounted_price, rating, product_url, image"
)


def enrich_product_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize numeric fields and extract primary image_url for presentation."""
    product = dict(row)
    for field in ("retail_price", "discounted_price", "rating"):
        val = product.get(field)
        if val is not None:
            product[field] = float(val)
    if "image_url" not in product:
        product["image_url"] = primary_image_url(product.get("image"))
    return product


def normalize_product_url(value: str) -> str:
    raw = value.strip()
    if not raw:
        raise ValueError("Product reference is empty")
    candidate = raw if "://" in raw else f"https://{raw}"
    parsed = urlsplit(candidate)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Product URL is invalid")
    host = parsed.hostname.lower()
    port = parsed.port
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    path = re.sub(r"/{2,}", "/", parsed.path).rstrip("/")
    query = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
             if not any(k.casefold().startswith(prefix) for prefix in TRACKING_PREFIXES)]
    return urlunsplit(("https", netloc, path, urlencode(sorted(query)), "")).rstrip("/")


async def resolve_product(connection: AsyncConnection, reference: str) -> dict:
    clean = reference.strip()
    if not clean:
        raise ValueError("Product reference is empty")
    if re.fullmatch(r"[A-Fa-f0-9]{16,64}", clean):
        result = await connection.execute(
            text(f"SELECT {PRODUCT_SELECT_COLUMNS} FROM products WHERE product_id = :value OR pid = :value LIMIT 2"),
            {"value": clean},
        )
    elif not re.search(r"[./:]", clean) and " " not in clean:
        result = await connection.execute(
            text(f"SELECT {PRODUCT_SELECT_COLUMNS} FROM products WHERE pid = :value LIMIT 2"),
            {"value": clean},
        )
    else:
        normalized = normalize_product_url(clean)
        result = await connection.execute(
            text(f"""SELECT {PRODUCT_SELECT_COLUMNS} FROM products
                   WHERE lower(rtrim(split_part(regexp_replace(product_url, '^https?://', '', 'i'), '?', 1), '/'))
                     = lower(rtrim(split_part(regexp_replace(:url, '^https?://', '', 'i'), '?', 1), '/'))
                   LIMIT 2"""),
            {"url": normalized},
        )
    rows = result.mappings().all()
    if len(rows) != 1:
        raise LookupError("Product reference was not found or is ambiguous")
    product = enrich_product_row(rows[0])
    if product["category"] not in SUPPORTED_CATEGORIES:
        raise PermissionError(f"Product category is outside supported scope: {product['category']}")
    return product


async def resolve_products(connection: AsyncConnection, references: list[str]) -> list[dict]:
    """Resolve a comparison selection and enforce cardinality, uniqueness, and category scope."""
    if not 2 <= len(references) <= 5:
        raise ValueError("A comparison requires between 2 and 5 products")
    resolved = [await resolve_product(connection, reference) for reference in references]
    product_ids = [product["product_id"] for product in resolved]
    if len(product_ids) != len(set(product_ids)):
        raise ValueError("A comparison cannot contain the same product more than once")
    categories = {product["category"] for product in resolved}
    if len(categories) != 1:
        raise ValueError("All products in a comparison must belong to the same category")
    return resolved
