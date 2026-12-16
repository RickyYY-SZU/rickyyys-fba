from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal
from app.api.deps import require_permission
from app.core.database import get_db
from app.service import oj, tasks
from app.oj_catalog import public_problem

router = APIRouter(tags=['在线编程评测'])

class SubmissionIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    problem_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,64}$')
    code: str = Field(min_length=1, max_length=10000)
    language: Literal['python3'] = 'python3'

@router.get('/problems')
def problems(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), q: str = Query('', max_length=80)):
    rows = [public_problem(p) for p in oj.catalog().values() if q.casefold() in (p['id']+' '+p['title']).casefold()]
    return {'items': rows[offset:offset+limit], 'total': len(rows)}

@router.get('/problems/{pid}')
def problem(pid: str):
    return public_problem(oj.get_problem(pid), detail=True)

@router.post('/submissions', status_code=202)
def submit(data: SubmissionIn, db=Depends(get_db), actor=Depends(require_permission('task:create'))):
    if not data.code.strip():
        from app.core.errors import AppError
        raise AppError(422, '代码不能为空')
    return oj.submit(db, actor, data)

@router.get('/submissions')
def history(offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db=Depends(get_db), actor=Depends(require_permission('task:read'))):
    return oj.history(db, actor, offset, limit)

@router.get('/submissions/{sid}')
def submission(sid: int, db=Depends(get_db), actor=Depends(require_permission('task:read'))):
    return oj.get(db, actor, sid)

@router.get('/submissions/{sid}/events')
def events(sid: int, db=Depends(get_db), actor=Depends(require_permission('task:read'))):
    oj.get(db, actor, sid)
    return tasks.get_events(db, actor, sid)

@router.post('/submissions/{sid}/retry', status_code=202)
def retry(sid: int, db=Depends(get_db), actor=Depends(require_permission('task:run'))):
    return oj.retry(db, actor, sid)
