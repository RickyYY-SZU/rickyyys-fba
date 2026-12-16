"""Real API/database audit for duplicate delivery and owner isolation."""
import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from sqlalchemy import func, select

from app.core import cache
from app.crud import tasks as task_crud
from app.core.database import SessionLocal
from app.models import Task, TaskEvent


CODE = 'a,b=map(int,input().split());print(a+b)'


def login(client, username, password):
    response = client.post('/auth/login', json={'username': username, 'password': password})
    response.raise_for_status()
    return response.json()['access_token']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base', default='http://127.0.0.1:8000/api/v1')
    parser.add_argument('--out', type=Path, default=Path('results/reliability/reliability_audit.json'))
    args = parser.parse_args()

    admin_password = os.environ.get('OJ_BENCH_PASSWORD', '')
    if not admin_password:
        raise SystemExit('OJ_BENCH_PASSWORD is required')
    members = [('audit_member_a', 'AuditPass_123'), ('audit_member_b', 'AuditPass_123')]

    with httpx.Client(base_url=args.base, timeout=30, trust_env=False) as admin_client:
        admin_token = login(admin_client, 'admin', admin_password)
        admin_headers = {'Authorization': 'Bearer ' + admin_token}
        user_creation = {}
        for username, password in members:
            response = admin_client.post('/users', headers=admin_headers,
                                         json={'username': username, 'password': password, 'role': 'member'})
            user_creation[username] = response.status_code

        token_a = login(admin_client, *members[0])
        token_b = login(admin_client, *members[1])
        a_headers = {'Authorization': 'Bearer ' + token_a}
        b_headers = {'Authorization': 'Bearer ' + token_b}

        created = admin_client.post('/submissions', headers=a_headers,
                                    json={'problem_id': 'sum-two', 'language': 'python3', 'code': CODE})
        created.raise_for_status()
        submission = created.json()
        sid = submission['id']

        def duplicate_retry(_):
            with httpx.Client(base_url=args.base, timeout=30, trust_env=False) as client:
                response = client.post(f'/submissions/{sid}/retry', headers=a_headers)
                body = response.json() if response.headers.get('content-type', '').startswith('application/json') else {}
                return {
                    'status_code': response.status_code,
                    'dispatch_confirmed': body.get('dispatch_confirmed'),
                    'detail': body.get('detail'),
                }

        with ThreadPoolExecutor(max_workers=4) as pool:
            duplicate_deliveries = list(pool.map(duplicate_retry, range(4)))

        deadline = time.monotonic() + 180
        terminal = None
        while time.monotonic() < deadline:
            response = admin_client.get(f'/submissions/{sid}', headers=a_headers)
            response.raise_for_status()
            terminal = response.json()
            if terminal['status'] in ('succeeded', 'failed'):
                break
            time.sleep(.25)

        events = admin_client.get(f'/submissions/{sid}/events', headers=a_headers)
        events.raise_for_status()
        event_actions = [item['action'] for item in events.json()]
        cache_probe = admin_client.get(f'/submissions/{sid}', headers=a_headers)
        cache_probe.raise_for_status()

        isolation = {
            'other_member_detail_status': admin_client.get(
                f'/submissions/{sid}', headers=b_headers).status_code,
            'other_member_events_status': admin_client.get(
                f'/submissions/{sid}/events', headers=b_headers).status_code,
            'other_member_retry_status': admin_client.post(
                f'/submissions/{sid}/retry', headers=b_headers).status_code,
            'other_member_history_ids': [
                row['id'] for row in admin_client.get(
                    '/submissions?limit=100', headers=b_headers).json()
            ],
            'owner_detail_status': admin_client.get(
                f'/submissions/{sid}', headers=a_headers).status_code,
            'owner_history_ids': [
                row['id'] for row in admin_client.get(
                    '/submissions?limit=100', headers=a_headers).json()
            ],
            'admin_detail_status': admin_client.get(
                f'/submissions/{sid}', headers=admin_headers).status_code,
        }

        with SessionLocal() as db:
            stored = db.get(Task, sid)
            stored_snapshot = {
                'status': stored.status,
                'result': stored.result,
                'owner_id': stored.owner_id,
                'dispatch_id': stored.dispatch_id,
            }
            terminal_events = db.scalar(
                select(func.count()).select_from(TaskEvent).where(
                    TaskEvent.task_id == sid,
                    TaskEvent.action.in_(['succeeded', 'failed']),
                )
            )
            event_counts = dict(db.execute(
                select(TaskEvent.action, func.count()).where(TaskEvent.task_id == sid)
                .group_by(TaskEvent.action)
            ).all())
            before_tasks = db.scalar(select(func.count()).select_from(Task))
            before_events = db.scalar(select(func.count()).select_from(TaskEvent))

        try:
            with SessionLocal.begin() as db:
                rolled_back = task_crud.create(
                    db, owner_id=1, title='transaction rollback audit', text='not committed')
                task_crud.add_event(db, rolled_back.id, 'created')
                raise RuntimeError('intentional rollback after two InnoDB writes')
        except RuntimeError:
            pass

        with SessionLocal() as db:
            after_tasks = db.scalar(select(func.count()).select_from(Task))
            after_events = db.scalar(select(func.count()).select_from(TaskEvent))
        cached_task = cache.read_task(sid)
        cached_snapshot = None
        if cached_task not in (None, cache.EMPTY):
            cached_snapshot = {
                'status': cached_task.status,
                'result': cached_task.result,
                'owner_id': cached_task.owner_id,
            }

        report = {
            'user_creation_statuses': user_creation,
            'submission_id': sid,
            'initial_dispatch_confirmed': submission.get('dispatch_confirmed'),
            'duplicate_retry_requests': duplicate_deliveries,
            'terminal': terminal,
            'event_actions': event_actions,
            'event_counts': event_counts,
            'terminal_event_count': terminal_events,
            'permission_isolation': isolation,
            'cache_consistency': {
                'cache_status': cache_probe.headers.get('X-Cache-Status'),
                'api_status': cache_probe.json()['status'],
                'api_result': cache_probe.json().get('result'),
                'database': stored_snapshot,
                'redis': cached_snapshot,
                'matches': (
                    cache_probe.json()['status'] == stored_snapshot['status']
                    and cache_probe.json().get('result') == stored_snapshot['result']
                    and cached_snapshot is not None
                    and cached_snapshot['status'] == stored_snapshot['status']
                    and cached_snapshot['result'] == stored_snapshot['result']
                    and cached_snapshot['owner_id'] == stored_snapshot['owner_id']
                ),
            },
            'transaction_rollback': {
                'tasks_before': before_tasks,
                'tasks_after': after_tasks,
                'events_before': before_events,
                'events_after': after_events,
                'both_rolled_back': before_tasks == after_tasks and before_events == after_events,
            },
        }
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        print(json.dumps(report, indent=2, ensure_ascii=False))
        assert terminal and terminal['status'] == 'succeeded'
        assert terminal['result']['judge']['verdict'] == 'AC'
        assert terminal_events == 1
        assert report['transaction_rollback']['both_rolled_back']
        assert report['cache_consistency']['matches']
        assert isolation['other_member_detail_status'] == 404
        assert isolation['other_member_events_status'] == 404
        assert isolation['other_member_retry_status'] == 404
        assert sid not in isolation['other_member_history_ids']


if __name__ == '__main__':
    main()
