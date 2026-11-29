"""Replay stored extraction to isolate quality issues; zero new inference."""
import json
from pathlib import Path
from shopassist.llm.query_understanding import load_catalog_brands_set
from shopassist.llm.transformation import ExtractedShoppingIntent,transform_extraction


def main():
    root=Path('data/interim/phase18_7')
    events=[json.loads(s) for s in (root/'integration_results/telegram_03/events.jsonl').read_text(encoding='utf8').splitlines()]
    cases={r['operation']:r.get('case') for r in events if r['kind']=='received'}
    ids={r['response']['request_id']:cases.get(r['operation']) for r in events if r['kind']=='backend_result' and cases.get(r['operation']) in ('TG11','TG12')}
    observations=[json.loads(s) for s in (root/'integration_results/backend_01/observations.jsonl').read_text(encoding='utf8').splitlines()]
    brands=load_catalog_brands_set();results=[]
    for row in observations:
        if row['stage']!='query_understanding' or row.get('request_id') not in ids:continue
        query=row['result']['query'];extracted=ExtractedShoppingIntent.model_validate(json.loads(row['result']['raw_response_text']))
        original=transform_extraction(query,extracted,brands)
        lower=transform_extraction(query.lower(),extracted,brands)
        results.append({'case':ids[row['request_id']],'original_query':query,'stored_extraction':extracted.model_dump(),
            'original':{'status':original.status.value,'issues':original.issues,'output':original.output.model_dump(mode='json')},
            'lowercase_replay':{'status':lower.status.value,'issues':lower.issues,'output':lower.output.model_dump(mode='json')}})
    out=root/'integration_results/query_quality_diagnostics.json'
    with out.open('x',encoding='utf8') as f:json.dump({'scope':'Stored-output deterministic replay only; lowercase variant is diagnostic, not a live success or a model/prompt change.','results':results},f,ensure_ascii=False,indent=2)
    print(json.dumps([{'case':r['case'],'original':r['original']['status'],'lowercase_replay':r['lowercase_replay']['status'],'original_issues':r['original']['issues']} for r in results]))


if __name__=='__main__':main()
