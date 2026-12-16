import logging
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core import cache
from app.core.errors import AppError
from app.crud import tasks
from app.models import Task
from app.schemas import TaskCreate, TaskOut, TaskUpdate
from app.service.users import Actor


logger = logging.getLogger(__name__)


def _visible(db: Session, actor: Actor, task_id: int) -> Task:
    task = tasks.get(db, task_id)
    if task is None or (task.owner_id != actor.id and 'task:all' not in actor.permissions):
        raise AppError(404, '任务不存在')
    return task


def get(db: Session, actor: Actor, task_id: int) -> TaskOut:
    # Only detail reads use Redis. Writes and event queries always use MySQL.
    cached = cache.read_task(task_id)
    if cached == cache.EMPTY:
        raise AppError(404, '任务不存在')
    if isinstance(cached, TaskOut):
        if cached.owner_id != actor.id and 'task:all' not in actor.permissions:
            raise AppError(404, '任务不存在')
        return cached

    may_compute, token = cache.acquire_miss_lock(task_id)
    if not may_compute:
        cached = cache.wait_for_task(task_id)
        if cached == cache.EMPTY:
            raise AppError(404, '任务不存在')
        if isinstance(cached, TaskOut):
            if cached.owner_id != actor.id and 'task:all' not in actor.permissions:
                raise AppError(404, '任务不存在')
            return cached

    try:
        if may_compute:
            # Double-check after locking to cover the previous owner's commit race.
            cached = cache.read_task(task_id, count_lookup=False)
            if cached == cache.EMPTY:
                raise AppError(404, '任务不存在')
            if isinstance(cached, TaskOut):
                if cached.owner_id != actor.id and 'task:all' not in actor.permissions:
                    raise AppError(404, '任务不存在')
                return cached

        task = tasks.get(db, task_id)
        if task is None:
            cache.save_empty(task_id)
            raise AppError(404, '任务不存在')
        if task.owner_id != actor.id and 'task:all' not in actor.permissions:
            # An ownership denial must never populate a shared negative entry.
            raise AppError(404, '任务不存在')
        result = TaskOut.model_validate(task)
        cache.save_task(result)
        return result
    finally:
        cache.release_miss_lock(task_id, token)


def list_tasks(db: Session, actor: Actor, offset: int, limit: int):
    owner = None if 'task:all' in actor.permissions else actor.id
    return tasks.list_tasks(db, owner, offset, limit)


def create(db: Session, actor: Actor, data: TaskCreate) -> Task:
    with db.begin():
        task = tasks.create(db, owner_id=actor.id, **data.model_dump())
        tasks.add_event(db, task.id, 'created')
    cache.invalidate_task(task.id)
    return task


def update(db: Session, actor: Actor, task_id: int, data: TaskUpdate) -> Task:
    with db.begin():
        task = _visible(db, actor, task_id)
        if not tasks.change(db, task_id, title=data.title):
            raise AppError(409, '任务已变化，请重试')
        tasks.add_event(db, task.id, 'renamed')
        db.refresh(task)
    cache.invalidate_task(task_id)
    return task


def delete(db: Session, actor: Actor, task_id: int) -> None:
    with db.begin():
        task = _visible(db, actor, task_id)
        if task.status == 'queued':
            raise AppError(409, '排队或执行中的任务不能删除')
        if not tasks.change(db, task_id, expected_status=task.status, deleted=True):
            raise AppError(409, '任务已变化，请重试')
        tasks.add_event(db, task_id, 'deleted')
    cache.invalidate_task(task_id)


def get_events(db: Session, actor: Actor, task_id: int):
    _visible(db, actor, task_id)
    return tasks.events(db, task_id)


def publish(task_id: int, dispatch_id: str) -> None:
    from app.worker import analyze_task
    analyze_task.apply_async(args=[task_id, dispatch_id], task_id=dispatch_id, retry=False)


def run(db: Session, actor: Actor, task_id: int) -> TaskOut:
    with db.begin():
        task = _visible(db, actor, task_id)
        if task.status == 'succeeded':
            raise AppError(409, '任务已提交完成')
        if task.status == 'queued':
            # Reusing the dispatch ID lets an unconfirmed broker send be retried.
            dispatch_id = task.dispatch_id
        else:
            dispatch_id = str(uuid4())
            if not tasks.change(db, task_id, expected_status=task.status,
                                status='queued', dispatch_id=dispatch_id, result=None):
                raise AppError(409, '任务已变化，请重试')
            tasks.add_event(db, task_id, 'queued')
            db.refresh(task)
        logger.debug('dispatching task_id=%s dispatch_id=%s', task_id, dispatch_id)
        # The response is serialized after the transaction commits, below.
    cache.invalidate_task(task_id)
    response = TaskOut.model_validate(task)
    try:
        publish(task_id, dispatch_id)
    except Exception as exc:
        logger.exception('publish failed: task_id=%s', task_id)
        raise AppError(503, '任务已保存，消息发布未确认，请稍后重试') from exc
    return response
