from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Permission, Role, RolePermission, User


def get_by_name(db: Session, username: str) -> User | None:
    return db.scalar(select(User).where(User.username == username))


def get_role(db: Session, name: str) -> Role | None:
    return db.scalar(select(Role).where(Role.name == name))


def get_access(db: Session, user_id: int):
    row = db.execute(select(User, Role.name).join(Role, Role.id == User.role_id)
                     .where(User.id == user_id)).one_or_none()
    if row is None:
        return None
    user, role = row
    codes = db.scalars(select(Permission.code).join(RolePermission)
                       .where(RolePermission.role_id == user.role_id)).all()
    return user, role, codes


def create(db: Session, username: str, password_hash: str, role_id: int) -> User:
    user = User(username=username, password_hash=password_hash, role_id=role_id)
    db.add(user)
    db.flush()
    return user
