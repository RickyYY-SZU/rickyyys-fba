"""真实 Redis 缓存联调：先启动 API 和 Redis，再运行 python -m scripts.cache_smoke。"""
from getpass import getpass
from urllib.error import HTTPError

from redis import Redis

from app.core.cache import EMPTY, task_key
from app.core.config import settings
from scripts.smoke import call


def expect_missing(path, token):
    try:
        call('GET', path, token)
    except HTTPError as exc:
        assert exc.code == 404, exc.code
    else:
        raise AssertionError('预期返回 404')


def main():
    redis = Redis.from_url(settings.redis_cache_url, decode_responses=True,
                           socket_connect_timeout=2, socket_timeout=2)
    assert redis.ping(), 'Redis 不可用'
    token = call('POST', '/auth/login', body={
        'username': 'admin', 'password': getpass('管理员密码：'),
    })['access_token']
    task = call('POST', '/tasks', token, {'title': '缓存联调测试', 'text': 'hello world'})
    task_id = task['id']
    key = task_key(task_id)
    path = f'/tasks/{task_id}'
    assert call('GET', path, token)['title'] == '缓存联调测试'
    assert redis.get(key) not in (None, EMPTY)
    assert 0 < redis.ttl(key) <= settings.task_cache_ttl
    print('正常数据缓存及 TTL：通过')
    call('PUT', path, token, {'title': '缓存更新测试'})
    assert redis.get(key) is None
    assert call('GET', path, token)['title'] == '缓存更新测试'
    print('更新后缓存失效：通过')
    # DELETE 返回 204 无响应体，单独发送，避免 smoke.call 尝试解析空 JSON。
    from urllib.request import Request, urlopen
    from scripts.smoke import BASE
    req = Request(BASE + path, method='DELETE', headers={'Authorization': 'Bearer ' + token})
    with urlopen(req, timeout=15) as response:
        assert response.status == 204
    assert redis.get(key) is None
    for _ in range(5):
        expect_missing(path, token)
    assert redis.get(key) == EMPTY
    assert 0 < redis.ttl(key) <= settings.task_empty_ttl
    print('删除后空值缓存及重复 404：通过')
    print('真实 Redis 缓存联调通过；数据库访问次数由 pytest 的 test_cache_penetration 验证。')
    redis.close()


if __name__ == '__main__':
    main()
