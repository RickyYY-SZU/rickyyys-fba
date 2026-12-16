import logging

from app.core import cache
from app.core.database import SessionLocal
from app.crud import tasks
from app.oj_catalog import PREFIX
from app.service.oj_client import judge_submission


logger = logging.getLogger(__name__)


def analyze_text(text: str) -> dict:
    """可运行的真实小业务：统计文本，不依赖 LLM 或外部服务。"""
    return {'characters': len(text), 'words': len(text.split()), 'lines': len(text.splitlines())}


def process_task(task_id: int, dispatch_id: str) -> str:
    # 先读取，结束事务后再计算。真正耗时的工作不应长期占用事务。
    with SessionLocal() as db:
        task = tasks.get(db, task_id)
        if task is None or task.status != 'queued' or task.dispatch_id != dispatch_id:
            return 'ignored'
        text = task.text
    try:
        result = judge_submission(text) if text.startswith(PREFIX) else analyze_text(text)
        status = 'succeeded'
    except Exception:
        logger.exception('processing failed task_id=%s', task_id)
        result = {'error': '判题服务暂不可用' if text.startswith(PREFIX) else '文本处理失败'}
        status = 'failed'
    with SessionLocal.begin() as db:
        # 条件更新：同一执行ID即使被重复消费，也只有一次能提交最终结果。
        if not tasks.change(db, task_id, expected_status='queued',
                            expected_dispatch=dispatch_id, status=status, result=result):
            return 'ignored'
        tasks.add_event(db, task_id, status)
    cache.invalidate_task(task_id)  # Worker 与 API 使用同一个 Redis 缓存
    return status
