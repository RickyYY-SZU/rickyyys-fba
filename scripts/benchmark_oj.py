"""Real HTTP benchmark. Every request, including failures, is retained."""
import argparse
import csv
import json
import math
import os
import platform
import statistics
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx


CACHE_HITS = {'hit', 'negative_hit', 'hit_wait', 'negative_hit_wait'}
CACHE_LOOKUPS = CACHE_HITS | {'miss', 'invalid'}


def percentile(values, p):
    return sorted(values)[max(0, math.ceil(len(values) * p) - 1)]


def redis_snapshot():
    """Raw Redis DB1 statistics; None means unavailable and is retained as null."""
    try:
        from app.core.config import settings
        from redis import Redis
        client = Redis.from_url(settings.redis_cache_url, decode_responses=True,
                                socket_connect_timeout=0.5, socket_timeout=0.5)
        memory = client.info('memory')
        stats = client.info('stats')
        snapshot = {
            'dbsize': client.dbsize(),
            'used_memory_bytes': memory.get('used_memory'),
            'used_memory_rss_bytes': memory.get('used_memory_rss'),
            'keyspace_hits': stats.get('keyspace_hits'),
            'keyspace_misses': stats.get('keyspace_misses'),
            'expired_keys': stats.get('expired_keys'),
            'evicted_keys': stats.get('evicted_keys'),
        }
        client.close()
        return snapshot
    except Exception:
        return None


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--base', default='http://127.0.0.1:8000')
    p.add_argument('--mode', choices=['hot', 'missing', 'mixed', 'submit'], required=True)
    p.add_argument('--ids', nargs='*', type=int, default=[])
    p.add_argument('--missing-id', type=int, default=2_000_000_000)
    p.add_argument('--concurrency', type=int, default=16)
    p.add_argument('--requests', type=int, default=500)
    p.add_argument('--rounds', type=int, default=3)
    p.add_argument('--warmup', type=int, default=0)
    p.add_argument('--label', required=True)
    p.add_argument('--out', type=Path, default=Path('results'))
    p.add_argument('--problem', default='sum-two')
    p.add_argument('--code', default='a,b=map(int,input().split());print(a+b)')
    p.add_argument('--poll-interval-ms', type=int, default=250)
    p.add_argument('--max-wait-seconds', type=int, default=600)
    a = p.parse_args()

    if urlparse(a.base).hostname not in ('127.0.0.1', 'localhost', '::1'):
        p.error('local benchmark only')
    if not 1 <= a.concurrency <= 64 or not 1 <= a.requests <= 100000:
        p.error('invalid concurrency or request count')
    if not 1 <= a.rounds <= 20 or not 0 <= a.warmup <= 10000:
        p.error('invalid rounds or warmup')
    if not 50 <= a.poll_interval_ms <= 5000:
        p.error('poll interval must be 50..5000 ms')
    if a.mode == 'submit' and (a.requests * a.rounds + a.warmup > 1000 or a.warmup):
        p.error('submit capped at 1000 total, no warmup')
    if a.mode in ('hot', 'mixed') and not a.ids:
        p.error('--ids requires completed submissions owned by benchmark account')
    if not a.label or not all(c.isalnum() or c in '-_' for c in a.label):
        p.error('label must be alphanumeric / - / _')

    token = os.environ.get('OJ_BENCH_TOKEN')
    with httpx.Client(
        base_url=a.base.rstrip('/') + '/api/v1', timeout=30,
        limits=httpx.Limits(max_connections=a.concurrency, max_keepalive_connections=a.concurrency),
        trust_env=False,
    ) as client:
        if not token:
            from getpass import getpass
            user = os.environ.get('OJ_BENCH_USER', 'admin')
            password = os.environ.get('OJ_BENCH_PASSWORD') or getpass('Benchmark password: ')
            r = client.post('auth/login', json={'username': user, 'password': password})
            r.raise_for_status()
            token = r.json()['access_token']
        client.headers['Authorization'] = 'Bearer ' + token

        for sid in a.ids:
            r = client.get(f'submissions/{sid}')
            r.raise_for_status()
            if r.json()['status'] != 'succeeded':
                p.error(f'{sid} is not a completed submission')
        if a.mode in ('missing', 'mixed') and client.get(
                f'submissions/{a.missing_id}').status_code != 404:
            p.error('missing ID must return 404')

        workload_started = time.perf_counter()

        def request(i):
            mode = a.mode if a.mode != 'mixed' else ('missing' if i % 5 == 0 else 'hot')
            expected = 202 if mode == 'submit' else 404 if mode == 'missing' else 200
            start = time.perf_counter()
            status = 0
            sql = None
            task_sql = None
            sid = None
            confirmed = None
            created_at = None
            cache_status = None
            error = None
            try:
                if mode == 'submit':
                    r = client.post('submissions', json={'problem_id': a.problem, 'code': a.code})
                else:
                    target = a.missing_id if mode == 'missing' else a.ids[i % len(a.ids)]
                    r = client.get(f'submissions/{target}')
                status = r.status_code
                sql = r.headers.get('X-SQL-Selects')
                task_sql = r.headers.get('X-Task-Selects')
                cache_status = r.headers.get('X-Cache-Status')
                if mode == 'submit' and status == 202:
                    body = r.json()
                    sid = body.get('id')
                    confirmed = body.get('dispatch_confirmed')
                    created_at = body.get('created_at')
                if status != expected:
                    error = 'unexpected_status'
                elif mode == 'submit' and not confirmed:
                    error = 'dispatch_unconfirmed'
            except Exception as exc:
                error = type(exc).__name__
            return {
                'index': i,
                'mode': mode,
                'status': status,
                'expected_status': expected,
                'latency_ms': (time.perf_counter() - start) * 1000,
                'sql_selects': sql,
                'task_selects': task_sql,
                'cache_status': cache_status,
                'submission_id': sid,
                'dispatch_confirmed': confirmed,
                'created_at': created_at,
                'error': error,
            }

        for i in range(a.warmup):
            request(i)

        a.out.mkdir(parents=True, exist_ok=True)
        summaries = []
        allrows = []
        for trial in range(1, a.rounds + 1):
            redis_before = redis_snapshot()
            started = time.perf_counter()
            with ThreadPoolExecutor(max_workers=a.concurrency) as pool:
                rows = list(pool.map(request, range(a.requests)))
            elapsed = time.perf_counter() - started
            redis_after = redis_snapshot()
            latencies = [r['latency_ms'] for r in rows]

            def sum_field(key):
                return sum(int(r[key]) for r in rows) if all(r[key] is not None for r in rows) else None

            successes = sum(r['error'] is None for r in rows)
            cache_counts = dict(Counter(r['cache_status'] for r in rows))
            lookups = sum(cache_counts.get(k, 0) for k in CACHE_LOOKUPS)
            cache_hits = sum(cache_counts.get(k, 0) for k in CACHE_HITS)
            redis_delta = None
            if redis_before is not None and redis_after is not None:
                redis_delta = {
                    k: redis_after[k] - redis_before[k]
                    for k in redis_after
                    if isinstance(redis_after[k], int) and isinstance(redis_before.get(k), int)
                }
                redis_lookups = redis_delta.get('keyspace_hits', 0) + redis_delta.get('keyspace_misses', 0)
                redis_delta['hit_rate'] = (
                    redis_delta.get('keyspace_hits', 0) / redis_lookups if redis_lookups else 0.0
                )
            result = {
                'round': trial,
                'requests': len(rows),
                'seconds': elapsed,
                'qps': len(rows) / elapsed,
                'successful_qps': successes / elapsed,
                'mean_ms': statistics.mean(latencies),
                'p95_ms': percentile(latencies, .95),
                'p99_ms': percentile(latencies, .99),
                'errors': len(rows) - successes,
                'error_rate': (len(rows) - successes) / len(rows),
                'http_status_counts': dict(Counter(r['status'] for r in rows)),
                'sql_selects': sum_field('sql_selects'),
                'task_selects': sum_field('task_selects'),
                'cache_status_counts': cache_counts,
                'cache_hit_rate': cache_hits / lookups if lookups else 0.0,
                'redis_before': redis_before,
                'redis_after': redis_after,
                'redis_delta': redis_delta,
            }
            summaries.append(result)
            allrows.extend(dict(round=trial, **r) for r in rows)
            print(json.dumps(result, ensure_ascii=False), flush=True)

        submit_e2e = None
        if a.mode == 'submit':
            ids = sorted({
                r['submission_id'] for r in allrows
                if r['submission_id'] is not None and r['dispatch_confirmed']
            })
            terminal = []
            pending_ids = []

            def poll_submission(sid):
                deadline = time.monotonic() + a.max_wait_seconds
                while time.monotonic() < deadline:
                    try:
                        r = client.get(f'submissions/{sid}')
                        r.raise_for_status()
                        state = r.json()
                        if state['status'] in ('failed', 'succeeded'):
                            return {
                                'id': sid,
                                'status': state['status'],
                                'verdict': (state.get('result') or {}).get('judge', {}).get('verdict'),
                                'created_at': state['created_at'],
                                'updated_at': state['updated_at'],
                                'observed_elapsed_s': time.perf_counter() - workload_started,
                                'observed_at': datetime.now(timezone.utc).isoformat(),
                            }
                    except httpx.HTTPError:
                        pass
                    time.sleep(a.poll_interval_ms / 1000)
                return {'id': sid, 'status': 'pending'}

            with ThreadPoolExecutor(max_workers=min(a.concurrency, max(1, len(ids)))) as pool:
                polled = list(pool.map(poll_submission, ids))
            for row in polled:
                if row['status'] in ('failed', 'succeeded'):
                    terminal.append(row)
                else:
                    pending_ids.append(row['id'])
            elapsed_e2e = max((x['observed_elapsed_s'] for x in terminal), default=None)
            succeeded = sum(x['status'] == 'succeeded' for x in terminal)
            accepted = sum(x['verdict'] == 'AC' for x in terminal)
            submit_e2e = {
                'dispatched_ids': ids,
                'terminal': terminal,
                'pending_ids': pending_ids,
                'terminal_count': len(terminal),
                'succeeded_count': succeeded,
                'infrastructure_failure_count': sum(x['status'] == 'failed' for x in terminal),
                'accepted_count': accepted,
                'other_verdict_count': succeeded - accepted,
                'client_observed_total_seconds': elapsed_e2e,
                'completion_qps': len(terminal) / elapsed_e2e if terminal and elapsed_e2e else None,
                'accepted_qps': accepted / elapsed_e2e if terminal and elapsed_e2e else None,
                'completion_rate': len(terminal) / len(ids) if ids else 0.0,
            }
            (a.out / f'{a.label}_judge_completion.json').write_text(
                json.dumps(submit_e2e, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

    with (a.out / f'{a.label}_requests.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(allrows[0]))
        writer.writeheader()
        writer.writerows(allrows)
    summary = {
        'label': a.label,
        'mode': a.mode,
        'concurrency': a.concurrency,
        'requests_per_round': a.requests,
        'warmup': a.warmup,
        'ids': a.ids,
        'missing_id': a.missing_id,
        'preflight_warms_cache': True,
        'client_platform': platform.platform(),
        'metric_definitions': {
            'cache_hit_rate': 'positive/negative cache outcomes divided by cache lookup outcomes in HTTP responses',
            'redis_hit_rate': 'Redis keyspace_hits delta divided by hits+misses in the round',
            'sql_selects': 'all SELECT statements during API request, including auth/RBAC',
            'task_selects': 'API SELECT statements whose FROM target is tasks',
        },
        'rounds': summaries,
        'submit_e2e': submit_e2e,
    }
    (a.out / f'{a.label}_summary.json').write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
