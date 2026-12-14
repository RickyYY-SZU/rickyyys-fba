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
        # 不泄露其他用户的任务是否存在。
        raise AppError(404, '任务不存在')
    return task


def get(db: Session, actor: Actor, task_id: int) -> TaskOut:
    # 只有详情查询使用缓存；写操作和事件权限检查始终读取数据库。
    cached = cache.read_task(task_id)
    if cached == cache.EMPTY:
        raise AppError(404, '任务不存在')
    if isinstance(cached, TaskOut):
        # 缓存命中也要检查资源归属，不能绕过 RBAC。
        if cached.owner_id != actor.id and 'task:all' not in actor.permissions:
            raise AppError(404, '任务不存在')
        return cached

    task = tasks.get(db, task_id)
    if task is None:
        cache.save_empty(task_id)
        raise AppError(404, '任务不存在')
    if task.owner_id != actor.id and 'task:all' not in actor.permissions:
        # 越权不是数据不存在，不能写入共享的空值缓存。
        raise AppError(404, '任务不存在')
    result = TaskOut.model_validate(task)
    cache.save_task(result)
    return result


def list_tasks(db: Session, actor: Actor, offset: int, limit: int):
    owner = None if 'task:all' in actor.permissions else actor.id
    return tasks.list_tasks(db, owner, offset, limit)


def create(db: Session, actor: Actor, data: TaskCreate) -> Task:
    # 业务记录 + 事件记录必须一起提交，CRUD 不负责 commit。
    with db.begin():
        task = tasks.create(db, owner_id=actor.id, **data.model_dump())
        tasks.add_event(db, task.id, 'created')
    # 可能已有针对未来 ID 的空值缓存，创建提交后也需要删除。
    cache.invalidate_task(task.id)
    return task


def update(db: Session, actor: Actor, task_id: int, data: TaskUpdate) -> Task:
    with db.begin():
        task = _visible(db, actor, task_id)
        if not tasks.change(db, task_id, title=data.title):
            raise AppError(409, '任务已变更，请重试')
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
            raise AppError(409, '任务已变更，请重试')
        tasks.add_event(db, task_id, 'deleted')
    cache.invalidate_task(task_id)


def get_events(db: Session, actor: Actor, task_id: int):
    _visible(db, actor, task_id)
    return tasks.events(db, task_id)


def publish(task_id: int, dispatch_id: str) -> None:
    # 延迟导入避免 API 导入 worker 时形成循环依赖。
    from app.worker import analyze_task
    analyze_task.apply_async(args=[task_id, dispatch_id], task_id=dispatch_id, retry=False)


def run(db: Session, actor: Actor, task_id: int) -> TaskOut:
    with db.begin():
        task = _visible(db, actor, task_id)
        if task.status == 'succeeded':
            raise AppError(409, '任务已完成')
        if task.status == 'queued':
            # 发布结果未知或消息丢失时，允许使用原执行ID再次投递。
            dispatch_id = task.dispatch_id
        else:
            dispatch_id = str(uuid4())
            if not tasks.change(db, task_id, expected_status=task.status,
                                status='queued', dispatch_id=dispatch_id, result=None):
                raise AppError(409, '任务已变更，请重试')
            tasks.add_event(db, task_id, 'queued')
            db.refresh(task)
        response = TaskOut.model_validate(task)
    cache.invalidate_task(task_id)
    # 必须先提交事务，否则 Worker 可能先收到消息而读不到状态。
    # 数据库与消息队列不是一个原子事务；失败后保留 queued 供再次投递。
    try:
        publish(task_id, dispatch_id)
    except Exception as exc:
        logger.exception('publish failed: task_id=%s', task_id)
        raise AppError(503, '任务已保存，消息发布未确认，请稍后再次调用 run') from exc
    return response
