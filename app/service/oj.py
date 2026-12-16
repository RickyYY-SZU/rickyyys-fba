"""Business adapter: immutable submissions backed by existing Task + TaskEvent."""
from pathlib import Path
from app.core.config import settings
from app.core.errors import AppError
from app.crud import tasks as crud
from app.oj_catalog import load_catalog, public_problem, encode_submission, decode_submission, PREFIX
from app.schemas import TaskCreate
from app.service import tasks


def catalog():
    return load_catalog(Path(settings.oj_catalog_path).resolve())


def get_problem(pid):
    p = catalog().get(pid)
    if p is None:
        raise AppError(404, '题目不存在')
    return p


def view(task, *, detail=False, dispatch_confirmed=None):
    if not task.text.startswith(PREFIX):
        raise AppError(404, '提交不存在')
    data = decode_submission(task.text)
    result = {'id': task.id, 'owner_id': task.owner_id, 'problem_id': data['problem_id'],
              'problem_title': task.title, 'language': 'python3', 'status': task.status,
              'result': task.result, 'created_at': task.created_at, 'updated_at': task.updated_at}
    if detail:
        result['code'] = data['code']
        result['problem_version'] = data['version']
    if dispatch_confirmed is not None:
        result['dispatch_confirmed'] = dispatch_confirmed
    return result


def submit(db, actor, data):
    if 'task:run' not in actor.permissions:
        raise AppError(403, '没有判题权限')
    p = get_problem(data.problem_id)
    if '\x00' in data.code:
        raise AppError(422, '代码不得包含 NUL 字符')
    if len(data.code.encode()) > 10000:
        raise AppError(422, '代码不得超过 10000 UTF-8 字节')
    # Task.text is a JSON envelope; preserve indentation and original source.
    text = encode_submission(p, data.code)
    # Internal task schema limit also applies to envelope. Reserve headroom for escaping.
    if len(text) > 10000:
        raise AppError(422, '序列化后的提交过长')
    task = tasks.create(db, actor, TaskCreate(title=p['title'], text=text))
    return dispatch(db, actor, task.id)


def dispatch(db, actor, sid):
    try:
        return view(tasks.run(db, actor, sid), detail=True, dispatch_confirmed=True)
    except AppError as exc:
        if exc.status_code != 503:
            raise
        # Persisted ID returned even if broker publication failed, enabling same-ID retry.
        return view(tasks.get(db, actor, sid), detail=True, dispatch_confirmed=False)


def get(db, actor, sid):
    return view(tasks.get(db, actor, sid), detail=True)


def retry(db, actor, sid):
    task = tasks.get(db, actor, sid)
    view(task)
    # tasks.get may have started a read transaction on cache miss; run starts its own.
    db.rollback()
    return dispatch(db, actor, sid)


def history(db, actor, offset, limit):
    # Personal history even for admin. Admin can inspect other IDs via detail as before.
    return [view(t) for t in crud.list_submissions(db, actor.id, offset, limit)]
