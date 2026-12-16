"""Real Redis/HTTP experiments for stampede locking and TTL jitter."""
import argparse
import csv
import json
import math
import os
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from redis import Redis

from app.core import cache
from app.core.config import settings


def percentile(values, p):
    return sorted(values)[max(0, math.ceil(len(values) * p) - 1)]


def login(client):
    response = client.post('/auth/login', json={
        'username': os.environ.get('OJ_BENCH_USER', 'admin'),
        'password': os.environ['OJ_BENCH_PASSWORD'],
    })
    response.raise_for_status()
    return response.json()['access_token']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--mode', choices=['stampede', 'ttl'], required=True)
    parser.add_argument('--base', default='http://127.0.0.1:8000/api/v1')
    parser.add_argument('--ids', nargs='+', type=int, required=True)
    parser.add_argument('--concurrency', type=int, default=64)
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--label', required=True)
    parser.add_argument('--out', type=Path, default=Path('results/cache_controls'))
    args = parser.parse_args()
    if args.mode == 'stampede' and len(args.ids) != 1:
        parser.error('stampede requires exactly one id')

    redis = Redis.from_url(settings.redis_cache_url, decode_responses=True,
                           socket_connect_timeout=1, socket_timeout=1)
    with httpx.Client(
        base_url=args.base, timeout=30, trust_env=False,
        limits=httpx.Limits(max_connections=max(64, args.concurrency),
                            max_keepalive_connections=max(64, args.concurrency)),
    ) as client:
        token = login(client)
        headers = {'Authorization': 'Bearer ' + token}

        if args.mode == 'ttl':
            rows = []
            for task_id in args.ids:
                redis.delete(cache.task_key(task_id), cache.lock_key(task_id))
                response = client.get(f'/submissions/{task_id}', headers=headers)
                response.raise_for_status()
                rows.append({
                    'task_id': task_id,
                    'cache_status': response.headers.get('X-Cache-Status'),
                    'ttl_seconds': redis.ttl(cache.task_key(task_id)),
                })
            ttls = [row['ttl_seconds'] for row in rows]
            report = {
                'label': args.label,
                'mode': 'ttl',
                'configured_ttl': settings.task_cache_ttl,
                'jitter_pct': settings.task_cache_ttl_jitter_pct,
                'rows': rows,
                'min_ttl': min(ttls),
                'max_ttl': max(ttls),
                'unique_ttls': sorted(set(ttls)),
                'spread_seconds': max(ttls) - min(ttls),
            }
        else:
            task_id = args.ids[0]
            check = client.get(f'/submissions/{task_id}', headers=headers)
            check.raise_for_status()
            rounds = []
            raw_rows = []
            for round_no in range(1, args.rounds + 1):
                redis.delete(cache.task_key(task_id), cache.lock_key(task_id))
                start_gate = threading.Event()

                def request(_):
                    start_gate.wait()
                    started = time.perf_counter()
                    response = client.get(f'/submissions/{task_id}', headers=headers)
                    return {
                        'round': round_no,
                        'status': response.status_code,
                        'latency_ms': (time.perf_counter() - started) * 1000,
                        'cache_status': response.headers.get('X-Cache-Status'),
                        'sql_selects': int(response.headers.get('X-SQL-Selects', 0)),
                        'task_selects': int(response.headers.get('X-Task-Selects', 0)),
                    }

                with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
                    futures = [pool.submit(request, i) for i in range(args.concurrency)]
                    time.sleep(.05)
                    wall_start = time.perf_counter()
                    start_gate.set()
                    rows = [future.result() for future in futures]
                    elapsed = time.perf_counter() - wall_start
                latencies = [row['latency_ms'] for row in rows]
                rounds.append({
                    'round': round_no,
                    'requests': len(rows),
                    'seconds': elapsed,
                    'qps': len(rows) / elapsed,
                    'mean_ms': statistics.mean(latencies),
                    'p95_ms': percentile(latencies, .95),
                    'p99_ms': percentile(latencies, .99),
                    'task_selects': sum(row['task_selects'] for row in rows),
                    'sql_selects': sum(row['sql_selects'] for row in rows),
                    'cache_status_counts': {
                        key: sum(row['cache_status'] == key for row in rows)
                        for key in sorted({row['cache_status'] for row in rows})
                    },
                    'ttl_after_round': redis.ttl(cache.task_key(task_id)),
                })
                raw_rows.extend(rows)
            report = {
                'label': args.label,
                'mode': 'stampede',
                'concurrency': args.concurrency,
                'lock_enabled': settings.task_cache_lock_enabled,
                'lock_wait_ms': settings.task_cache_lock_wait_ms,
                'rounds': rounds,
            }

    args.out.mkdir(parents=True, exist_ok=True)
    if args.mode == 'stampede':
        with (args.out / f'{args.label}_requests.csv').open('w', newline='', encoding='utf-8') as file:
            writer = csv.DictWriter(file, fieldnames=list(raw_rows[0]))
            writer.writeheader()
            writer.writerows(raw_rows)
    (args.out / f'{args.label}.json').write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
