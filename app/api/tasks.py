from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.database import get_db
from app.schemas import EventOut, TaskCreate, TaskOut, TaskUpdate
from app.service import tasks
from app.service.users import Actor


router = APIRouter(prefix='/tasks', tags=['任务管理'])


@router.post('', response_model=TaskOut, status_code=201)
def create(data: TaskCreate, db: Session = Depends(get_db),
           actor: Actor = Depends(require_permission('task:create'))):
    return tasks.create(db, actor, data)


@router.get('', response_model=list[TaskOut])
def list_tasks(offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100),
               db: Session = Depends(get_db), actor: Actor = Depends(require_permission('task:read'))):
    return tasks.list_tasks(db, actor, offset, limit)


@router.get('/{task_id}', response_model=TaskOut)
def get(task_id: int, db: Session = Depends(get_db),
        actor: Actor = Depends(require_permission('task:read'))):
    return tasks.get(db, actor, task_id)


@router.put('/{task_id}', response_model=TaskOut)
def update(task_id: int, data: TaskUpdate, db: Session = Depends(get_db),
           actor: Actor = Depends(require_permission('task:update'))):
    return tasks.update(db, actor, task_id, data)


@router.delete('/{task_id}', status_code=204)
def delete(task_id: int, db: Session = Depends(get_db),
           actor: Actor = Depends(require_permission('task:delete'))):
    tasks.delete(db, actor, task_id)
    return Response(status_code=204)


@router.post('/{task_id}/run', response_model=TaskOut, status_code=202)
def run(task_id: int, db: Session = Depends(get_db),
        actor: Actor = Depends(require_permission('task:run'))):
    return tasks.run(db, actor, task_id)


@router.get('/{task_id}/events', response_model=list[EventOut])
def events(task_id: int, db: Session = Depends(get_db),
           actor: Actor = Depends(require_permission('task:read'))):
    return tasks.get_events(db, actor, task_id)
