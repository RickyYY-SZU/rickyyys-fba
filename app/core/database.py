from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    pass


is_sqlite = settings.database_url.startswith('sqlite')
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    connect_args={'check_same_thread': False, 'timeout': 15} if is_sqlite else {},
)

if is_sqlite:
    @event.listens_for(engine, 'connect')
    def sqlite_options(connection, _):
        cursor = connection.cursor()
        cursor.execute('PRAGMA foreign_keys=ON')
        cursor.execute('PRAGMA journal_mode=WAL')
        cursor.close()

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db():
    with SessionLocal() as db:
        yield db
