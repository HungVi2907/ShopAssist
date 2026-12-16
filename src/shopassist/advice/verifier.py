"""Runtime scope and citation verifier for structured model output."""

from __future__ import annotations


class InvalidGrounding(ValueError):
    pass


def verify_grounded_output(output, product: dict, facts: list[dict], rubrics: list[dict], conflicts: list[dict]):
    fact_map = {str(f["fact_id"]): f for f in facts if f["product_id"] == product["product_id"]}
    rubric_map = {str(r["rubric_id"]): r for r in rubrics}
    citations = []
    if output.outcome == "answered" and not output.claims:
        raise InvalidGrounding("Answered response has no cited claims")
    for claim in output.claims:
        has_fact = claim.fact_id is not None
        has_rubric = claim.rubric_id is not None
        if has_fact == has_rubric:
            raise InvalidGrounding("Every claim must cite exactly one fact or rubric")
        if has_fact:
            fact = fact_map.get(claim.fact_id)
            if fact is None:
                raise InvalidGrounding("Claim cites a fact outside the selected product")
            citations.append({"claim":claim.claim_ref,"fact":claim.fact_id,"rubric":None})
        else:
            rubric = rubric_map.get(claim.rubric_id)
            if rubric is None or rubric["category"] != product["category"] or rubric["sub_domain"] not in {product["sub_domain"],"general"}:
                raise InvalidGrounding("Claim cites an inactive or out-of-scope rubric")
            citations.append({"claim":claim.claim_ref,"fact":None,"rubric":claim.rubric_id})
    for conflict in conflicts:
        if conflict["product_id"] == product["product_id"] and not output.conflict_notes:
            raise InvalidGrounding("Response omits active source conflict")
    return citations


def verify_comparison_output(output, products: list[dict], facts: list[dict], rubrics: list[dict], conflicts: list[dict]):
    """Verify every comparison claim is scoped and cites evidence for the products it compares."""
    selected = {product["product_id"]: product for product in products}
    fact_map = {str(fact["fact_id"]): fact for fact in facts if fact["product_id"] in selected}
    rubric_map = {str(rubric["rubric_id"]): rubric for rubric in rubrics}
    citations = []
    if output.outcome == "answered" and not output.claims:
        raise InvalidGrounding("Answered comparison has no cited claims")
    for claim in output.claims:
        claim_products = set(claim.product_ids)
        if not claim_products or not claim_products.issubset(selected):
            raise InvalidGrounding("Comparison claim references an unselected product")
        cited_fact_products = set()
        for fact_id in claim.fact_ids:
            fact = fact_map.get(fact_id)
            if fact is None:
                raise InvalidGrounding("Comparison claim cites a fact outside the selected products")
            if fact["product_id"] not in claim_products:
                raise InvalidGrounding("Comparison claim cites a fact outside its product scope")
            cited_fact_products.add(fact["product_id"])
            citations.append({"claim": claim.claim_ref, "fact": fact_id, "rubric": None})
        if len(claim_products) > 1 and not claim_products.issubset(cited_fact_products):
            raise InvalidGrounding("Comparison fact citations must cover each compared product")
        for rubric_id in claim.rubric_ids:
            rubric = rubric_map.get(rubric_id)
            if rubric is None:
                raise InvalidGrounding("Comparison claim cites an inactive or unavailable rubric")
            for product_id in claim_products:
                product = selected[product_id]
                if rubric["category"] != product["category"] or rubric["sub_domain"] not in {
                    product.get("sub_domain") or "general", "general"
                }:
                    raise InvalidGrounding("Comparison claim cites a rubric outside a selected product's scope")
                applies_to = rubric.get("applies_to_product_ids")
                if applies_to is not None and product_id not in applies_to:
                    raise InvalidGrounding("Comparison rubric is not applicable to every product in the claim")
            citations.append({"claim": claim.claim_ref, "fact": None, "rubric": rubric_id})
    for conflict in conflicts:
        if conflict["product_id"] in selected and not output.conflict_notes:
            raise InvalidGrounding("Comparison response omits an active source conflict")
    return citations


def effective_comparison_outcome(output, products: list[dict], conflicts: list[dict]) -> str:
    """Correct an unsupported abstention label only when a cited cross-product claim answers fully."""
    if output.outcome != "insufficient_evidence" or output.missing_evidence_notes or output.conflict_notes:
        return output.outcome
    selected_ids = {product["product_id"] for product in products}
    has_complete_comparison_claim = any(
        set(claim.product_ids) == selected_ids and claim.fact_ids
        for claim in output.claims
    )
    has_active_conflict = any(conflict["product_id"] in selected_ids for conflict in conflicts)
    return "answered" if has_complete_comparison_claim and not has_active_conflict else output.outcome
