import time
from concurrent.futures import ThreadPoolExecutor

from app.core import cache
from app.core.config import settings
from app.core.database import SessionLocal
from app.service import tasks
from app.service.users import get_actor


def test_cache_status_survives_sync_endpoint_boundary(client, member):
    first = client.get('/api/v1/tasks/999999', headers=member)
    second = client.get('/api/v1/tasks/999999', headers=member)
    assert first.status_code == second.status_code == 404
    assert first.headers['X-Cache-Status'] == 'miss'
    assert second.headers['X-Cache-Status'] == 'negative_hit'


def test_ttl_jitter_preserves_minimum(monkeypatch):
    monkeypatch.setattr(settings, 'task_cache_ttl', 100)
    monkeypatch.setattr(settings, 'task_cache_ttl_jitter_pct', 10)
    samples = [cache._cache_ttl(100) for _ in range(200)]
    assert min(samples) >= 100
    assert max(samples) <= 110
    assert len(set(samples)) > 1


def test_cold_misses_are_coalesced(client, admin, redis_cache, monkeypatch):
    monkeypatch.setattr(settings, 'task_cache_lock_enabled', True)
    missing_id = 900_000
    calls = []
    original = tasks.tasks.get

    def slow_get(db, task_id):
        calls.append(task_id)
        time.sleep(0.05)
        return original(db, task_id)

    monkeypatch.setattr(tasks.tasks, 'get', slow_get)
    with SessionLocal() as db:
        actor = get_actor(db, 1)

    def read_missing(_):
        with SessionLocal() as db:
            try:
                tasks.get(db, actor, missing_id)
            except Exception:
                return '404'
        return '200'

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(read_missing, range(8)))
    assert results == ['404'] * 8
    assert calls == [missing_id]
    assert redis_cache.get(cache.task_key(missing_id)) == cache.EMPTY
