"""Optional cache-aside detail cache. MySQL remains the source of truth."""
import logging
import secrets
import time
from contextvars import ContextVar
from functools import lru_cache

from pydantic import ValidationError

from app.core.config import settings
from app.schemas import TaskOut


logger = logging.getLogger(__name__)
EMPTY = 'null'
cache_stats: ContextVar[dict | None] = ContextVar('cache_stats', default=None)
RELEASE_LOCK = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


@lru_cache(maxsize=1)
def _client():
    from redis import Redis
    return Redis.from_url(settings.redis_cache_url, decode_responses=True,
                          socket_connect_timeout=0.5, socket_timeout=0.5)


def _note(field: str) -> None:
    stats = cache_stats.get()
    if stats is not None:
        stats[field] = stats.get(field, 0) + 1


def _mark(outcome: str) -> None:
    # ContextVar.set in FastAPI's sync worker would not propagate back to the
    # async middleware. The mutable per-request dict is shared across that hop.
    stats = cache_stats.get()
    if stats is not None:
        stats['outcome'] = outcome


def _call(method, *args, **kwargs):
    if not settings.task_cache_enabled and method != 'delete':
        return None
    try:
        return getattr(_client(), method)(*args, **kwargs)
    except Exception as exc:
        _note('redis_errors')
        logger.warning('task cache %s unavailable: %s', method, type(exc).__name__)
        return None


def task_key(task_id: int) -> str:
    return f'{settings.task_cache_namespace}:task:detail:{task_id}'


def lock_key(task_id: int) -> str:
    return f'{settings.task_cache_namespace}:task:detail-lock:{task_id}'


def _cache_ttl(base: int) -> int:
    # Jitter only extends TTL, preserving the documented minimum lifetime.
    pct = settings.task_cache_ttl_jitter_pct
    extra = secrets.randbelow(base * pct // 100 + 1) if pct else 0
    return base + extra


def _decode(value, task_id: int):
    if value is None or value == EMPTY:
        return value
    try:
        task = TaskOut.model_validate_json(value)
        return task if task.id == task_id else None
    except ValidationError:
        return None


def read_task(task_id: int, *, count_lookup: bool = True) -> str | TaskOut | None:
    """Return None for a miss, EMPTY for a negative hit, or a validated TaskOut."""
    if not settings.task_cache_enabled:
        if count_lookup:
            _mark('disabled')
        return None
    before_errors = (cache_stats.get() or {}).get('redis_errors', 0)
    value = _call('get', task_key(task_id))
    result = _decode(value, task_id)
    if count_lookup:
        if (cache_stats.get() or {}).get('redis_errors', 0) > before_errors:
            _mark('error')
        elif result == EMPTY:
            _mark('negative_hit')
        elif isinstance(result, TaskOut):
            _mark('hit')
        elif value is not None:
            _mark('invalid')
        else:
            _mark('miss')
    return result


def save_task(task: TaskOut) -> None:
    # Queued and system-failed OJ records are deliberately not cached.
    from app.oj_catalog import PREFIX
    if task.status != 'queued' and (not task.text.startswith(PREFIX) or task.status == 'succeeded'):
        _call('set', task_key(task.id), task.model_dump_json(),
              ex=_cache_ttl(settings.task_cache_ttl))


def save_empty(task_id: int) -> None:
    _call('set', task_key(task_id), EMPTY, ex=_cache_ttl(settings.task_empty_ttl))


def invalidate_task(task_id: int) -> None:
    # Invalidation is best-effort and must also run when reads are disabled.
    _call('delete', task_key(task_id))


def acquire_miss_lock(task_id: int) -> tuple[bool, str | None]:
    """Return (may_compute, token). Redis failures fail open."""
    if not settings.task_cache_enabled or not settings.task_cache_lock_enabled:
        return True, None
    token = secrets.token_hex(16)
    try:
        acquired = _client().set(lock_key(task_id), token, nx=True,
                                 px=settings.task_cache_lock_ttl_ms)
        return (True, token) if acquired else (False, None)
    except Exception as exc:
        _note('redis_errors')
        logger.warning('task cache lock unavailable: %s', type(exc).__name__)
        return True, None


def release_miss_lock(task_id: int, token: str | None) -> None:
    if token is None:
        return
    try:
        _client().eval(RELEASE_LOCK, 1, lock_key(task_id), token)
    except Exception as exc:
        _note('redis_errors')
        logger.warning('task cache unlock unavailable: %s', type(exc).__name__)


def wait_for_task(task_id: int) -> str | TaskOut | None:
    """Wait at most the configured bound for the lock owner to fill the cache."""
    deadline = time.monotonic() + settings.task_cache_lock_wait_ms / 1000
    while time.monotonic() < deadline:
        time.sleep(min(0.01, max(0, deadline - time.monotonic())))
        value = read_task(task_id, count_lookup=False)
        if value is not None:
            _mark('hit_wait' if value != EMPTY else 'negative_hit_wait')
            return value
    return None
