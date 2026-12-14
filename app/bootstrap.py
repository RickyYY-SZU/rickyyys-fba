from getpass import getpass

from sqlalchemy import select

from app.core.database import Base, SessionLocal, engine
from app.core.security import hash_password
from app.crud import users
from app.models import Permission, Role, RolePermission
from app.schemas import UserCreate


MEMBER_PERMISSIONS = {'task:create', 'task:read', 'task:update', 'task:delete', 'task:run'}
ROLE_PERMISSIONS = {
    'member': MEMBER_PERMISSIONS,
    'admin': MEMBER_PERMISSIONS | {'task:all', 'user:manage'},
}


def initialize(admin_password: str, username: str = 'admin') -> None:
    data = UserCreate(username=username, password=admin_password, role='admin')
    # 教学项目初始化：只建缺少的表，不删除数据、不执行迁移。
    Base.metadata.create_all(engine)
    with SessionLocal.begin() as db:
        for role_name, codes in ROLE_PERMISSIONS.items():
            role = users.get_role(db, role_name)
            if role is None:
                role = Role(name=role_name)
                db.add(role)
                db.flush()
            for code in sorted(codes):
                perm = db.scalar(select(Permission).where(Permission.code == code))
                if perm is None:
                    perm = Permission(code=code)
                    db.add(perm)
                    db.flush()
                if db.get(RolePermission, (role.id, perm.id)) is None:
                    db.add(RolePermission(role_id=role.id, permission_id=perm.id))
        existing = users.get_by_name(db, data.username)
        admin_role = users.get_role(db, 'admin')
        if existing is None:
            users.create(db, data.username, hash_password(data.password), admin_role.id)
        elif existing.role_id != admin_role.id:
            raise RuntimeError('管理员用户名已被普通用户占用，请更换用户名')
        # 已存在管理员时，不重置密码。


if __name__ == '__main__':
    password = getpass('设置管理员 admin 密码（至少8字符，已有账号不会重置）：')
    if password != getpass('再次输入密码：'):
        raise SystemExit('两次密码不同')
    initialize(password)
    print('初始化完成。管理员：admin（如果已有账号则保持原密码）')
