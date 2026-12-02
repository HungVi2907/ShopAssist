"""Check recommendation report products against the authoritative catalog."""

from collections.abc import Iterable, Mapping
from typing import Any, TypedDict

from sqlalchemy import text

from shopassist.api.price_adapter import PriceBoundaryAdapter
from shopassist.core.urls import http_url, primary_image_url
from shopassist.db.connection import read_only_connection
from shopassist.retrieval.hybrid import HardConstraintFilters, product_matches_filters


class CatalogChecks(TypedDict):
    metadata: bool
    constraints: bool
    presentation_urls: bool


async def read_audit_catalog(product_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    ids = sorted(set(product_ids))
    if not ids:
        return {}

    async with read_only_connection() as connection:
        result = await connection.execute(text(
            "SELECT product_id, product_name, category, brand, discounted_price, rating, product_url, image "
            "FROM public.products WHERE product_id = ANY(:ids)"
        ), {"ids": ids})
        return {row["product_id"]: dict(row) for row in result.mappings()}


def check_catalog_products(
    products: Iterable[Mapping[str, Any]],
    catalog: Mapping[str, Mapping[str, Any]],
    query_result: Mapping[str, Any],
) -> CatalogChecks:
    constraints = query_result["output"]["hard_constraints"]
    prices = PriceBoundaryAdapter.resolve(query_result["query"], constraints["min_price"], constraints["max_price"])
    filters = HardConstraintFilters(
        category=constraints["category"],
        brand=constraints["brand"],
        min_price=constraints["min_price"],
        max_price=constraints["max_price"],
        min_rating=constraints["min_rating"],
        min_price_inclusive=prices.semantics.get("min_inclusive"),
        max_price_inclusive=prices.semantics.get("max_inclusive"),
    )
    checks: CatalogChecks = {"metadata": True, "constraints": True, "presentation_urls": True}
    for product in products:
        source = catalog[product["product_id"]]
        for name in ("product_name", "category", "brand"):
            checks["metadata"] &= product[name] == source[name]
        for name in ("discounted_price", "rating"):
            expected = source[name]
            checks["metadata"] &= product[name] == (None if expected is None else float(expected))
        checks["constraints"] &= product_matches_filters(product, filters)
        checks["presentation_urls"] &= (
            product["product_url"] == http_url(source["product_url"])
            and product["image"] == primary_image_url(source["image"])
        )
    return checks
