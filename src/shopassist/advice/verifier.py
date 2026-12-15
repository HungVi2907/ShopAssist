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
