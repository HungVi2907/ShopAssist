"""Freeze actual supervised-session evidence; no inference or database writes."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import socket
import subprocess

import numpy as np
from dotenv import dotenv_values

ROOT = Path('data/interim/phase18_7')
REVIEW = ROOT / 'performance_results/review_final_02.json'


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def lines(path):
    return [json.loads(s) for s in path.read_text(encoding='utf8').splitlines()]


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        assert read(path) == value, f'Existing evidence differs: {path}'
        return
    with path.open('x', encoding='utf8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def listening(port):
    with socket.socket() as connection:
        connection.settimeout(2)
        return connection.connect_ex(('127.0.0.1', port)) == 0


def main():
    review = read(REVIEW)
    audit = read(ROOT / 'integration_results/catalog_audit_final.json')
    assert not review['pending_cases'] and review['session_reset_verified']
    assert audit['all_checks_pass']
    results = review['results']
    assert all(r['handler_completed'] and not r['delivery_failures'] for r in results)
    assert all(r['server_acknowledged_messages'] for r in results)
    shopping = [r for r in results if r.get('request_id')]
    assert all(r['inference_calls'] <= 2 for r in shopping)
    assert all(r['inference_calls'] == 2 for r in shopping if r['status'] == 'SUCCESS')
    matrix = []
    for number in range(1, 17):
        label = f'TG{number:02}'
        actual = next(r for r in results if r['case'] == label)
        matrix.append(actual)
    write(ROOT / 'integration_results/case_matrix_final.json', {
        'planned_cases_executed': len(matrix), 'cases': matrix,
        'scope': 'First actual execution of each planned case. Repeats/extras remain in the complete review.',
    })
    observations = lines(ROOT / 'integration_results/backend_01/observations.jsonl')
    telemetry = lines(ROOT / 'integration_results/backend_01/telemetry/gateway.jsonl')
    native = [r for r in observations if r['stage'] == 'native_http']
    attempts = [r for r in telemetry if r.get('event') == 'attempt']
    assert all(r['provider'] == 'ollama' and r['model'] == 'qwen2.5:1.5b-instruct-local' and
               r['task'] in ('query_understanding', 'recommendation_generation') and
               r['attempt_number'] == 1 for r in attempts)
    assert len(attempts) == sum(r['method'] == 'POST' for r in native)
    assert all(r['path'] in ('/api/chat', '/api/tags') for r in native)
    success_times = [r['receipt_to_last_delivery_ack_ms'] for r in results if r['status'] == 'SUCCESS']
    performance = {
        'all_operations': review['metrics'],
        'successful_receipt_to_ack_ms': {
            'n': len(success_times), 'p50_ms': float(np.percentile(success_times, 50)),
            'p95_ms': float(np.percentile(success_times, 95)),
        },
        'device_latency_measured': False,
        'scope': 'Small supervised sample; commands, repeats and terminal states included in all_operations. No throughput claim.',
    }
    write(ROOT / 'performance_results/performance_summary.json', performance)
    shutdown = [r for r in observations if r['stage'] == 'shutdown']
    active_sessions = [r for r in review['sessions'] if r['application_started']]
    backend_listening = listening(8000)
    ollama_listening = listening(11434)
    assert shutdown and not backend_listening
    assert all(r['shutdown'] and r['shutdown']['api_client_closed'] for r in active_sessions)
    summary = {
        'decision': 'SUPERVISED_PROTOTYPE_EXPERIMENTALLY_ACCEPTED_WITH_KNOWN_QUALITY_LIMITATIONS',
        'overall_phase18': 'IMPLEMENTED_PENDING_BACKUP_VALIDATION',
        'planned_cases_executed': 16, 'actual_operations_including_repeats_and_extras': len(results),
        'actual_shopping_requests': len(shopping), 'status_counts_including_repeats': dict(Counter(r['status'] for r in results)),
        'successful_requests': sum(r['status'] == 'SUCCESS' for r in results),
        'accepted_product_occurrences': audit['accepted_product_occurrences'],
        'selected_claims_checked': audit['selected_claims'],
        'operator_device_confirmation_cases': review['operator_confirmed_device_cases'],
        'telegram_request_inference_posts': sum(r['inference_calls'] for r in shopping),
        'entire_backend_session_native_inference_posts': sum(r['method'] == 'POST' for r in native),
        'entire_backend_session_identity_gets': sum(r['method'] == 'GET' for r in native),
        'telegram_request_identity_gets': sum(r.get('identity_gets', 0) for r in shopping),
        'external_llm_inference_calls': 0, 'repair_inference_calls': 0, 'semantic_judge_inference_calls': 0,
        'preflight_note': 'Six extra POSTs belong to three real API smoke/preflight requests; binding smoke request label was reused across two separate bootstraps.',
        'session_reset_verified': True,
        'quality_failures': ['TG11 false manufacturer clarification', 'TG12 false manufacturer clarification'],
        'known_safe_coverage_stops': ['TG13 body-cover category', 'TG14 Vietnamese query'],
        'guarded_product_type_stop': 'TG04 AMCO top-three set includes walking shoes; not a successful recommendation.',
        'shutdown': {'bot_api_clients_closed': True, 'backend_shutdown_observed': True,
                     'backend_port_8000_listening': backend_listening, 'operator_ollama_11434_listening': ollama_listening,
                     'termination': 'Ctrl+C; Windows PTY wrappers returned exit code 1 after observed graceful application cleanup.'},
        'offline_regression': {'passed': 791, 'failed': 0, 'warnings': 1,
                               'report': 'offline_regression_03.txt', 'existing_warning': 'unawaited AsyncMock in test_deterministic_fallback_flow'},
    }
    write(ROOT / 'integration_results/session_summary.json', summary)
    protected = ['src/shopassist/api', 'src/shopassist/llm_gateway', 'src/shopassist/llm', 'src/shopassist/preferences',
                 'src/shopassist/recommendation', 'src/shopassist/retrieval', 'src/shopassist/reranking',
                 'config', 'data/interim/phase18_t17', 'data/interim/phase18_6', 'docs/phase18_6']
    subprocess.run(['git', 'diff', '--exit-code', '--', *protected], check=True, capture_output=True)
    subprocess.run(['git', 'diff', '--check'], check=True, capture_output=True)
    # Compare secret values entirely in memory; report only pass/fail, never their values.
    secrets = [str(v).encode() for k, v in dotenv_values('.env').items() if v and
               any(part in k.upper() for part in ('TOKEN', 'API_KEY', 'PASSWORD', 'DSN', 'DATABASE_URL')) and len(str(v)) > 12]
    scanned = list(ROOT.rglob('*')) + list(Path('docs/phase18_7').rglob('*'))
    for path in scanned:
        if path.is_file():
            content = path.read_bytes()
            if any(secret in content for secret in secrets):
                raise RuntimeError('Secret-value scan failed; inspect locally without printing secret values')
    modified = subprocess.check_output(['git', 'diff', '--name-only'], text=True).splitlines()
    extra = subprocess.check_output(['git', 'ls-files', '--others', '--exclude-standard'], text=True).splitlines()
    files = sorted({Path(s) for s in modified + extra if not s.startswith('data/interim/phase18_7/experiment_manifests/')})
    inventory = {p.as_posix(): {'bytes': p.stat().st_size, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
                 for p in files if p.is_file()}
    manifest = ROOT / 'experiment_manifests/final_snapshot.json'
    version = 2
    while manifest.exists():
        manifest = ROOT / f'experiment_manifests/final_snapshot_{version:02}.json'
        version += 1
    write(manifest, {
        'utc': datetime.now(timezone.utc).isoformat(),
        'base_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
        'committed_or_pushed': False, 'production_activation': False,
        'protected_paths_unchanged': protected, 'secret_value_scan_passed': True,
        'private_chat_identifiers': 'Held in process memory only; no raw operator ID required for replay.',
        'summary': summary, 'files': inventory,
    })
    print(json.dumps({'summary': summary, 'indexed_files': len(inventory)}))


if __name__ == '__main__':
    main()
