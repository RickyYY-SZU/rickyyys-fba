import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# 在导入应用前配置独立的临时数据库，绝不操作用户真实数据库。
_temp = tempfile.TemporaryDirectory(prefix='fba-lite-test-')
os.environ['DATABASE_URL'] = f'sqlite:///{Path(_temp.name) / "test.db"}'
os.environ['JWT_SECRET'] = 'test-only-secret-' + 'x' * 48
os.environ['OJ_CATALOG_PATH'] = str(Path(__file__).resolve().parents[1] / 'data/oj_problems.json')

from app.bootstrap import initialize
from app.core.database import Base, engine
from app.main import create_app

app = create_app(legacy=True)


@pytest.fixture
def client():
    Base.metadata.drop_all(engine)
    initialize('TestAdmin_123')
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(engine)


@pytest.fixture
def admin(client):
    return login(client, 'admin', 'TestAdmin_123')


def login(client, username, password):
    res = client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert res.status_code == 200, res.text
    return {'Authorization': 'Bearer ' + res.json()['access_token']}


@pytest.fixture
def member(client, admin):
    res = client.post('/api/v1/users', headers=admin,
                      json={'username': 'alice', 'password': 'Alice_1234', 'role': 'member'})
    assert res.status_code == 201, res.text
    return login(client, 'alice', 'Alice_1234')


class MemoryRedis:
    """Redis 测试替身：模拟字符串、过期与删除；不连接真实服务。"""

    def __init__(self):
        self.values = {}
        self.locks = {}
        self.now = 0

    def get(self, key):
        item = self.values.get(key)
        if item is not None and item[1] > self.now:
            return item[0]
        self.values.pop(key, None)
        return None

    def set(self, key, value, *, ex=None, nx=False, px=None):
        if nx and key in self.locks:
            return None
        if px is not None:
            self.locks[key] = (value, self.now + px / 1000)
        else:
            self.values[key] = (value, self.now + ex)
        return True

    def delete(self, key):
        return int(self.values.pop(key, None) is not None)

    def ttl(self, key):
        return self.values[key][1] - self.now if self.get(key) is not None else -2

    def eval(self, script, numkeys, key, token):
        item = self.locks.get(key)
        if item is not None and item[0] == token and item[1] > self.now:
            self.locks.pop(key)
            return 1
        return 0


@pytest.fixture(autouse=True)
def redis_cache(monkeypatch):
    from app.core import cache
    from app.core.config import settings
    monkeypatch.setattr(settings, 'task_cache_ttl_jitter_pct', 0)
    fake = MemoryRedis()
    monkeypatch.setattr(cache, '_client', lambda: fake)
    return fake
