"""Read-only authoritative catalog and hard-filter check of actual bot results."""
import os
os.environ.update(PGCONNECT_TIMEOUT='5',PGOPTIONS='-c default_transaction_read_only=on')
import argparse
import asyncio
import json
from pathlib import Path
from sqlalchemy import text
from shopassist.db.connection import get_async_engine
from shopassist.api.price_adapter import PriceBoundaryAdapter
from shopassist.api.services.orchestrator import _sanitize_url,_extract_primary_image_url
from shopassist.retrieval.hybrid import HardConstraintFilters,product_matches_filters


async def main(args):
    root=Path('data/interim/phase18_7')
    report=json.loads(Path(args.review).read_text(encoding='utf8'))
    observations=[json.loads(s) for s in (root/'integration_results/backend_01/observations.jsonl').read_text(encoding='utf8').splitlines()]
    successful=[r for r in report['results'] if r.get('status')=='SUCCESS']
    ids=sorted({p['product_id'] for r in successful for p in r['products']})
    engine=get_async_engine(pool_size=1,max_overflow=0)
    try:
        async with engine.connect() as conn:
            await conn.execute(text('SET TRANSACTION READ ONLY'))
            rows=(await conn.execute(text('SELECT product_id,product_name,category,brand,discounted_price,rating,product_url,image FROM public.products WHERE product_id=ANY(:ids)'),{'ids':ids})).mappings()
            catalog={r['product_id']:dict(r) for r in rows}
    finally:await engine.dispose()
    results=[];product_count=0;claim_count=0
    for result in successful:
        rid=result['request_id'];qu=next(r['result'] for r in observations if r['stage']=='query_understanding' and r.get('request_id')==rid)
        ranked=next(r['result'] for r in observations if r['stage']=='reranking' and r.get('request_id')==rid)
        hc=qu['output']['hard_constraints'];semantics=PriceBoundaryAdapter.resolve(qu['query'],hc['min_price'],hc['max_price']).semantics
        filters=HardConstraintFilters(category=hc['category'],brand=hc['brand'],min_price=hc['min_price'],max_price=hc['max_price'],
            min_rating=hc['min_rating'],min_price_inclusive=semantics.get('min_inclusive'),max_price_inclusive=semantics.get('max_inclusive'))
        checks={'metadata':True,'constraints':True,'presentation_urls':True,
            'order':[p['product_id'] for p in result['products']]==[p['product_id'] for p in ranked['products']],
            'formatter_fidelity':result.get('cards_preserve_formatter_output',False),'citations':result.get('citation_quotes_valid',False),
            'two_inference_calls':result['inference_calls']==2}
        for product in result['products']:
            product_count+=1;source=catalog[product['product_id']]
            for field in ('product_name','category','brand','discounted_price','rating'):
                expected=source[field]
                if field in ('discounted_price','rating') and expected is not None:expected=float(expected)
                checks['metadata'] &= product[field]==expected
            checks['constraints'] &= product_matches_filters(product,filters)
            checks['presentation_urls'] &= product['product_url']==_sanitize_url(source['product_url']) and product['image']==_extract_primary_image_url(source['image'])
            claim_count+=len(product['strengths'])
        results.append({'case':result['case'],'request_id':rid,'checks':checks})
    output={'scope':'Actual Telegram-backed API results checked against current authoritative database; no write operations.',
        'accepted_product_occurrences':product_count,'selected_claims':claim_count,'results':results,
        'all_checks_pass':all(all(r['checks'].values()) for r in results),'semantic_usefulness':'provisional, not independently reviewed'}
    with Path(args.out).open('x',encoding='utf8') as f:json.dump(output,f,indent=2)
    print(json.dumps(output))
    if not output['all_checks_pass']:raise SystemExit(1)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--review',required=True);p.add_argument('--out',required=True)
    asyncio.run(main(p.parse_args()))
