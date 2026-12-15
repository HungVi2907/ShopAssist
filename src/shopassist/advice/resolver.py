"""Resolve exact catalog product references and enforce the V3 category scope."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


SUPPORTED_CATEGORIES = ("Computers", "Mobiles & Accessories", "Watches")
TRACKING_PREFIXES = ("utm_", "fbclid", "gclid", "mc_")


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
            text("SELECT product_id, pid, product_name, category, product_url FROM products WHERE product_id = :value OR pid = :value LIMIT 2"),
            {"value": clean},
        )
    elif not re.search(r"[./:]", clean) and " " not in clean:
        result = await connection.execute(
            text("SELECT product_id, pid, product_name, category, product_url FROM products WHERE pid = :value LIMIT 2"),
            {"value": clean},
        )
    else:
        normalized = normalize_product_url(clean)
        result = await connection.execute(
            text("""SELECT product_id, pid, product_name, category, product_url FROM products
                   WHERE lower(rtrim(split_part(regexp_replace(product_url, '^https?://', '', 'i'), '?', 1), '/'))
                     = lower(rtrim(split_part(regexp_replace(:url, '^https?://', '', 'i'), '?', 1), '/'))
                   LIMIT 2"""),
            {"url": normalized},
        )
    rows = result.mappings().all()
    if len(rows) != 1:
        raise LookupError("Product reference was not found or is ambiguous")
    product = dict(rows[0])
    if product["category"] not in SUPPORTED_CATEGORIES:
        raise PermissionError(f"Product category is outside V3 scope: {product['category']}")
    return product
