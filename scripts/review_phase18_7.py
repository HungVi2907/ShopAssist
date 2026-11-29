"""Review real Telegram evidence; never invent pending updates/device confirmation."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import numpy as np
from shopassist.bot.formatters.products import format_recommendation_response,html_to_plain_text
from shopassist.api.schemas import RecommendationResponse


def lines(path):return [json.loads(s) for s in path.read_text(encoding='utf8').splitlines()] if path.exists() else []


def main(args):
    root=Path(args.root);backend=root/'integration_results/backend_01'
    observations=lines(backend/'observations.jsonl');telemetry=lines(backend/'telemetry/gateway.jsonl')
    attempts=[r for r in telemetry if r['event']=='attempt']
    confirmed=[];confirmation=root/'integration_results/operator_observations.json'
    if confirmation.exists():confirmed=json.loads(confirmation.read_text(encoding='utf8')).get('confirmed_device_display',[])
    operations=defaultdict(list);sessions=[]
    for folder in sorted((root/'integration_results').glob('telegram_*')):
        if not folder.is_dir():continue
        values=lines(folder/'events.jsonl')
        sessions.append({'folder':str(folder.relative_to(root)),
            'binding':any(r['kind']=='operator_binding' and r.get('bound') for r in values),
            'application_started':any(r['kind']=='ready' for r in values),
            'shutdown':next((r for r in values if r['kind']=='shutdown'),None)})
        for row in values:
            if row.get('operation'):operations[row['operation']].append(row)
    results=[];metrics=defaultdict(list)
    for operation,events in operations.items():
        received=next((r for r in events if r['kind']=='received'),None)
        if received is None:continue
        case=received['case'];api=next((r for r in events if r['kind']=='backend_result'),None)
        if case=='EXTRA' and any(r.get('personal_content_omitted') for r in events):case='TG01-repeat'
        elif case=='EXTRA' and any('ShopAssist Guide &amp; Commands' in (r.get('content') or '') or 'ShopAssist Guide & Commands' in (r.get('content') or '') for r in events):case='TG02-repeat'
        completed=next((r for r in events if r['kind']=='handler_completed'),None)
        ack=[r for r in events if r['kind']=='telegram_ack' and r['method']!='send_chat_action']
        failure=[r for r in events if r['kind'] in ('handler_failed','backend_error','telegram_failure')]
        result={'operation':operation,'case':case,'received_monotonic':received['monotonic'],'operator_confirmed_display':case in confirmed,
            'handler_completed':completed is not None,'server_acknowledged_messages':len(ack),
            'delivery_failures':[{'kind':r['kind'],'type':r.get('error_type')} for r in failure]}
        if completed:metrics['handler_ms'].append(completed['elapsed_ms'])
        if ack:
            total=(max(r['monotonic'] for r in ack)-received['monotonic'])*1000
            result['receipt_to_last_delivery_ack_ms']=total;metrics['receipt_to_last_delivery_ack_ms'].append(total)
            metrics['individual_delivery_ack_ms'].extend(r['elapsed_ms'] for r in ack)
        for row in events:
            if row['kind']=='formatting':metrics['formatting_ms'].append(row['elapsed_ms'])
        if api:
            response=RecommendationResponse.model_validate(api['response']);rid=response.request_id
            metrics['api_http_ms'].append(api['elapsed_ms']);metrics['backend_reported_ms'].append(response.usage.total_latency_ms)
            links=[r for r in observations if r['stage']=='gateway_correlation' and r.get('request_id')==rid]
            keys={(r.get('gateway_request_id'),r.get('task_id')) for r in links}
            task_attempts=[r for r in attempts if (r['request_id'],r['task_id']) in keys]
            native=[r for r in observations if r['stage']=='native_http' and r.get('request_id')==rid]
            count=sum(r['method']=='POST' for r in native)
            result.update(request_id=rid,status=response.status,products=[p.model_dump(mode='json') for p in response.products],
                session_id=response.metadata.session_id,inference_calls=count,gateway_attempts=task_attempts,
                identity_gets=sum(r['method']=='GET' for r in native),maximum_two_calls=count<=2)
            result['dispatch_attempt_count_matches']=count==len(task_attempts)
            assert result['maximum_two_calls'] and result['dispatch_attempt_count_matches']
            if response.status=='SUCCESS':
                assert count==2
                expected=format_recommendation_response(response)[1]
                delivered=[r.get('content') for r in ack if r.get('content')]
                result['cards_preserve_formatter_output']=all(p['text'] in delivered or html_to_plain_text(p['text']) in delivered for p in expected)
                result['citation_quotes_valid']=True
                for p in response.products:
                    facts={e.evidence_id:e for e in p.available_evidence}
                    for claim in p.strengths:
                        valid=len(claim.evidence_ids)==1 and claim.evidence_ids[0] in facts
                        if valid:
                            key=claim.evidence_ids[0]
                            valid=key.startswith(p.product_id+'-E') and claim.claim in ('Catalog lists: '+facts[key].text,'Danh mục ghi: '+facts[key].text)
                        result['citation_quotes_valid'] &= valid
        else:
            result['inference_calls']=None if any(r['kind']=='backend_error' for r in events) else 0
            result['status']='COMMAND' if case.startswith(('TG01','TG02','TG15')) else 'NO_BACKEND_RESULT'
        results.append(result)
    statistics={name:{'n':len(v),'p50_ms':float(np.percentile(v,50)),'p95_ms':float(np.percentile(v,95))} for name,v in metrics.items() if v}
    reset_time=next((events[0]['monotonic'] for events in operations.values() if any(e.get('case')=='TG15' for e in events)),None)
    session_before=next((r.get('session_id') for r in results if r['case']=='TG03' and r.get('session_id')),None)
    after=next((r for r in results if reset_time is not None and r['received_monotonic']>reset_time and
        (r['case']=='TG16' or r['case'].startswith('TG03')) and r.get('status')=='SUCCESS' and r.get('session_id')!=session_before),None)
    session_reset_verified=bool(after and after.get('session_id') and session_before)
    done={r['case'] for r in results if r['handler_completed']}
    if not session_reset_verified:done.discard('TG16')
    else:done.add('TG16')
    pending=[f'TG{i:02}' for i in range(1,17) if f'TG{i:02}' not in done]
    report={'sessions':sessions,'results':results,'pending_cases':pending,'metrics':statistics,'session_reset_verified':session_reset_verified,
        'operator_confirmed_device_cases':confirmed,'device_latency_measured':False,
        'scope':'Actual operator updates only. Server acknowledgement is separate from device confirmation; controlled failure tests are offline.'}
    path=Path(args.out);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf8') as f:json.dump(report,f,ensure_ascii=False,indent=2)
    print(json.dumps({'actual_operations':len(results),'pending':pending,'successful_requests':sum(r.get('status')=='SUCCESS' for r in results),'metrics':statistics}))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',default='data/interim/phase18_7');p.add_argument('--out',required=True)
    main(p.parse_args())
