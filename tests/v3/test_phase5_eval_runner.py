from __future__ import annotations

import asyncio

from scripts.v3_run_eval import _get_session_products, _missing_required_fact_keys


class SessionStoreStub:
    async def get_products(self, session_id, shopper_ref):
        assert session_id == 'session-id'
        assert shopper_ref == 'shopper-ref'
        return [{'product_id': 'product-id', 'sub_domain': 'router'}]


def test_eval_reloads_session_products_with_subdomain_for_knowledge_retrieval():
    products = asyncio.run(_get_session_products(SessionStoreStub(), 'session-id', 'shopper-ref'))

    assert products[0]['sub_domain'] == 'router'


def test_required_2_4ghz_fact_accepts_verified_turboqam_specific_key():
    assert _missing_required_fact_keys(
        ['wireless_speed_2_4ghz'], {'wireless_speed_2_4ghz_turboqam'}
    ) == []
