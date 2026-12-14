from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.security import DUMMY_HASH, create_token, hash_password, verify_password
from app.crud import users
from app.schemas import LoginIn, UserCreate, UserOut


@dataclass(frozen=True)
class Actor:
    id: int
    username: str
    role: str
    permissions: frozenset[str]

    def as_response(self) -> UserOut:
        return UserOut(id=self.id, username=self.username, role=self.role,
                       permissions=sorted(self.permissions))


def get_actor(db: Session, user_id: int) -> Actor:
    access = users.get_access(db, user_id)
    if access is None:
        raise AppError(401, '用户不存在')
    user, role, codes = access
    return Actor(user.id, user.username, role, frozenset(codes))


def login(db: Session, data: LoginIn) -> str:
    user = users.get_by_name(db, data.username)
    valid = verify_password(data.password, user.password_hash if user else DUMMY_HASH)
    if not user or not valid:
        raise AppError(401, '用户名或密码错误')
    return create_token(user.id)


def create_user(db: Session, data: UserCreate) -> UserOut:
    encoded = hash_password(data.password)
    try:
        with db.begin():
            if users.get_by_name(db, data.username):
                raise AppError(409, '用户名已存在')
            role = users.get_role(db, data.role)
            if role is None:
                raise AppError(409, '请先初始化角色')
            user = users.create(db, data.username, encoded, role.id)
            result = get_actor(db, user.id).as_response()
        return result
    except IntegrityError as exc:
        raise AppError(409, '用户创建冲突') from exc
