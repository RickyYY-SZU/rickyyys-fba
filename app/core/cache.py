"""任务详情旁路缓存：只缓存查询结果，数据库仍是真实数据源。"""
import logging
from functools import lru_cache

from pydantic import ValidationError

from app.core.config import settings
from app.schemas import TaskOut

logger = logging.getLogger(__name__)
EMPTY = 'null'  # Redis 有值，但数据库中没有这条任务


@lru_cache(maxsize=1)
def _client():
    from redis import Redis
    return Redis.from_url(settings.redis_cache_url, decode_responses=True,
                          socket_connect_timeout=0.5, socket_timeout=0.5)


def _call(method, *args, **kwargs):
    # 缓存是可选加速层。只在 Redis 调用边界降级，不捕获数据库/业务异常。
    try:
        return getattr(_client(), method)(*args, **kwargs)
    except Exception as exc:
        logger.warning('task cache %s unavailable: %s', method, type(exc).__name__)
        return None


def task_key(task_id: int) -> str:
    return f'fba-lite:task:detail:{task_id}'


def read_task(task_id: int) -> str | TaskOut | None:
    """None = 未命中；EMPTY = 命中空值；TaskOut = 命中正常数据。"""
    value = _call('get', task_key(task_id))
    if value is None or value == EMPTY:
        return value
    try:
        task = TaskOut.model_validate_json(value)
        return task if task.id == task_id else None
    except ValidationError:
        return None  # 非法缓存内容视为未命中


def save_task(task: TaskOut) -> None:
    # 排队中的任务不缓存，便于前端及时看到 Worker 执行结果。
    if task.status != 'queued':
        _call('set', task_key(task.id), task.model_dump_json(), ex=settings.task_cache_ttl)


def save_empty(task_id: int) -> None:
    _call('set', task_key(task_id), EMPTY, ex=settings.task_empty_ttl)


def invalidate_task(task_id: int) -> None:
    _call('delete', task_key(task_id))
