from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import Task, TaskEvent


def get(db: Session, task_id: int) -> Task | None:
    return db.scalar(select(Task).where(Task.id == task_id, Task.deleted.is_(False)))


def list_tasks(db: Session, owner_id: int | None, offset: int, limit: int):
    stmt = select(Task).where(Task.deleted.is_(False))
    if owner_id is not None:
        stmt = stmt.where(Task.owner_id == owner_id)
    return db.scalars(stmt.order_by(Task.id.desc()).offset(offset).limit(limit)).all()


def create(db: Session, **values) -> Task:
    task = Task(**values)
    db.add(task)
    db.flush()
    return task


def add_event(db: Session, task_id: int, action: str) -> None:
    db.add(TaskEvent(task_id=task_id, action=action))


def events(db: Session, task_id: int):
    return db.scalars(select(TaskEvent).where(TaskEvent.task_id == task_id)
                      .order_by(TaskEvent.id)).all()


def change(db: Session, task_id: int, *, expected_status: str | None = None,
           expected_dispatch: str | None = None, **values) -> bool:
    stmt = update(Task).where(Task.id == task_id, Task.deleted.is_(False))
    if expected_status is not None:
        stmt = stmt.where(Task.status == expected_status)
    if expected_dispatch is not None:
        stmt = stmt.where(Task.dispatch_id == expected_dispatch)
    result = db.execute(stmt.values(**values).execution_options(synchronize_session=False))
    return result.rowcount == 1


def list_submissions(db: Session, owner_id: int, offset: int, limit: int):
    from app.oj_catalog import PREFIX
    stmt = select(Task).where(Task.deleted.is_(False), Task.owner_id == owner_id,
                              Task.text.startswith(PREFIX, autoescape=True))
    return db.scalars(stmt.order_by(Task.id.desc()).offset(offset).limit(limit)).all()
