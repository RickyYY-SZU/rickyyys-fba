from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.database import SessionLocal
from app.core.errors import AppError
from app.core.security import decode_token
from app.service.users import Actor, get_actor


bearer = HTTPBearer(auto_error=False)


def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> Actor:
    if credentials is None:
        raise AppError(401, '请先登录')
    user_id = decode_token(credentials.credentials)
    # 独立的只读会话，不占用业务层的事务会话。
    with SessionLocal() as db:
        return get_actor(db, user_id)


def require_permission(code: str):
    def check(actor: Actor = Depends(current_user)) -> Actor:
        if code not in actor.permissions:
            raise AppError(403, '没有此操作权限')
        return actor
    return check
