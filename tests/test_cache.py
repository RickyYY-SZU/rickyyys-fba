from app.core import cache
from app.core.config import settings
from app.core.database import SessionLocal
from app.models import Task
from app.service import tasks, processor

BASE = '/api/v1/tasks'


def create(client, headers):
    res = client.post(BASE, headers=headers, json={'title': '原名称', 'text': 'hello world'})
    assert res.status_code == 201, res.text
    return res.json()['id']


def count_queries(monkeypatch):
    calls = []
    original = tasks.tasks.get

    def counted(db, task_id):
        calls.append(task_id)
        return original(db, task_id)

    monkeypatch.setattr(tasks.tasks, 'get', counted)
    return calls


def test_cache_penetration(client, member, redis_cache, monkeypatch):
    calls = count_queries(monkeypatch)
    missing = 999999
    for _ in range(5):
        assert client.get(f'{BASE}/{missing}', headers=member).status_code == 404
    assert calls == [missing]  # 只执行一次任务表查询（JWT/RBAC仍会查用户权限）
    assert redis_cache.get(cache.task_key(missing)) == cache.EMPTY
    assert redis_cache.ttl(cache.task_key(missing)) == settings.task_empty_ttl
    redis_cache.now += settings.task_empty_ttl
    assert client.get(f'{BASE}/{missing}', headers=member).status_code == 404
    assert calls == [missing, missing]


def test_positive_cache_and_permission(client, member, admin, redis_cache, monkeypatch):
    task_id = create(client, admin)
    calls = count_queries(monkeypatch)
    # 冷缓存越权不能污染共享缓存
    assert client.get(f'{BASE}/{task_id}', headers=member).status_code == 404
    assert redis_cache.get(cache.task_key(task_id)) is None
    first = client.get(f'{BASE}/{task_id}', headers=admin)
    assert first.status_code == 200
    assert client.get(f'{BASE}/{task_id}', headers=admin).json() == first.json()
    # 热缓存越权仍返回404
    assert client.get(f'{BASE}/{task_id}', headers=member).status_code == 404
    assert calls == [task_id, task_id]
    assert redis_cache.ttl(cache.task_key(task_id)) == settings.task_cache_ttl


def test_invalidate_on_create_update_delete(client, admin, redis_cache):
    # 新数据库从 ID 1 开始；先缓存一个未来任务的空值。
    assert client.get(f'{BASE}/1', headers=admin).status_code == 404
    task_id = create(client, admin)
    assert task_id == 1
    key = cache.task_key(task_id)
    assert redis_cache.get(key) is None
    assert client.get(f'{BASE}/{task_id}', headers=admin).json()['title'] == '原名称'
    assert redis_cache.get(key) is not None
    assert client.put(f'{BASE}/{task_id}', headers=admin, json={'title': '新名称'}).status_code == 200
    assert redis_cache.get(key) is None
    assert client.get(f'{BASE}/{task_id}', headers=admin).json()['title'] == '新名称'
    assert client.delete(f'{BASE}/{task_id}', headers=admin).status_code == 204
    assert redis_cache.get(key) is None
    assert client.get(f'{BASE}/{task_id}', headers=admin).status_code == 404
    assert redis_cache.get(key) == cache.EMPTY


def test_worker_and_dispatch_invalidation(client, member, redis_cache, monkeypatch):
    task_id = create(client, member)
    key = cache.task_key(task_id)
    assert client.get(f'{BASE}/{task_id}', headers=member).json()['status'] == 'created'
    sent = []
    monkeypatch.setattr(tasks, 'publish', lambda *args: sent.append(args))
    assert client.post(f'{BASE}/{task_id}/run', headers=member).status_code == 202
    assert redis_cache.get(key) is None
    assert client.get(f'{BASE}/{task_id}', headers=member).json()['status'] == 'queued'
    assert redis_cache.get(key) is None  # 排队状态不缓存
    # 模拟遗留缓存，验证 Worker 终态提交后主动失效。
    redis_cache.set(key, cache.EMPTY, ex=60)
    assert processor.process_task(*sent[0]) == 'succeeded'
    assert redis_cache.get(key) is None
    assert client.get(f'{BASE}/{task_id}', headers=member).json()['status'] == 'succeeded'


def test_cache_outage_falls_back(client, admin, monkeypatch):
    def offline():
        raise OSError('Redis unavailable')
    monkeypatch.setattr(cache, '_client', offline)
    task_id = create(client, admin)
    assert client.get(f'{BASE}/{task_id}', headers=admin).status_code == 200
    assert client.get(f'{BASE}/999999', headers=admin).status_code == 404
    assert client.put(f'{BASE}/{task_id}', headers=admin, json={'title': '降级可用'}).status_code == 200
    assert client.delete(f'{BASE}/{task_id}', headers=admin).status_code == 204


def test_rollback_keeps_cache(client, admin, redis_cache, monkeypatch):
    task_id = create(client, admin)
    key = cache.task_key(task_id)
    assert client.get(f'{BASE}/{task_id}', headers=admin).status_code == 200
    before = redis_cache.get(key)
    def fail(*args):
        raise RuntimeError('event failure')
    monkeypatch.setattr(tasks.tasks, 'add_event', fail)
    assert client.put(f'{BASE}/{task_id}', headers=admin, json={'title': '不应提交'}).status_code == 500
    assert redis_cache.get(key) == before
    with SessionLocal() as db:
        assert db.get(Task, task_id).title == '原名称'
