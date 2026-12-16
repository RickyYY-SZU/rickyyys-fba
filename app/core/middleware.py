import logging
from time import perf_counter
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse


logger = logging.getLogger('uvicorn.error')


async def request_log(request: Request, call_next):
    request_id = uuid4().hex
    request.state.request_id = request_id
    start = perf_counter()
    from app.core.config import settings
    from app.core.database import sql_counts
    from app.core.cache import cache_stats
    counts = {'selects': 0, 'task_selects': 0}
    token = sql_counts.set(counts if settings.benchmark_sql_metrics else None)
    cache_counts = {'redis_errors': 0}
    cache_token = cache_stats.set(cache_counts)
    outcome = 'none'
    redis_errors = 0
    try:
        response = await call_next(request)
    except Exception:
        logger.exception('request failed id=%s', request_id)
        response = JSONResponse(status_code=500, content={'detail': '服务器内部错误'})
    finally:
        outcome = cache_counts.get('outcome', 'none')
        redis_errors = cache_counts['redis_errors']
        sql_counts.reset(token)
        cache_stats.reset(cache_token)
    if settings.benchmark_sql_metrics:
        response.headers['X-SQL-Selects'] = str(counts['selects'])
        response.headers['X-Task-Selects'] = str(counts['task_selects'])
    elapsed = (perf_counter() - start) * 1000
    response.headers['X-Cache-Status'] = outcome
    if redis_errors:
        response.headers['X-Redis-Errors'] = str(redis_errors)
    response.headers['X-Request-ID'] = request_id
    response.headers['X-Process-Time-Ms'] = f'{elapsed:.2f}'
    # 不记录请求体、JWT、密码、查询参数。
    route = request.scope.get('route')
    logger.info('%s %s %s %.2fms id=%s', request.method,
                getattr(route, 'path', '<unmatched>'), response.status_code, elapsed, request_id)
    return response
