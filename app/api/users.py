from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_user, require_permission
from app.core.database import get_db
from app.schemas import LoginIn, TokenOut, UserCreate, UserOut
from app.service import users
from app.service.users import Actor


router = APIRouter(tags=['认证与用户'])


@router.post('/auth/login', response_model=TokenOut)
def login(data: LoginIn, db: Session = Depends(get_db)):
    return TokenOut(access_token=users.login(db, data))


@router.get('/auth/me', response_model=UserOut)
def me(actor: Actor = Depends(current_user)):
    return actor.as_response()


@router.post('/users', response_model=UserOut, status_code=201)
def create_user(data: UserCreate, db: Session = Depends(get_db),
                actor: Actor = Depends(require_permission('user:manage'))):
    return users.create_user(db, data)
