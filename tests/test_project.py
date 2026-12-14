from datetime import datetime, timedelta, timezone

import jwt
from sqlalchemy import func, select

from app.core.config import settings
from app.core.database import SessionLocal
from app.models import Task, TaskEvent, User
from app.service import processor, tasks


BASE = '/api/v1'


def create_task(client, headers):
    res = client.post(BASE + '/tasks', headers=headers, json={'title': '文本分析', 'text': 'hello world\nhello'})
    assert res.status_code == 201, res.text
    return res.json()['id']


def test_jwt_and_password(client, admin):
    assert client.get(BASE + '/auth/me').status_code == 401
    assert client.post(BASE + '/auth/login', json={'username': 'admin', 'password': 'wrong_password'}).status_code == 401
    assert client.get(BASE + '/auth/me', headers=admin).json()['role'] == 'admin'
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == 'admin'))
        assert user.password_hash != 'TestAdmin_123'
    now = datetime.now(timezone.utc)
    expired = jwt.encode({'sub': '1', 'iat': now - timedelta(hours=2), 'exp': now - timedelta(hours=1)}, settings.jwt_secret, algorithm='HS256')
    assert client.get(BASE + '/auth/me', headers={'Authorization': 'Bearer ' + expired}).status_code == 401
    assert client.get(BASE + '/auth/me', headers={'Authorization': 'Bearer garbage'}).status_code == 401


def test_rbac_and_owner_scope(client, admin, member):
    task_id = create_task(client, admin)
    assert client.post(BASE + '/users', headers=member, json={'username': 'hacker', 'password': 'password123', 'role': 'admin'}).status_code == 403
    for method, path, kwargs in [('get', '', {}), ('put', '', {'json': {'title': 'bad'}}), ('delete', '', {}), ('post', '/run', {}), ('get', '/events', {})]:
        assert getattr(client, method)(f'{BASE}/tasks/{task_id}{path}', headers=member, **kwargs).status_code == 404
    own_id = create_task(client, member)
    assert [t['id'] for t in client.get(BASE + '/tasks', headers=member).json()] == [own_id]
    assert len(client.get(BASE + '/tasks', headers=admin).json()) == 2
    assert client.get(f'{BASE}/tasks/{own_id}', headers=admin).status_code == 200


def test_crud_and_events(client, member):
    task_id = create_task(client, member)
    res = client.put(f'{BASE}/tasks/{task_id}', headers=member, json={'title': '新名称'})
    assert res.json()['title'] == '新名称'
    assert [e['action'] for e in client.get(f'{BASE}/tasks/{task_id}/events', headers=member).json()] == ['created', 'renamed']
    assert client.delete(f'{BASE}/tasks/{task_id}', headers=member).status_code == 204
    assert client.get(f'{BASE}/tasks/{task_id}', headers=member).status_code == 404
    with SessionLocal() as db:
        assert db.get(Task, task_id).deleted is True


def test_atomic_rollback(client, member, monkeypatch):
    def fail(*args):
        raise RuntimeError('模拟事件写入失败')
    monkeypatch.setattr(tasks.tasks, 'add_event', fail)
    res = client.post(BASE + '/tasks', headers=member, json={'title': 'rollback', 'text': 'text'})
    assert res.status_code == 500
    assert res.headers['X-Request-ID']
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Task)) == 0
        assert db.scalar(select(func.count()).select_from(TaskEvent)) == 0


def test_dispatch_and_idempotency(client, member, monkeypatch):
    sent = []
    def publish(task_id, dispatch_id):
        with SessionLocal() as db:
            assert db.get(Task, task_id).status == 'queued'  # 发布前事务已经提交
        sent.append((task_id, dispatch_id))
    monkeypatch.setattr(tasks, 'publish', publish)
    task_id = create_task(client, member)
    assert client.post(f'{BASE}/tasks/{task_id}/run', headers=member).status_code == 202
    assert client.post(f'{BASE}/tasks/{task_id}/run', headers=member).status_code == 202
    assert sent[0] == sent[1]
    assert client.delete(f'{BASE}/tasks/{task_id}', headers=member).status_code == 409
    assert processor.process_task(*sent[0]) == 'succeeded'
    assert processor.process_task(*sent[1]) == 'ignored'
    task = client.get(f'{BASE}/tasks/{task_id}', headers=member).json()
    assert task['result'] == {'characters': 17, 'words': 3, 'lines': 2}
    assert task['status'] == 'succeeded'
    assert [e['action'] for e in client.get(f'{BASE}/tasks/{task_id}/events', headers=member).json()] == ['created', 'queued', 'succeeded']
    assert client.post(f'{BASE}/tasks/{task_id}/run', headers=member).status_code == 409


def test_publish_failure_and_retry(client, member, monkeypatch):
    def fail(*args):
        raise OSError('broker offline')
    monkeypatch.setattr(tasks, 'publish', fail)
    task_id = create_task(client, member)
    assert client.post(f'{BASE}/tasks/{task_id}/run', headers=member).status_code == 503
    with SessionLocal() as db:
        old_id = db.get(Task, task_id).dispatch_id
    sent = []
    monkeypatch.setattr(tasks, 'publish', lambda *args: sent.append(args))
    assert client.post(f'{BASE}/tasks/{task_id}/run', headers=member).status_code == 202
    assert sent == [(task_id, old_id)]
    assert processor.process_task(task_id, old_id) == 'succeeded'


def test_failed_task_new_dispatch(client, member, monkeypatch):
    sent = []
    monkeypatch.setattr(tasks, 'publish', lambda *args: sent.append(args))
    task_id = create_task(client, member)
    client.post(f'{BASE}/tasks/{task_id}/run', headers=member)
    original = processor.analyze_text
    def fail(_):
        raise RuntimeError('processing error')
    monkeypatch.setattr(processor, 'analyze_text', fail)
    assert processor.process_task(*sent[0]) == 'failed'
    assert client.post(f'{BASE}/tasks/{task_id}/run', headers=member).status_code == 202
    assert sent[0] != sent[1]
    monkeypatch.setattr(processor, 'analyze_text', original)
    assert processor.process_task(*sent[0]) == 'ignored'
    assert processor.process_task(*sent[1]) == 'succeeded'


def test_middleware_and_schema(client, member):
    res = client.get('/health')
    assert res.status_code == 200 and res.headers['X-Request-ID']
    assert float(res.headers['X-Process-Time-Ms']) >= 0
    invalid = client.post(BASE + '/tasks', headers=member, json={'title': 'x', 'text': 'x', 'owner_id': 1})
    assert invalid.status_code == 422 and invalid.headers['X-Request-ID']


def test_concurrent_duplicate_delivery(client, member, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    sent = []
    monkeypatch.setattr(tasks, 'publish', lambda *args: sent.append(args))
    task_id = create_task(client, member)
    client.post(f'{BASE}/tasks/{task_id}/run', headers=member)
    original = processor.analyze_text
    barrier = Barrier(2, timeout=5)
    def analyze(text):
        barrier.wait()
        return original(text)
    monkeypatch.setattr(processor, 'analyze_text', analyze)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: processor.process_task(*sent[0]), range(2)))
    assert sorted(results) == ['ignored', 'succeeded']
    assert [e['action'] for e in client.get(f'{BASE}/tasks/{task_id}/events', headers=member).json()] == ['created', 'queued', 'succeeded']
